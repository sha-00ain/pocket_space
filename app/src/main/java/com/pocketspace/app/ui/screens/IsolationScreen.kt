package com.pocketspace.app.ui.screens

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Backup
import androidx.compose.material.icons.rounded.ChatBubbleOutline
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.CleaningServices
import androidx.compose.material.icons.rounded.DarkMode
import androidx.compose.material.icons.rounded.FolderOpen
import androidx.compose.material.icons.rounded.Info
import androidx.compose.material.icons.rounded.LightMode
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.pocketspace.app.model.IsolationConfig
import com.pocketspace.app.model.VirtualSpace
import com.pocketspace.app.ui.theme.AppThemeMode

/**
 * Modern Settings screen (replaces the old Isolation tab).
 * Every section exposes clean clickable rows — tapping any title opens its focused option dialog or action.
 */
@Composable
fun IsolationScreen(
    space: VirtualSpace,
    engineLinked: Boolean,
    hasAllFilesAccess: Boolean,
    themeMode: AppThemeMode,
    versionName: String,
    onSelectTheme: (AppThemeMode) -> Unit,
    onRequestStorageAccess: () -> Unit,
    onUpdateIsolation: ((IsolationConfig) -> IsolationConfig) -> Unit,
    onClearCache: () -> Unit,
    onExportBackup: () -> Unit,
    onRestartEngine: () -> Unit,
    onOpenAbout: () -> Unit,
    onOpenFeedback: () -> Unit
) {
    val iso = space.isolation

    var showThemeDialog by remember { mutableStateOf(false) }
    var showIsolationDialog by remember { mutableStateOf(false) }
    var showStorageDialog by remember { mutableStateOf(false) }
    var showEngineDialog by remember { mutableStateOf(false) }
    var showClearCacheConfirm by remember { mutableStateOf(false) }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(16.dp)
    ) {
        Column {
            Text(
                text = "Settings",
                style = MaterialTheme.typography.headlineSmall,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.onBackground
            )
            Spacer(Modifier.height(2.dp))
            Text(
                text = "${space.name} · PocketSpace v$versionName",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }

        SettingsGroupCard(title = "Appearance") {
            SettingsRow(
                icon = if (themeMode == AppThemeMode.DARK) Icons.Rounded.DarkMode else Icons.Rounded.LightMode,
                title = "Theme",
                subtitle = "${themeMode.label} mode",
                onClick = { showThemeDialog = true }
            )
        }

        SettingsGroupCard(title = "Space & Privacy") {
            SettingsRow(
                icon = Icons.Rounded.Shield,
                title = "Isolation & Security",
                subtitle = buildString {
                    val enabledCount = listOf(
                        iso.separatePlayServices,
                        iso.isolateStorage,
                        iso.isolateClipboard,
                        iso.hideHostApps,
                        iso.requirePin
                    ).count { it }
                    append("$enabledCount active protections")
                    if (iso.requirePin) append(" · PIN locked")
                },
                onClick = { showIsolationDialog = true }
            )
            SettingsDivider()
            SettingsRow(
                icon = Icons.Rounded.FolderOpen,
                title = "File Picker & Storage Access",
                subtitle = if (hasAllFilesAccess) "Granted" else "Tap to grant All Files access",
                onClick = { showStorageDialog = true }
            )
        }

        SettingsGroupCard(title = "Maintenance & Engine") {
            SettingsRow(
                icon = Icons.Rounded.CleaningServices,
                title = "Clear Space Cache",
                subtitle = "Reset temporary cache metadata for ${space.name}",
                onClick = { showClearCacheConfirm = true }
            )
            SettingsDivider()
            SettingsRow(
                icon = Icons.Rounded.Backup,
                title = "Export Space Backup",
                subtitle = "Save ${space.name} configuration as JSON",
                onClick = onExportBackup
            )
            SettingsDivider()
            SettingsRow(
                icon = Icons.Rounded.Memory,
                title = "Virtual Engine",
                subtitle = if (engineLinked) {
                    "PocketSpace Core active · Tap to manage"
                } else {
                    "PocketSpace Core inactive · Tap for options"
                },
                onClick = { showEngineDialog = true }
            )
        }

        SettingsGroupCard(title = "Help & About") {
            SettingsRow(
                icon = Icons.Rounded.ChatBubbleOutline,
                title = "Send Feedback",
                subtitle = "Share bugs, ideas, or suggestions",
                onClick = onOpenFeedback
            )
            SettingsDivider()
            SettingsRow(
                icon = Icons.Rounded.Info,
                title = "About",
                subtitle = "Version $versionName · Aethryon Labs",
                onClick = onOpenAbout
            )
        }

        Spacer(Modifier.height(16.dp))
    }

    if (showThemeDialog) {
        AlertDialog(
            onDismissRequest = { showThemeDialog = false },
            title = { Text("Choose Theme") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    AppThemeMode.values().forEach { mode ->
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .clickable {
                                    onSelectTheme(mode)
                                    showThemeDialog = false
                                }
                                .padding(vertical = 8.dp, horizontal = 4.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            RadioButton(
                                selected = themeMode == mode,
                                onClick = {
                                    onSelectTheme(mode)
                                    showThemeDialog = false
                                }
                            )
                            Spacer(Modifier.width(8.dp))
                            Icon(
                                imageVector = if (mode == AppThemeMode.DARK) Icons.Rounded.DarkMode else Icons.Rounded.LightMode,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                modifier = Modifier.size(20.dp)
                            )
                            Spacer(Modifier.width(10.dp))
                            Text(
                                text = mode.label,
                                style = MaterialTheme.typography.bodyLarge,
                                fontWeight = if (themeMode == mode) FontWeight.SemiBold else FontWeight.Normal
                            )
                        }
                    }
                }
            },
            confirmButton = {
                TextButton(onClick = { showThemeDialog = false }) {
                    Text("Done")
                }
            }
        )
    }

    if (showIsolationDialog) {
        AlertDialog(
            onDismissRequest = { showIsolationDialog = false },
            title = { Text("Isolation & Security") },
            text = {
                Column(
                    modifier = Modifier.verticalScroll(rememberScrollState()),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    ToggleRow(
                        title = "Dedicated Play Services",
                        subtitle = "Independent Play Store container entry",
                        checked = iso.separatePlayServices,
                        onCheckedChange = { checked ->
                            onUpdateIsolation { it.copy(separatePlayServices = checked) }
                        }
                    )
                    ToggleRow(
                        title = "Isolate storage",
                        subtitle = "Keep files under /files/spaces/${space.id}",
                        checked = iso.isolateStorage,
                        onCheckedChange = { checked ->
                            onUpdateIsolation { it.copy(isolateStorage = checked) }
                        }
                    )
                    ToggleRow(
                        title = "Isolate clipboard",
                        subtitle = "Block cross-space copy leaks",
                        checked = iso.isolateClipboard,
                        onCheckedChange = { checked ->
                            onUpdateIsolation { it.copy(isolateClipboard = checked) }
                        }
                    )
                    ToggleRow(
                        title = "Hide host apps",
                        subtitle = "Limit package visibility queries",
                        checked = iso.hideHostApps,
                        onCheckedChange = { checked ->
                            onUpdateIsolation { it.copy(hideHostApps = checked) }
                        }
                    )
                    ToggleRow(
                        title = "Lock space with PIN",
                        subtitle = "Prompt for PIN when opening ${space.name}",
                        checked = iso.requirePin,
                        onCheckedChange = { checked ->
                            onUpdateIsolation { it.copy(requirePin = checked) }
                        }
                    )
                    if (iso.requirePin) {
                        OutlinedTextField(
                            value = iso.pinCode,
                            onValueChange = { raw ->
                                val clean = raw.filter(Char::isDigit).take(6)
                                onUpdateIsolation { it.copy(pinCode = clean) }
                            },
                            label = { Text("Container PIN") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth()
                        )
                    }
                }
            },
            confirmButton = {
                Button(onClick = { showIsolationDialog = false }) {
                    Text("Done")
                }
            }
        )
    }

    if (showStorageDialog) {
        AlertDialog(
            onDismissRequest = { showStorageDialog = false },
            title = { Text("File Picker & Storage Access") },
            text = {
                Text(
                    text = if (hasAllFilesAccess) {
                        "All Files access is granted. Apps inside ${space.name} can open Android's file picker to attach photos or documents."
                    } else {
                        "Grant All Files access so apps inside ${space.name} (like Messenger or Facebook) can pick and attach photos or documents from your phone storage."
                    },
                    style = MaterialTheme.typography.bodyMedium
                )
            },
            confirmButton = {
                if (hasAllFilesAccess) {
                    Button(onClick = { showStorageDialog = false }) {
                        Text("OK")
                    }
                } else {
                    Button(onClick = {
                        showStorageDialog = false
                        onRequestStorageAccess()
                    }) {
                        Text("Grant Access")
                    }
                }
            },
            dismissButton = {
                if (!hasAllFilesAccess) {
                    TextButton(onClick = { showStorageDialog = false }) {
                        Text("Cancel")
                    }
                }
            }
        )
    }

    if (showEngineDialog) {
        AlertDialog(
            onDismissRequest = { showEngineDialog = false },
            title = { Text("Virtual Engine") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(
                        text = if (engineLinked) {
                            "PocketSpace Core is active and isolating Space #${space.userId}. No Android Work Profile or DevicePolicyManager APIs are used."
                        } else {
                            "PocketSpace Core is inactive in this session. Try restarting the engine to re-initialize, or verify this APK was built with Bcore bundled."
                        },
                        style = MaterialTheme.typography.bodyMedium
                    )
                    Text(
                        text = "Emulated profile: ${iso.deviceModel} (${iso.androidVersion})",
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant
                    )
                }
            },
            confirmButton = {
                Button(onClick = {
                    showEngineDialog = false
                    onRestartEngine()
                }) {
                    Text("Restart Engine")
                }
            },
            dismissButton = {
                TextButton(onClick = { showEngineDialog = false }) {
                    Text("Close")
                }
            }
        )
    }

    if (showClearCacheConfirm) {
        AlertDialog(
            onDismissRequest = { showClearCacheConfirm = false },
            title = { Text("Clear Space Cache?") },
            text = {
                Text("This clears temporary cache metadata for ${space.name} without uninstalling any apps.")
            },
            confirmButton = {
                Button(onClick = {
                    showClearCacheConfirm = false
                    onClearCache()
                }) {
                    Text("Clear Cache")
                }
            },
            dismissButton = {
                OutlinedButton(onClick = { showClearCacheConfirm = false }) {
                    Text("Cancel")
                }
            }
        )
    }
}

