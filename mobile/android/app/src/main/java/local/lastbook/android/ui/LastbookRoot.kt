package local.lastbook.android.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import local.lastbook.android.install.InstallController
import local.lastbook.android.install.InstallPhase
import local.lastbook.core.LastbookCore

@Composable
fun LastbookRoot() {
    var hasLibrary by remember { mutableStateOf(LastbookCore.reloadLibrary()) }
    var setup by remember { mutableStateOf(!hasLibrary || LastbookCore.paths.hasPendingFirstInstall()) }
    var manage by remember { mutableStateOf(false) }
    val installState by InstallController.state.collectAsState()
    val hasActiveInstall = installState.phase != InstallPhase.IDLE

    if (setup || hasActiveInstall) {
        SetupScreen(
            manage = manage || (hasActiveInstall && installState.request?.firstInstall == false),
            onDone = {
                InstallController.acknowledgeDone()
                hasLibrary = LastbookCore.reloadLibrary()
                setup = !hasLibrary || LastbookCore.paths.hasPendingFirstInstall()
                manage = false
            },
        )
    } else {
        MainShell(onManage = { manage = true; setup = true })
    }
}
