package com.pocketspace.app.core.aus

import android.content.SharedPreferences
import java.io.ByteArrayOutputStream
import java.net.HttpURLConnection
import java.net.URL

data class CentralLinks(
    val getInTouchUrl: String,
    val supportUrl: String,
    val configVersion: Int = 0,
    val updatedAt: String? = null
)

interface KeyValueStore {
    fun getString(key: String): String?
    fun putString(key: String, value: String)
    fun getBoolean(key: String, default: Boolean = false): Boolean
    fun putBoolean(key: String, value: Boolean)
}

class SharedPreferencesKeyValueStore(
    private val prefs: SharedPreferences
) : KeyValueStore {
    override fun getString(key: String): String? = prefs.getString(key, null)
    override fun putString(key: String, value: String) {
        prefs.edit().putString(key, value).apply()
    }
    override fun getBoolean(key: String, default: Boolean): Boolean = prefs.getBoolean(key, default)
    override fun putBoolean(key: String, value: Boolean) {
        prefs.edit().putBoolean(key, value).apply()
    }
}

data class AusHttpResponse(
    val statusCode: Int,
    val body: String? = null,
    val etag: String? = null
)

interface LinksTransport {
    fun getLinks(url: String, ifNoneMatch: String?): AusHttpResponse
}

class HttpUrlConnectionLinksTransport : LinksTransport {
    override fun getLinks(url: String, ifNoneMatch: String?): AusHttpResponse {
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = CONNECT_TIMEOUT_MS
            readTimeout = READ_TIMEOUT_MS
            useCaches = false
            instanceFollowRedirects = false
            setRequestProperty("Accept", "application/json")
            if (!ifNoneMatch.isNullOrBlank()) {
                setRequestProperty("If-None-Match", ifNoneMatch)
            }
        }
        return try {
            val code = conn.responseCode
            val etag = conn.getHeaderField("ETag")?.trim()?.takeIf { it.isNotEmpty() }
            if (code == 304) {
                return AusHttpResponse(statusCode = 304, body = null, etag = etag ?: ifNoneMatch)
            }
            if (code != 200) {
                return AusHttpResponse(statusCode = code, body = null, etag = null)
            }
            val stream = conn.inputStream ?: return AusHttpResponse(statusCode = code, body = null, etag = null)
            val out = ByteArrayOutputStream()
            val buf = ByteArray(1024)
            var total = 0
            while (true) {
                val read = stream.read(buf)
                if (read <= 0) break
                total += read
                if (total > AusLinksClient.MAX_BODY_BYTES) {
                    // Reject oversize payloads per Central Links specification (> 8 KiB)
                    return AusHttpResponse(statusCode = 200, body = null, etag = null)
                }
                out.write(buf, 0, read)
            }
            AusHttpResponse(
                statusCode = 200,
                body = out.toString(Charsets.UTF_8.name()),
                etag = etag
            )
        } finally {
            conn.disconnect()
        }
    }

    companion object {
        private const val CONNECT_TIMEOUT_MS = 6_000
        private const val READ_TIMEOUT_MS = 6_000
    }
}

/**
 * AUS Central Remote Links client implementing docs/central-links.md rules:
 * 1. Compiled-in defaults as last resort.
 * 2. GET /v1/links with If-None-Match ETag; refresh at most every 6 hours off the UI thread.
 * 3. Accepts only schema_version == 1, integer config_version >= 1 and >= stored, two valid public https URLs.
 * 4. Persists validated document + ETag; keeps previous copy on network/HTTP/JSON/oversize/invalid error.
 * 5. Callers read current() at tap time — never auto-redirects on config change.
 * 6. Sends zero user/device identifiers.
 */
