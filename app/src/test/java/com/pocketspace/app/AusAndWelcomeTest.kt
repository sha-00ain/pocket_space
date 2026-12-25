package com.pocketspace.app

import com.pocketspace.app.core.aus.AethryonBranding
import com.pocketspace.app.core.aus.AusFeedbackClient
import com.pocketspace.app.core.aus.AusHttpResponse
import com.pocketspace.app.core.aus.AusJson
import com.pocketspace.app.core.aus.AusLinksClient
import com.pocketspace.app.core.aus.AusUrlValidator
import com.pocketspace.app.core.aus.FeedbackCategory
import com.pocketspace.app.core.aus.FeedbackResult
import com.pocketspace.app.core.aus.FeedbackTransport
import com.pocketspace.app.core.aus.KeyValueStore
import com.pocketspace.app.core.aus.LinksTransport
import com.pocketspace.app.core.aus.WelcomeStateStore
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.IOException

class AusAndWelcomeTest {

    private class InMemoryStore : KeyValueStore {
        private val strings = mutableMapOf<String, String>()
        private val bools = mutableMapOf<String, Boolean>()

        override fun getString(key: String): String? = strings[key]
        override fun putString(key: String, value: String) {
            strings[key] = value
        }
        override fun getBoolean(key: String, default: Boolean): Boolean = bools[key] ?: default
        override fun putBoolean(key: String, value: Boolean) {
            bools[key] = value
        }
    }

    private class FakeLinksTransport(
        var handler: (url: String, ifNoneMatch: String?) -> AusHttpResponse
    ) : LinksTransport {
        var callCount = 0
        var lastIfNoneMatch: String? = null
        override fun getLinks(url: String, ifNoneMatch: String?): AusHttpResponse {
            callCount++
            lastIfNoneMatch = ifNoneMatch
            return handler(url, ifNoneMatch)
        }
    }

    private class FakeFeedbackTransport(
        var statusCode: Int = 202,
        var shouldThrow: Boolean = false
    ) : FeedbackTransport {
        var lastUrl: String? = null
        var lastBody: String? = null
        override fun postFeedback(url: String, jsonBody: String): Int {
            lastUrl = url
            lastBody = jsonBody
            if (shouldThrow) throw IOException("offline")
            return statusCode
        }
    }

    @Test
    fun welcomeDialogShowsOnceAndPersistsAcrossRestarts() {
        val sharedStore = InMemoryStore()

        val firstLaunch = WelcomeStateStore(sharedStore)
        assertTrue(firstLaunch.shouldShowWelcome())

        firstLaunch.markCompleted()
        assertFalse(firstLaunch.shouldShowWelcome())

        // Simulate process restart with same persisted store
        val secondLaunch = WelcomeStateStore(sharedStore)
        assertFalse(secondLaunch.shouldShowWelcome())
    }

    @Test
    fun brandingSeparatesCompanyAndIndividualDeveloperCredits() {
        assertEquals("DEVELOPED BY", AethryonBranding.ORGANIZATION_LABEL)
        assertEquals("Aethryon Labs", AethryonBranding.ORGANIZATION_NAME)
        assertTrue(AethryonBranding.DEVELOPERS.isNotEmpty())
        assertEquals("DEVELOPER", AethryonBranding.DEVELOPERS.first().roleLabel)
        assertEquals("Md. Shakil Hossain", AethryonBranding.DEVELOPERS.first().name)
        assertFalse(AethryonBranding.ORGANIZATION_NAME.contains("Shakil"))
    }

