package com.pocketspace.app.core.aus

/**
 * Persists first-launch Welcome dialog completion state using the existing SharedPreferences store.
 */
class WelcomeStateStore(
    private val store: KeyValueStore
) {
    fun shouldShowWelcome(): Boolean = !store.getBoolean(KEY_WELCOME_COMPLETED, default = false)

    fun markCompleted() {
        store.putBoolean(KEY_WELCOME_COMPLETED, true)
    }

    companion object {
        const val KEY_WELCOME_COMPLETED = "aethryon_welcome_completed_v1"
    }
}