class AusLinksClient(
    baseUrl: String = AethryonBranding.AUS_BASE_URL,
    private val defaults: CentralLinks = CentralLinks(
        getInTouchUrl = AethryonBranding.DEFAULT_GET_IN_TOUCH_URL,
        supportUrl = AethryonBranding.DEFAULT_SUPPORT_URL,
        configVersion = 0,
        updatedAt = null
    ),
    private val store: KeyValueStore,
    private val transport: LinksTransport = HttpUrlConnectionLinksTransport(),
    private val clockMs: () -> Long = { System.currentTimeMillis() },
    private val refreshIntervalMs: Long = DEFAULT_REFRESH_INTERVAL_MS
) {
    private val endpointUrl: String = "${baseUrl.trimEnd('/')}/v1/links"

    @Volatile
    private var cachedLinks: CentralLinks = defaults

    @Volatile
    private var cachedEtag: String? = null

    @Volatile
    private var lastCheckedAtMs: Long = 0L

    private val lock = Any()

    init {
        loadFromStore()
    }

    fun current(): CentralLinks = cachedLinks

    /**
     * Fetches /v1/links if due (or when [force] is true).
     * Never throws; returns true only if a newer valid config was applied.
     */
    fun refreshIfDue(force: Boolean = false): Boolean {
        val now = clockMs()
        val etagSnapshot: String?
        synchronized(lock) {
            if (!force && lastCheckedAtMs > 0L && (now - lastCheckedAtMs) in 0 until refreshIntervalMs) {
                return false
            }
            etagSnapshot = cachedEtag
        }

        val response = try {
            transport.getLinks(endpointUrl, etagSnapshot)
        } catch (_: Exception) {
            return false
        }

        synchronized(lock) {
            if (response.statusCode == 304) {
                lastCheckedAtMs = now
                if (!response.etag.isNullOrBlank()) {
                    cachedEtag = response.etag
                }
                persistCurrentLocked()
                return false
            }

            if (response.statusCode != 200) return false
            val body = response.body ?: return false
            if (body.toByteArray(Charsets.UTF_8).size > MAX_BODY_BYTES) return false

            val parsed = parseAndValidateDocument(body, minVersion = cachedLinks.configVersion.coerceAtLeast(1))
                ?: return false

            cachedLinks = parsed
            cachedEtag = response.etag
            lastCheckedAtMs = now
            persistCurrentLocked()
            return true
        }
    }

    private fun loadFromStore() {
        val raw = store.getString(STORE_KEY) ?: return
        if (raw.toByteArray(Charsets.UTF_8).size > MAX_BODY_BYTES * 2) return
        val obj = AusJson.parseObject(raw) ?: return

        val docObj = obj["document"] as? String ?: return
        val parsed = parseAndValidateDocument(docObj, minVersion = 1) ?: return

        cachedLinks = parsed
        cachedEtag = (obj["etag"] as? String)?.takeIf { it.isNotBlank() }
        lastCheckedAtMs = when (val ts = obj["last_checked_at_ms"]) {
            is Long -> ts
            is Int -> ts.toLong()
            else -> 0L
        }
    }

    private fun persistCurrentLocked() {
        val doc = AusJson.encodeObject(
            linkedMapOf(
                "schema_version" to SCHEMA_VERSION,
                "config_version" to cachedLinks.configVersion,
                "links" to linkedMapOf(
                    "get_in_touch_url" to cachedLinks.getInTouchUrl,
                    "support_url" to cachedLinks.supportUrl
                ),
                "updated_at" to cachedLinks.updatedAt
            )
        )
        val envelope = AusJson.encodeObject(
            linkedMapOf(
                "document" to doc,
                "etag" to cachedEtag,
                "last_checked_at_ms" to lastCheckedAtMs
            )
        )
        store.putString(STORE_KEY, envelope)
    }

    private fun parseAndValidateDocument(rawJson: String, minVersion: Int): CentralLinks? {
        val root = AusJson.parseObject(rawJson) ?: return null

        val schemaVersion = toStrictInt(root["schema_version"]) ?: return null
        if (schemaVersion != SCHEMA_VERSION) return null

        val configVersion = toStrictInt(root["config_version"]) ?: return null
        if (configVersion < 1 || configVersion < minVersion) return null

        @Suppress("UNCHECKED_CAST")
        val linksMap = root["links"] as? Map<String, Any?> ?: return null
        val getInTouch = (linksMap["get_in_touch_url"] as? String)?.trim() ?: return null
        val support = (linksMap["support_url"] as? String)?.trim() ?: return null

        if (!AusUrlValidator.isSafePublicHttpsUrl(getInTouch)) return null
        if (!AusUrlValidator.isSafePublicHttpsUrl(support)) return null

        val updatedAt = (root["updated_at"] as? String)?.trim()?.takeIf { it.isNotEmpty() }
        return CentralLinks(
            getInTouchUrl = getInTouch,
            supportUrl = support,
            configVersion = configVersion,
            updatedAt = updatedAt
        )
    }

    private fun toStrictInt(value: Any?): Int? = when (value) {
        is Int -> value
        is Long -> if (value in Int.MIN_VALUE..Int.MAX_VALUE) value.toInt() else null
        else -> null
    }

    companion object {
        const val SCHEMA_VERSION = 1
        const val MAX_BODY_BYTES = 8 * 1024 // 8 KiB limit per Central Links spec
        const val DEFAULT_REFRESH_INTERVAL_MS = 6L * 60L * 60L * 1000L // 6 hours
        const val STORE_KEY = "aus_central_links_v1"
    }
}