@Composable
private fun SettingsGroupCard(
    title: String,
    content: @Composable () -> Unit
) {
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(
            text = title.uppercase(),
            style = MaterialTheme.typography.labelSmall,
            fontWeight = FontWeight.SemiBold,
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(horizontal = 4.dp)
        )
        Card(
            modifier = Modifier.fillMaxWidth(),
            shape = RoundedCornerShape(16.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface)
        ) {
            Column(modifier = Modifier.fillMaxWidth()) {
                content()
            }
        }
    }
}

@Composable
private fun SettingsRow(
    icon: ImageVector,
    title: String,
    subtitle: String,
    onClick: () -> Unit
) {
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .clickable(onClick = onClick)
            .padding(horizontal = 14.dp, vertical = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        Surface(
            modifier = Modifier.size(38.dp),
            shape = RoundedCornerShape(11.dp),
            color = MaterialTheme.colorScheme.primaryContainer
        ) {
            Icon(
                imageVector = icon,
                contentDescription = null,
                tint = MaterialTheme.colorScheme.onPrimaryContainer,
                modifier = Modifier.padding(9.dp)
            )
        }
        Column(modifier = Modifier.weight(1f)) {
            Text(
                text = title,
                style = MaterialTheme.typography.bodyLarge,
                fontWeight = FontWeight.Medium,
                color = MaterialTheme.colorScheme.onSurface,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
            Text(
                text = subtitle,
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis
            )
        }
        Icon(
            imageVector = Icons.Rounded.ChevronRight,
            contentDescription = null,
            tint = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.7f),
            modifier = Modifier.size(20.dp)
        )
    }
}

@Composable
private fun SettingsDivider() {
    HorizontalDivider(
        modifier = Modifier.padding(start = 66.dp, end = 14.dp),
        color = MaterialTheme.colorScheme.outline.copy(alpha = 0.45f)
    )
}

@Composable
private fun ToggleRow(
    title: String,
    subtitle: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween
    ) {
        Column(modifier = Modifier.weight(1f).padding(end = 8.dp)) {
            Text(
                text = title,
                style = MaterialTheme.typography.bodyMedium,
                fontWeight = FontWeight.Medium
            )
            Text(
                text = subtitle,
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant
            )
        }
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
