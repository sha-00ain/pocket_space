package com.pocketspace.app.core.aus

data class DeveloperCredit(
    val roleLabel: String,
    val name: String
)

/**
 * Centralized Aethryon Labs branding metadata and safe default fallback URLs.
 * Organization and individual developer credits remain intentionally separate
 * and list-backed so additional developers can be added without redesigning UI.
 */
object AethryonBranding {
    const val ORGANIZATION_LABEL = "DEVELOPED BY"
    const val ORGANIZATION_NAME = "Aethryon Labs"

    val DEVELOPERS: List<DeveloperCredit> = listOf(
        DeveloperCredit(
            roleLabel = "DEVELOPER",
            name = "Md. Shakil Hossain"
        )
    )

    const val WELCOME_TITLE = "Welcome!"
    const val WELCOME_SUBTITLE = "Thank You for Choosing Our App"
    const val WELCOME_BODY =
        "We're delighted to have you here! We hope you enjoy using the app and find it helpful. " +
            "Your experience matters to us, and we'd love to hear your thoughts after you've had a chance to explore it."

    // AUS Worker origin used for Central Remote Links (/v1/links) and Feedback (/v1/feedback).
    const val AUS_BASE_URL = "https://aus-update-server.anfat-ahmed.workers.dev"

    // Compiled-in default fallback URLs (used only when no valid remote/cached config exists).
    const val DEFAULT_GET_IN_TOUCH_URL = "https://aethryon-labs.sh010.workers.dev/"
    const val DEFAULT_SUPPORT_URL = "https://aethryon-labs.sh010.workers.dev/support/"
}
