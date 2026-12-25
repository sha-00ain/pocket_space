package com.pocketspace.app.ui.theme

import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.ui.graphics.Color

enum class AppThemeMode(val storageKey: String, val label: String) {
    DARK("dark", "Dark"),
    LIGHT("light", "Light");

    companion object {
        fun fromStorage(raw: String?, systemIsDark: Boolean): AppThemeMode = when (raw) {
            DARK.storageKey -> DARK
            LIGHT.storageKey -> LIGHT
            else -> if (systemIsDark) DARK else LIGHT
        }
    }
}

// Professional Slate + Sapphire Azure palette harmonized with the Aethryon Labs logo
val CobaltLightPrimary = Color(0xFF1D4ED8)
val CobaltDarkPrimary = Color(0xFF3B82F6)

val SlateCanvasLight = Color(0xFFF3F5F9)
val SlateSurfaceLight = Color(0xFFFFFFFF)
val SlateSurfaceVarLight = Color(0xFFEAEFF5)
val SlateOutlineLight = Color(0xFFD5DFEB)

val SlateCanvasDark = Color(0xFF0B0F17)
val SlateSurfaceDark = Color(0xFF131A26)
val SlateSurfaceVarDark = Color(0xFF1C2535)
val SlateOutlineDark = Color(0xFF263246)

private val LightColors = lightColorScheme(
    primary = CobaltLightPrimary,
    onPrimary = Color.White,
    primaryContainer = Color(0xFFDBEAFE),
    onPrimaryContainer = Color(0xFF1E3A8A),
    secondary = Color(0xFF0F172A),
    onSecondary = Color.White,
    secondaryContainer = Color(0xFFE2E8F0),
    onSecondaryContainer = Color(0xFF0F172A),
    tertiary = Color(0xFF0284C7),
    onTertiary = Color.White,
    background = SlateCanvasLight,
    onBackground = Color(0xFF0F172A),
    surface = SlateSurfaceLight,
    onSurface = Color(0xFF0F172A),
    surfaceVariant = SlateSurfaceVarLight,
    onSurfaceVariant = Color(0xFF475569),
    outline = SlateOutlineLight,
    outlineVariant = Color(0xFFE2E8F0),
    error = Color(0xFFDC2626),
    onError = Color.White
)

private val DarkColors = darkColorScheme(
    primary = CobaltDarkPrimary,
    onPrimary = Color.White,
    primaryContainer = Color(0xFF1B2E4E),
    onPrimaryContainer = Color(0xFF93C5FD),
    secondary = Color(0xFF60A5FA),
    onSecondary = Color(0xFF0B1120),
    secondaryContainer = Color(0xFF1E293B),
    onSecondaryContainer = Color(0xFFE2E8F0),
    tertiary = Color(0xFF38BDF8),
    onTertiary = Color(0xFF082F49),
    background = SlateCanvasDark,
    onBackground = Color(0xFFF1F5F9),
    surface = SlateSurfaceDark,
    onSurface = Color(0xFFF1F5F9),
    surfaceVariant = SlateSurfaceVarDark,
    onSurfaceVariant = Color(0xFF94A3B8),
    outline = SlateOutlineDark,
    outlineVariant = Color(0xFF1E293B),
    error = Color(0xFFF87171),
    onError = Color(0xFF450A0A)
)

@Composable
fun PocketSpaceTheme(
    darkTheme: Boolean = isSystemInDarkTheme(),
    content: @Composable () -> Unit
) {
    MaterialTheme(
        colorScheme = if (darkTheme) DarkColors else LightColors,
        content = content
    )
}
