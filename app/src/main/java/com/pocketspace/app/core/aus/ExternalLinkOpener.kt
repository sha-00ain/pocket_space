package com.pocketspace.app.core.aus

import android.content.Context
import android.content.Intent
import android.net.Uri

/**
 * Validates that [rawUrl] is a safe public HTTPS URL and launches the default browser gracefully.
 */
fun openExternalHttpsUrl(context: Context, rawUrl: String): Result<Unit> {
    val clean = rawUrl.trim()
    if (!AusUrlValidator.isSafePublicHttpsUrl(clean)) {
        return Result.failure(IllegalArgumentException("Invalid or unsafe URL"))
    }
    return runCatching {
        val intent = Intent(Intent.ACTION_VIEW, Uri.parse(clean)).apply {
            addCategory(Intent.CATEGORY_BROWSABLE)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        context.startActivity(intent)
    }
}
