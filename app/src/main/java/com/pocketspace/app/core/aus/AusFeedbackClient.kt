package com.pocketspace.app.core.aus

import java.net.HttpURLConnection
import java.net.URL

enum class FeedbackCategory(val apiValue: String, val label: String) {
    GENERAL("general", "General"),
    BUG("bug", "Bug"),
    IDEA("idea", "Idea"),
    PRAISE("praise", "Praise"),
    OTHER("other", "Other")
}

sealed class FeedbackResult {
    object Success : FeedbackResult()
    object RateLimited : FeedbackResult()
    data class ValidationError(val reason: String) : FeedbackResult()
    data class Failure(val reason: String) : FeedbackResult()
}

interface FeedbackTransport {
    fun postFeedback(url: String, jsonBody: String): Int
}

class HttpUrlConnectionFeedbackTransport : FeedbackTransport {
    override fun postFeedback(url: String, jsonBody: String): Int {
        val bytes = jsonBody.toByteArray(Charsets.UTF_8)
        val conn = (URL(url).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            connectTimeout = CONNECT_TIMEOUT_MS
            readTimeout = READ_TIMEOUT_MS
            useCaches = false
            instanceFollowRedirects = false
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("Accept", "application/json")
            setFixedLengthStreamingMode(bytes.size)
        }
        return try {
            conn.outputStream.use { it.write(bytes) }
            conn.responseCode
        } finally {
            conn.disconnect()
        }
    }

    companion object {
        private const val CONNECT_TIMEOUT_MS = 8_000
        private const val READ_TIMEOUT_MS = 8_000
    }
}

/**
 * AUS Feedback client posting to POST <AUS_BASE_URL>/v1/feedback.
 * Sends zero device ID, IP, or unrequested personal data.
 */
class AusFeedbackClient(
    baseUrl: String = AethryonBranding.AUS_BASE_URL,
    private val appId: String,
    private val transport: FeedbackTransport = HttpUrlConnectionFeedbackTransport()
) {
    private val endpointUrl: String = "${baseUrl.trimEnd('/')}/v1/feedback"

    fun submit(
        message: String,
        category: FeedbackCategory,
        contact: String?,
        appVersion: String
    ): FeedbackResult {
        val cleanMessage = message.trim()
        if (cleanMessage.length < MIN_MESSAGE_LENGTH) {
            return FeedbackResult.ValidationError("Please write at least $MIN_MESSAGE_LENGTH characters.")
        }
        if (cleanMessage.length > MAX_MESSAGE_LENGTH) {
            return FeedbackResult.ValidationError("Message must be $MAX_MESSAGE_LENGTH characters or fewer.")
        }

        val cleanContact = contact?.trim()?.takeIf { it.isNotEmpty() } ?: ""
        val payload = AusJson.encodeObject(
            linkedMapOf(
                "source" to appId,
                "message" to cleanMessage,
                "category" to category.apiValue,
                "contact" to cleanContact,
                "appVersion" to appVersion,
                "platform" to "android",
                "website" to "" // Honeypot field expected empty by AUS
            )
        )

        val status = try {
            transport.postFeedback(endpointUrl, payload)
        } catch (_: Exception) {
            return FeedbackResult.Failure("Could not send feedback. Please check your connection and try again.")
        }

        return when (status) {
            202 -> FeedbackResult.Success
            429 -> FeedbackResult.RateLimited
            else -> FeedbackResult.Failure("Could not send feedback (HTTP $status). Please try again.")
        }
    }

    companion object {
        const val MIN_MESSAGE_LENGTH = 3
        const val MAX_MESSAGE_LENGTH = 2000
    }
}
