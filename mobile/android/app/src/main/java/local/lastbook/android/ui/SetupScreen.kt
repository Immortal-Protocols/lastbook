package local.lastbook.android.ui

import android.Manifest
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import local.lastbook.android.install.InstallController
import local.lastbook.android.install.InstallPhase
import local.lastbook.android.install.InstallRequest
import local.lastbook.core.LastbookCore
import local.lastbook.core.Library
import local.lastbook.core.ai.LocalAiSupport
import local.lastbook.core.install.CatalogEntry
import local.lastbook.core.install.InstallJob
import local.lastbook.core.install.InstallProgress
import local.lastbook.core.install.ItemState
import local.lastbook.core.install.Plan
import local.lastbook.core.install.PlanItem
import java.io.File

private fun bytes(n: Long): String = android.text.format.Formatter.formatFileSize(
    LastbookCore.context, n
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SetupScreen(manage: Boolean = false, onDone: () -> Unit) {
    val context = LocalContext.current
    val catalog = LastbookCore.installCatalog
    val packs = remember { catalog.packs }
    val aiCpuSupport = remember { LocalAiSupport.current() }
    val installState by InstallController.state.collectAsState()

    var packId by remember { mutableStateOf(packs.firstOrNull { it.id == "small" }?.id ?: packs.firstOrNull()?.id ?: "small") }
    var stateId by remember { mutableStateOf<String?>(null) }
    var wantAI by remember { mutableStateOf(aiCpuSupport.supported && LastbookCore.chat.aiEnabled()) }
    val totalRam = remember {
        runCatching { File("/proc/meminfo").readLines().first { it.startsWith("MemTotal:") }.split(Regex("\\s+"))[1].toLong() * 1024 }
            .getOrDefault(8L * 1024 * 1024 * 1024)
    }
    val best = remember { catalog.bestModelFor(totalRam) }
    var modelId by remember { mutableStateOf(best?.id) }
    var customUri by remember { mutableStateOf<Uri?>(null) }
    var customName by remember { mutableStateOf<String?>(null) }
    var customNeedsReselect by remember { mutableStateOf(false) }
    var showStatePicker by remember { mutableStateOf(false) }
    var showModelMenu by remember { mutableStateOf(false) }
    var targetRoot by remember { mutableStateOf(LastbookCore.library.root ?: LastbookCore.paths.root) }
    var modelsVersion by remember { mutableIntStateOf(0) }
    var jobVersion by remember { mutableIntStateOf(0) }
    var error by remember { mutableStateOf<String?>(null) }

    val pendingJob = remember(jobVersion, installState.phase) {
        InstallJob.read(LastbookCore.paths.installJobFile)
    }
    val hasPendingFirst = remember(jobVersion, installState.phase) {
        LastbookCore.paths.hasPendingFirstInstall()
    }

    val maps = remember { catalog.maps.sortedBy { it.title } }
    val stateTitle = maps.firstOrNull { it.id == stateId }?.title ?: "Choose your state"

    val notifyPermission = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { }
    val modelPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null) {
            runCatching {
                context.contentResolver.takePersistableUriPermission(
                    uri,
                    Intent.FLAG_GRANT_READ_URI_PERMISSION,
                )
            }
            customUri = uri
            customName = InstallJob.safeCustomModelName(queryName(context, uri))
            modelId = null
            customNeedsReselect = false
            error = null
        }
    }

    fun startInstall(
        usePackId: String = packId,
        useStateId: String? = stateId,
        useWantAI: Boolean = wantAI && aiCpuSupport.supported,
        useModelId: String? = modelId,
        useCustomUri: Uri? = customUri,
        useCustomName: String? = customName,
        useTargetRoot: File = targetRoot,
        useNeedsReselect: Boolean = customNeedsReselect,
    ) {
        error = null
        if (useStateId == null) {
            error = "Choose your state first."
            return
        }
        val effectiveAI = useWantAI && aiCpuSupport.supported
        val customAlreadyInstalled = effectiveAI && useCustomName != null &&
            InstallJob.isCustomModelInstalled(useTargetRoot, useCustomName)
        if (effectiveAI && useNeedsReselect && useCustomUri == null && !customAlreadyInstalled) {
            error = "Select ${useCustomName ?: "your custom GGUF file"} again before resuming, or choose another AI option."
            return
        }
        if (effectiveAI && useCustomUri != null && !customAlreadyInstalled && !isUriReadable(context, useCustomUri)) {
            customUri = null
            customNeedsReselect = true
            error = "Could not reopen ${useCustomName ?: "your custom GGUF file"}. Please select it again before resuming."
            return
        }

        val p = LastbookCore.installer.plan(
            usePackId,
            useStateId,
            effectiveAI,
            if (useCustomUri != null || customAlreadyInstalled) null else useModelId,
            targetRoot = useTargetRoot,
        )
        val destRoot = p.targetRoot ?: useTargetRoot
        if (!p.fits) {
            error = "There is not enough room: this needs ${bytes(p.peakBytes)} free and there is ${bytes(p.freeBytes)}."
            return
        }
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notifyPermission.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        val request = InstallRequest(
            packId = usePackId,
            stateId = useStateId,
            wantAI = effectiveAI,
            modelId = if (useCustomUri != null || customAlreadyInstalled) null else useModelId,
            customUri = if (effectiveAI && !customAlreadyInstalled) useCustomUri else null,
            customName = if (effectiveAI) useCustomName else null,
            targetRoot = destRoot,
            firstInstall = !manage,
        )
        InstallController.start(context, request, p)
    }

    BackHandler(enabled = manage && installState.phase == InstallPhase.IDLE) { onDone() }

    if (installState.phase == InstallPhase.RUNNING ||
        installState.phase == InstallPhase.PAUSED ||
        installState.phase == InstallPhase.FAILED
    ) {
        ProgressScreen(
            plan = installState.plan,
            progress = installState.progress,
            paused = installState.phase != InstallPhase.RUNNING,
            onPause = { InstallController.pause(context) },
            onResume = {
                val req = installState.request
                if (req != null && req.wantAI && req.customUri != null &&
                    !InstallJob.isCustomModelInstalled(req.targetRoot, req.customName) &&
                    !isUriReadable(context, req.customUri)
                ) {
                    // Permission expired while paused: return to Setup form and ask to re-select the custom GGUF.
                    packId = req.packId
                    stateId = req.stateId
                    wantAI = true
                    modelId = null
                    customUri = null
                    customName = req.customName
                    customNeedsReselect = true
                    targetRoot = req.targetRoot
                    error = "Your custom GGUF file (${req.customName ?: "custom model"}) needs to be selected again before resuming."
                    InstallController.returnToSetup(context)
                } else {
                    InstallController.resume(context)
                }
            },
            onCancel = {
                InstallController.cancel(context)
                jobVersion++
            },
            onDone = {
                InstallController.acknowledgeDone()
                onDone()
            },
            error = installState.error,
        )
        return
    }

    if (installState.phase == InstallPhase.DONE) {
        AlertDialog(
            onDismissRequest = {
                InstallController.acknowledgeDone()
                onDone()
            },
            title = { Text("Lastbook is ready") },
            text = { Text("Your library, map and local AI are installed. Everything works offline from here.") },
            confirmButton = {
                Button(onClick = {
                    InstallController.acknowledgeDone()
                    onDone()
                }) { Text("Start") }
            },
        )
    }

    Scaffold(topBar = {
        TopAppBar(
            title = { Text(if (manage) "Library and downloads" else "Set up Lastbook") },
            navigationIcon = {
                if (manage) {
                    IconButton(onClick = onDone) {
                        Icon(Icons.AutoMirrored.Filled.ArrowBack, contentDescription = "Back")
                    }
                }
            },
        )
    }) { pad ->
        Column(
            Modifier.fillMaxSize().padding(pad).verticalScroll(rememberScrollState()).padding(20.dp),
            verticalArrangement = Arrangement.spacedBy(18.dp),
        ) {
            Text(
                if (manage) "Change what is on this phone. Downloads are checked, then unpacked; an old library is kept until you delete it."
                else "Choose what to keep on this phone. Lastbook never looks up your location and works offline after this.",
                style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            if (pendingJob != null && ((!manage && hasPendingFirst) || (manage && pendingJob.firstInstall == false))) {
                val pendingTarget = pendingJob.targetRoot?.let(::File) ?: targetRoot
                val pendingCustomInstalled = pendingJob.isCustomModel &&
                    InstallJob.isCustomModelInstalled(pendingTarget, pendingJob.customModelName)
                val pendingCustomUri = if (pendingJob.isCustomModel && !pendingCustomInstalled) {
                    parseReadableUri(context, pendingJob.customModelUri)
                } else {
                    null
                }
                val pendingNeedsCustomReselect = pendingJob.isCustomModel &&
                    aiCpuSupport.supported &&
                    !pendingCustomInstalled &&
                    pendingCustomUri == null

                Card {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Text("An install was interrupted", fontWeight = FontWeight.SemiBold)
                        if (pendingNeedsCustomReselect) {
                            Text(
                                "Your partial download is kept, but your custom GGUF file (${pendingJob.customModelName ?: "custom model"}) needs to be selected again before resuming.",
                                style = MaterialTheme.typography.bodySmall,
                            )
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                Button(onClick = {
                                    packId = pendingJob.packId
                                    stateId = pendingJob.stateId
                                    wantAI = aiCpuSupport.supported
                                    modelId = null
                                    customUri = null
                                    customName = pendingJob.customModelName
                                    customNeedsReselect = true
                                    targetRoot = pendingTarget
                                    modelPicker.launch(arrayOf("application/octet-stream", "application/x-gguf", "*/*"))
                                }) { Text("Select GGUF file…") }
                                OutlinedButton(onClick = {
                                    packId = pendingJob.packId
                                    stateId = pendingJob.stateId
                                    wantAI = false
                                    modelId = null
                                    customUri = null
                                    customName = null
                                    customNeedsReselect = false
                                    targetRoot = pendingTarget
                                    startInstall(
                                        usePackId = pendingJob.packId,
                                        useStateId = pendingJob.stateId,
                                        useWantAI = false,
                                        useModelId = null,
                                        useCustomUri = null,
                                        useCustomName = null,
                                        useTargetRoot = pendingTarget,
                                        useNeedsReselect = false,
                                    )
                                }) { Text("Resume without AI") }
                            }
                        } else {
                            Text(
                                "Your partial download is kept. Resume to carry on from where it stopped.",
                                style = MaterialTheme.typography.bodySmall,
                            )
                            OutlinedButton(onClick = {
                                val nextAI = pendingJob.wantAI && aiCpuSupport.supported
                                packId = pendingJob.packId
                                stateId = pendingJob.stateId
                                wantAI = nextAI
                                modelId = if (pendingJob.isCustomModel) null else pendingJob.modelId
                                customUri = if (nextAI) pendingCustomUri else null
                                customName = if (nextAI && pendingJob.isCustomModel) pendingJob.customModelName else null
                                customNeedsReselect = false
                                targetRoot = pendingTarget
                                startInstall(
                                    usePackId = pendingJob.packId,
                                    useStateId = pendingJob.stateId,
                                    useWantAI = nextAI,
                                    useModelId = if (pendingJob.isCustomModel) null else pendingJob.modelId,
                                    useCustomUri = if (nextAI) pendingCustomUri else null,
                                    useCustomName = if (nextAI && pendingJob.isCustomModel) pendingJob.customModelName else null,
                                    useTargetRoot = pendingTarget,
                                    useNeedsReselect = false,
                                )
                            }) { Text("Resume install") }
                        }
                    }
                }
            }

            Section("Your state") {
                Text("Lastbook installs your state's detailed map. It doesn't look up your location; you choose.",
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                OutlinedButton(onClick = { showStatePicker = true }, modifier = Modifier.fillMaxWidth()) {
                    Text(stateTitle, modifier = Modifier.weight(1f)); Icon(Icons.Default.ExpandMore, null)
                }
            }

            Section("Library size") {
                val freeAtTarget = LastbookCore.installer.freeSpaceFor(targetRoot)
                val targetHasLib = Library.looksLikeLibrary(targetRoot)
                val targetInstalledPack = if (targetHasLib) LastbookCore.installer.installedPack(targetRoot) else null
                for (p in packs) {
                    val fits = p.downloadBytes + 2_000_000_000L <= freeAtTarget || targetInstalledPack == p.id
                    Row(
                        Modifier.fillMaxWidth().clickable(enabled = fits) { packId = p.id }.padding(vertical = 8.dp),
                        verticalAlignment = Alignment.Top,
                    ) {
                        RadioButton(selected = packId == p.id, onClick = { if (fits) packId = p.id }, enabled = fits)
                        Column(Modifier.weight(1f)) {
                            Text(p.title, fontWeight = FontWeight.SemiBold)
                            Text("${bytes(p.downloadBytes)} download · ${bytes(p.installedBytes)} installed · ${bytes(p.downloadBytes + p.installedBytes + 2_000_000_000L)} free while installing",
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (!fits) Text("Not enough space on this phone for this size. Free some space or choose a smaller library.",
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                        }
                    }
                }
            }

            Section("Local AI") {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text("Add local AI", fontWeight = FontWeight.SemiBold)
                        Text(
                            when {
                                !aiCpuSupport.supported ->
                                    "This phone’s processor lacks the ARMv8.2 instructions (FP16 and dot-product) required by the local AI. Chat still shows the library pages that match."
                                wantAI -> "Answers are written on this phone from the library only."
                                else -> "Without it, Chat shows the library pages that match."
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    Switch(
                        checked = wantAI && aiCpuSupport.supported,
                        enabled = aiCpuSupport.supported,
                        onCheckedChange = {
                            wantAI = it
                            LastbookCore.chat.setAiEnabled(it)
                        },
                    )
                }
                if (wantAI && aiCpuSupport.supported) {
                    Box {
                        OutlinedButton(onClick = { showModelMenu = true }, modifier = Modifier.fillMaxWidth()) {
                            Text(modelLabel(catalog, modelId, customName) + " · " + bytes(catalog.model(modelId ?: "")?.downloadBytes ?: 0),
                                modifier = Modifier.weight(1f))
                            Icon(Icons.Default.ExpandMore, null)
                        }
                        DropdownMenu(expanded = showModelMenu, onDismissRequest = { showModelMenu = false }) {
                            DropdownMenuItem(text = { Text("Auto (best for this phone: ${best?.title ?: "none"})") }, onClick = {
                                modelId = best?.id; customUri = null; customName = null; customNeedsReselect = false; showModelMenu = false
                            })
                            for (m in catalog.models.filter { it.available }) {
                                val fits = m.memoryBytes < totalRam
                                DropdownMenuItem(
                                    text = {
                                        Column {
                                            Text(m.title + if (m.id == best?.id) " · recommended" else "")
                                            Text("${bytes(m.downloadBytes)} · " + if (fits) "fits this phone" else "may not fit this phone's memory",
                                                style = MaterialTheme.typography.bodySmall)
                                        }
                                    },
                                    onClick = {
                                        modelId = m.id; customUri = null; customName = null; customNeedsReselect = false; showModelMenu = false
                                    },
                                )
                            }
                            DropdownMenuItem(text = { Text("Use my own GGUF file…") }, onClick = {
                                showModelMenu = false
                                modelPicker.launch(arrayOf("application/octet-stream", "application/x-gguf", "*/*"))
                            })
                        }
                    }
                    val selectedModel = catalog.model(modelId ?: "")
                    if (customName == null && selectedModel != null && selectedModel.memoryBytes >= totalRam) {
                        Text(
                            "This phone may not have enough memory for ${selectedModel.title}; you can still install it and Lastbook will check the fit.",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.error,
                        )
                    }
                    if (customName != null) {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(
                                if (customNeedsReselect && customUri == null) {
                                    "Needs re-selection: $customName"
                                } else {
                                    "Selected: $customName (unverified file you chose)"
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = if (customNeedsReselect && customUri == null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurface,
                                modifier = Modifier.weight(1f),
                            )
                            if (customNeedsReselect && customUri == null) {
                                TextButton(onClick = {
                                    modelPicker.launch(arrayOf("application/octet-stream", "application/x-gguf", "*/*"))
                                }) { Text("Select") }
                            }
                            TextButton(onClick = {
                                customUri = null; customName = null; customNeedsReselect = false; modelId = best?.id
                            }) { Text("Remove") }
                        }
                    }
                    val existingModels = remember(targetRoot, modelsVersion) {
                        File(targetRoot, "models").listFiles()?.filter { it.isFile && it.name.endsWith(".gguf") }.orEmpty()
                    }
                    for (mf in existingModels) {
                        val isCatalog = catalog.models.any { it.files.any { f -> f.name == mf.name } }
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(mf.name + (if (isCatalog) " (installed)" else " (unverified custom model)"),
                                style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
                            TextButton(onClick = {
                                mf.delete()
                                if (LastbookCore.chat.selectedModelFile() == mf.name) LastbookCore.chat.setSelectedModel(null)
                                LastbookCore.chat.release()
                                modelsVersion++
                            }) { Text("Delete") }
                        }
                    }
                }
            }

            Section("Where to save it") {
                Text(targetRoot.absolutePath, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    val buttonPadding = PaddingValues(horizontal = 8.dp, vertical = 8.dp)
                    val externalRoot = LastbookCore.paths.defaultRoot
                    val internalRoot = LastbookCore.paths.internalRoot
                    if (targetRoot.absolutePath == externalRoot.absolutePath) {
                        FilledTonalButton(
                            onClick = { targetRoot = externalRoot },
                            modifier = Modifier.weight(1f),
                            contentPadding = buttonPadding,
                        ) { Text("External app", maxLines = 1, overflow = TextOverflow.Ellipsis) }
                    } else {
                        OutlinedButton(
                            onClick = { targetRoot = externalRoot },
                            modifier = Modifier.weight(1f),
                            contentPadding = buttonPadding,
                        ) { Text("External app", maxLines = 1, overflow = TextOverflow.Ellipsis) }
                    }
                    if (targetRoot.absolutePath == internalRoot.absolutePath) {
                        FilledTonalButton(
                            onClick = { targetRoot = internalRoot },
                            modifier = Modifier.weight(1f),
                            contentPadding = buttonPadding,
                        ) { Text("Internal app", maxLines = 1, overflow = TextOverflow.Ellipsis) }
                    } else {
                        OutlinedButton(
                            onClick = { targetRoot = internalRoot },
                            modifier = Modifier.weight(1f),
                            contentPadding = buttonPadding,
                        ) { Text("Internal app", maxLines = 1, overflow = TextOverflow.Ellipsis) }
                    }
                }
            }

            val effectiveAI = wantAI && aiCpuSupport.supported
            val preview = LastbookCore.installer.plan(
                packId,
                stateId,
                effectiveAI,
                if (customUri != null || customName != null) null else modelId,
                targetRoot = targetRoot,
            )
            Card {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("What will be installed", fontWeight = FontWeight.SemiBold)
                    for (i in preview.items) if (i.state != ItemState.OPTED_OUT) {
                        Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Text(i.title, modifier = Modifier.weight(1f))
                                Text(itemStateLabel(i.state, i), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            }
                            i.note?.let { note ->
                                Text(
                                    note,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = if (i.state == ItemState.UNAVAILABLE || i.kind == CatalogEntry.Kind.MODEL) {
                                        MaterialTheme.colorScheme.error
                                    } else {
                                        MaterialTheme.colorScheme.onSurfaceVariant
                                    },
                                )
                            }
                        }
                    }
                    if (customName != null && effectiveAI) {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text("Custom AI ($customName)", modifier = Modifier.weight(1f))
                            Text(
                                if (customNeedsReselect && customUri == null) "Select again" else "Unverified GGUF",
                                style = MaterialTheme.typography.bodySmall,
                                color = if (customNeedsReselect && customUri == null) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                    HorizontalDivider()
                    Text("To download: ${bytes(preview.downloadBytes)} · Room needed: ${bytes(preview.peakBytes)} · Free: ${bytes(preview.freeBytes)}",
                        style = MaterialTheme.typography.bodySmall)
                }
            }

            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            Button(
                onClick = { startInstall() },
                enabled = stateId != null && (preview.items.any { it.state == ItemState.TO_DOWNLOAD } || (effectiveAI && customUri != null)),
                modifier = Modifier.fillMaxWidth(),
            ) { Text(if (manage) "Install or update" else "Install") }
            Spacer(Modifier.height(24.dp))
        }
    }

    if (showStatePicker) {
        StatePicker(maps, stateId) { stateId = it; showStatePicker = false }
    }
}

private fun modelLabel(catalog: local.lastbook.core.install.InstallCatalog, id: String?, custom: String?): String =
    when {
        custom != null -> "Custom model"
        id == null -> "No model"
        catalog.model(id) != null -> catalog.model(id)!!.title
        else -> "Auto"
    }

private fun itemStateLabel(state: ItemState, item: PlanItem): String = when (state) {
    ItemState.INSTALLED -> "Installed"
    ItemState.TO_DOWNLOAD -> if (item.downloadBytes > 0) "To download: ${bytes(item.downloadBytes)}" else "Included"
    ItemState.UNAVAILABLE -> "Not available"
    ItemState.OPTED_OUT -> "Off"
    ItemState.DOWNLOADING -> "Downloading"
    ItemState.CHECKING -> "Checking"
    ItemState.UNPACKING -> "Unpacking"
    ItemState.FINISHING -> "Finishing"
    ItemState.DONE -> "Done"
    ItemState.FAILED -> "Failed"
}

@Composable
private fun Section(title: String, content: @Composable () -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(title, style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
        content()
    }
}

@Composable
private fun StatePicker(maps: List<CatalogEntry>, selected: String?, onPick: (String) -> Unit) {
    var q by remember { mutableStateOf("") }
    val shown = maps.filter { q.isBlank() || it.title.contains(q, ignoreCase = true) || it.id.contains(q, ignoreCase = true) }
    AlertDialog(
        onDismissRequest = { },
        title = { Text("Choose your state") },
        text = {
            Column {
                OutlinedTextField(value = q, onValueChange = { q = it }, label = { Text("Search states") }, singleLine = true)
                Spacer(Modifier.height(8.dp))
                LazyColumn(Modifier.height(380.dp)) {
                    items(shown, key = { it.id }) { m ->
                        Row(
                            Modifier.fillMaxWidth().clickable { onPick(m.id) }.padding(vertical = 12.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(selected = m.id == selected, onClick = { onPick(m.id) })
                            Column(Modifier.weight(1f)) {
                                Text(m.title)
                                Text("${bytes(m.downloadBytes)} map", style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }
        },
        confirmButton = { TextButton(onClick = {}) { Text("") } },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ProgressScreen(
    plan: Plan?, progress: InstallProgress?, paused: Boolean,
    onPause: () -> Unit, onResume: () -> Unit, onCancel: () -> Unit, onDone: () -> Unit,
    error: String?,
) {
    val items = plan?.items?.filter { it.state == ItemState.TO_DOWNLOAD } ?: emptyList()
    val active = progress
    Scaffold(topBar = { TopAppBar(title = { Text("Installing Lastbook") }) }) { pad ->
        Column(Modifier.fillMaxSize().padding(pad).padding(20.dp), verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Text(if (paused) "Paused" else "Downloading and checking", style = MaterialTheme.typography.titleLarge)
            Text(
                "Downloads continue in the background while the notification is shown. If Android pauses the background service (including Android 15’s background time limit) or the app stops, reopen Lastbook and tap Resume to continue from your saved progress.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            if (active != null) {
                val now = active.overallDone + active.itemDone
                val fraction = if (active.overallTotal > 0) (now.toFloat() / active.overallTotal).coerceIn(0f, 1f) else 0f
                LinearProgressIndicator(progress = { fraction }, modifier = Modifier.fillMaxWidth())
                Text("${bytes(now)} of ${bytes(active.overallTotal)}", style = MaterialTheme.typography.bodySmall)
            } else CircularProgressIndicator()
            LazyColumn(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                items(items, key = { it.key }) { item ->
                    val state = if (active?.itemKey == item.key) active.state else item.state
                    Card {
                        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            Text(item.title, fontWeight = FontWeight.SemiBold)
                            Text(if (active?.itemKey == item.key) stateLabel(active) else itemStateLabel(state, item),
                                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (active?.itemKey == item.key && active.itemTotal > 0) {
                                LinearProgressIndicator(progress = { (active.itemDone.toFloat() / active.itemTotal).coerceIn(0f, 1f) },
                                    modifier = Modifier.fillMaxWidth())
                                Text("${bytes(active.itemDone)} of ${bytes(active.itemTotal)}", style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                }
            }
            error?.let { Text(it, color = MaterialTheme.colorScheme.error) }
            Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                if (paused) Button(onClick = onResume, modifier = Modifier.weight(1f)) { Text("Resume") }
                else OutlinedButton(onClick = onPause, modifier = Modifier.weight(1f)) { Text("Pause") }
                OutlinedButton(onClick = onCancel) { Text("Cancel") }
            }
            if (active?.state == ItemState.DONE && !paused) Button(onClick = onDone, modifier = Modifier.fillMaxWidth()) { Text("Open Lastbook") }
        }
    }
}

private fun stateLabel(p: InstallProgress): String = when (p.state) {
    ItemState.DOWNLOADING -> "Downloading ${bytes(p.itemDone)} of ${bytes(p.itemTotal)}"
    ItemState.CHECKING -> "Checking the file"
    ItemState.UNPACKING -> "Unpacking"
    ItemState.FINISHING -> "Finishing"
    ItemState.DONE -> "Done"
    ItemState.FAILED -> p.error ?: "Failed"
    else -> p.message
}

private fun queryName(context: Context, uri: Uri): String? = runCatching {
    context.contentResolver.query(uri, null, null, null, null)?.use { c ->
        val i = c.getColumnIndex(android.provider.OpenableColumns.DISPLAY_NAME)
        if (i >= 0 && c.moveToFirst()) c.getString(i) else null
    }
}.getOrNull()

private fun parseReadableUri(context: Context, uriString: String?): Uri? {
    if (uriString.isNullOrBlank()) return null
    val uri = runCatching { Uri.parse(uriString) }.getOrNull() ?: return null
    return uri.takeIf { isUriReadable(context, it) }
}

private fun isUriReadable(context: Context, uri: Uri): Boolean = runCatching {
    context.contentResolver.openInputStream(uri)?.use { it.read() >= 0 } == true
}.getOrDefault(false)
