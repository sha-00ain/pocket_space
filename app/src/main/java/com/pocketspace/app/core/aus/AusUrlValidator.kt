package com.pocketspace.app.core.aus

import java.net.URI
import java.util.Locale

/**
 * Strict HTTPS-only public URL validator used by AUS Central Links and browser launchers.
 * Pure JVM (no android.net.Uri dependency) so unit tests run directly without Robolectric.
 */
object AusUrlValidator {
    private const val MAX_URL_LENGTH = 2048

    fun isSafePublicHttpsUrl(raw: String?): Boolean {
        if (raw.isNullOrBlank()) return false
        val trimmed = raw.trim()
        if (trimmed.length > MAX_URL_LENGTH) return false
        if (trimmed.any { it.isWhitespace() || it.code < 0x20 || it.code == 0x7F }) return false

        val uri = try {
            URI(trimmed)
        } catch (_: Exception) {
            return false
        }

        val scheme = uri.scheme?.lowercase(Locale.US) ?: return false
        if (scheme != "https") return false
        if (!uri.rawUserInfo.isNullOrEmpty()) return false

        val host = uri.host?.lowercase(Locale.US)?.trimEnd('.') ?: return false
        if (host.isEmpty() || !host.contains(".")) return false
        if (host == "localhost" ||
            host.endsWith(".localhost") ||
            host.endsWith(".local") ||
            host.endsWith(".internal")
        ) {
            return false
        }

        if (isPrivateOrLoopbackIp(host)) return false
        return true
    }

    private fun isPrivateOrLoopbackIp(rawHost: String): Boolean {
        val host = rawHost.removePrefix("[").removeSuffix("]")

        // Check IPv6 literals
        if (host.contains(":")) {
            val lower = host.lowercase(Locale.US)
            return lower == "::1" ||
                lower == "::" ||
                lower.startsWith("fe80:") ||
                lower.startsWith("fc") ||
                lower.startsWith("fd") ||
                lower.startsWith("::ffff:127.") ||
                lower.startsWith("::ffff:10.") ||
                lower.startsWith("::ffff:192.168.") ||
                lower.startsWith("::ffff:169.254.")
        }

        // Check dotted-quad IPv4 literals
        val parts = host.split(".")
        if (parts.size == 4 && parts.all { p -> p.isNotEmpty() && p.all(Char::isDigit) }) {
            val nums = parts.map { it.toIntOrNull() ?: return true }
            if (nums.any { it < 0 || it > 255 }) return true
            val a = nums[0]
            val b = nums[1]
            if (a == 0 || a == 10 || a == 127) return true
            if (a == 169 && b == 254) return true
            if (a == 172 && b in 16..31) return true
            if (a == 192 && b == 168) return true
            if (a == 100 && b in 64..127) return true
        }
        return false
    }
}