    @Test
    fun urlValidatorAcceptsPublicHttpsAndRejectsUnsafeUrls() {
        assertTrue(AusUrlValidator.isSafePublicHttpsUrl("https://aethryon-labs.sh010.workers.dev/"))
        assertTrue(AusUrlValidator.isSafePublicHttpsUrl("https://aethryon-labs.sh010.workers.dev/support/"))
        assertTrue(AusUrlValidator.isSafePublicHttpsUrl("https://example.org/help?topic=app"))

        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("http://aethryon-labs.sh010.workers.dev/"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("javascript:alert(1)"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("file:///etc/passwd"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("https://user:pass@example.com/"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("https://localhost/support"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("https://127.0.0.1/support"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("https://192.168.1.1/support"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("https://10.0.0.5/"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("https://intranet/support"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl("not a url"))
        assertFalse(AusUrlValidator.isSafePublicHttpsUrl(""))
    }

    @Test
    fun linksClientFallsBackToDefaultsWhenNoCacheOrRemote() {
        val store = InMemoryStore()
        val transport = FakeLinksTransport { _, _ -> throw IOException("offline") }
        val client = AusLinksClient(store = store, transport = transport)

        assertEquals(AethryonBranding.DEFAULT_GET_IN_TOUCH_URL, client.current().getInTouchUrl)
        assertEquals(AethryonBranding.DEFAULT_SUPPORT_URL, client.current().supportUrl)
        assertFalse(client.refreshIfDue())
        assertEquals(AethryonBranding.DEFAULT_GET_IN_TOUCH_URL, client.current().getInTouchUrl)
        assertEquals(AethryonBranding.DEFAULT_SUPPORT_URL, client.current().supportUrl)
    }

    @Test
    fun linksClientUpdatesCacheSupportsEtag304AndOfflinePersistence() {
        val store = InMemoryStore()
        var now = 1_000_000L
        val transport = FakeLinksTransport { _, _ ->
            AusHttpResponse(
                statusCode = 200,
                etag = "\"links-v2\"",
                body = """
                    {
                      "schema_version": 1,
                      "config_version": 2,
                      "links": {
                        "get_in_touch_url": "https://contact.example.org/",
                        "support_url": "https://help.example.org/support/"
                      },
                      "updated_at": "2026-12-25T10:00:00Z",
                      "extra_future_field": true
                    }
                """.trimIndent()
            )
        }

        val client = AusLinksClient(
            store = store,
            transport = transport,
            clockMs = { now }
        )

        assertTrue(client.refreshIfDue())
        assertEquals("https://contact.example.org/", client.current().getInTouchUrl)
        assertEquals("https://help.example.org/support/", client.current().supportUrl)
        assertEquals(2, client.current().configVersion)

        // Within 6 hours: throttled, no network call
        now += 60_000L
        assertFalse(client.refreshIfDue())
        assertEquals(1, transport.callCount)

        // After 6 hours: sends If-None-Match ETag and keeps cache on 304
        now += AusLinksClient.DEFAULT_REFRESH_INTERVAL_MS
        transport.handler = { _, _ -> AusHttpResponse(statusCode = 304, body = null, etag = "\"links-v2\"") }
        assertFalse(client.refreshIfDue())
        assertEquals(2, transport.callCount)
        assertEquals("\"links-v2\"", transport.lastIfNoneMatch)
        assertEquals("https://help.example.org/support/", client.current().supportUrl)

        // Restart offline: cached values remain available
        val offlineClient = AusLinksClient(
            store = store,
            transport = FakeLinksTransport { _, _ -> throw IOException("offline") },
            clockMs = { now }
        )
        assertEquals("https://contact.example.org/", offlineClient.current().getInTouchUrl)
        assertEquals("https://help.example.org/support/", offlineClient.current().supportUrl)
        assertEquals(2, offlineClient.current().configVersion)
    }

    @Test
    fun linksClientRejectsInvalidDowngradedOversizeOrMalformedPayloads() {
        val store = InMemoryStore()
        var now = 1_000_000L
        val transport = FakeLinksTransport { _, _ ->
            AusHttpResponse(
                statusCode = 200,
                etag = "\"links-v3\"",
                body = """{"schema_version":1,"config_version":3,"links":{"get_in_touch_url":"https://valid.example.org/","support_url":"https://valid.example.org/support/"}}"""
            )
        }
        val client = AusLinksClient(store = store, transport = transport, clockMs = { now })
        assertTrue(client.refreshIfDue())

        val badPayloads = listOf(
            // Bad scheme (http)
            """{"schema_version":1,"config_version":4,"links":{"get_in_touch_url":"http://insecure.example.org/","support_url":"https://ok.example.org/s"}}""",
            // Wrong schema_version
            """{"schema_version":2,"config_version":4,"links":{"get_in_touch_url":"https://ok.example.org/","support_url":"https://ok.example.org/s"}}""",
            // Lower config_version (downgrade attack)
            """{"schema_version":1,"config_version":2,"links":{"get_in_touch_url":"https://old.example.org/","support_url":"https://old.example.org/s"}}""",
            // Malformed JSON
            """{not valid json""",
            // Oversize (> 8 KiB)
            "{\"schema_version\":1,\"config_version\":5,\"pad\":\"" + "a".repeat(9000) + "\",\"links\":{\"get_in_touch_url\":\"https://big.example.org/\",\"support_url\":\"https://big.example.org/s\"}}"
        )

        for (bad in badPayloads) {
            transport.handler = { _, _ -> AusHttpResponse(statusCode = 200, body = bad, etag = "\"bad\"") }
            assertFalse(client.refreshIfDue(force = true))
            assertEquals("https://valid.example.org/", client.current().getInTouchUrl)
            assertEquals("https://valid.example.org/support/", client.current().supportUrl)
            assertEquals(3, client.current().configVersion)
        }
    }

    @Test
    fun feedbackClientValidatesPayloadAndHandles202And429AndErrors() {
        val transport = FakeFeedbackTransport(statusCode = 202)
        val client = AusFeedbackClient(appId = "com.pocketspace.app", transport = transport)

        // Too short
        val tooShort = client.submit("hi", FeedbackCategory.GENERAL, null, "3.4.0")
        assertTrue(tooShort is FeedbackResult.ValidationError)
        assertNull(transport.lastBody)

        // Success (202) with exact contract fields and no device/IP identifiers
        val ok = client.submit("Great virtual space!", FeedbackCategory.PRAISE, "@user", "3.4.0")
        assertTrue(ok is FeedbackResult.Success)
        assertEquals("https://aus-update-server.anfat-ahmed.workers.dev/v1/feedback", transport.lastUrl)
        val parsed = AusJson.parseObject(transport.lastBody)
        assertNotNull(parsed)
        assertEquals("com.pocketspace.app", parsed!!["source"])
        assertEquals("Great virtual space!", parsed["message"])
        assertEquals("praise", parsed["category"])
        assertEquals("@user", parsed["contact"])
        assertEquals("3.4.0", parsed["appVersion"])
        assertEquals("android", parsed["platform"])
        assertEquals("", parsed["website"])
        assertFalse(parsed.containsKey("deviceId"))
        assertFalse(parsed.containsKey("ip"))

        // Rate limited (429)
        transport.statusCode = 429
        assertTrue(client.submit("Another message", FeedbackCategory.BUG, null, "3.4.0") is FeedbackResult.RateLimited)

        // Network failure
        transport.shouldThrow = true
        assertTrue(client.submit("Offline message", FeedbackCategory.IDEA, null, "3.4.0") is FeedbackResult.Failure)
    }
}
