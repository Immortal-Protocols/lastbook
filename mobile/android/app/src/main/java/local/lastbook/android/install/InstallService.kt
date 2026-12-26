package local.lastbook.android.install

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.Uri
import android.os.Build
import android.os.IBinder
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import local.lastbook.android.MainActivity
import local.lastbook.core.LastbookCore
import local.lastbook.core.Library
import local.lastbook.core.install.InstallJob
import local.lastbook.core.install.InstallProgress
import local.lastbook.core.install.ItemState
import local.lastbook.core.install.Plan
import java.io.File

enum class InstallPhase { IDLE, RUNNING, PAUSED, FAILED, DONE }

data class InstallRequest(
    val packId: String,
    val stateId: String?,
    val wantAI: Boolean,
    val modelId: String?,
    val customUri: Uri?,
    val customName: String?,
    val targetRoot: File,
    val firstInstall: Boolean,
) {
    fun toJob(): InstallJob = InstallJob(
        packId = packId,
        stateId = stateId,
        modelId = modelId,
        wantAI = wantAI,
        targetRoot = targetRoot.absolutePath,
        firstInstall = firstInstall,
        customModelUri = customUri?.toString(),
        customModelName = customName?.let { InstallJob.safeCustomModelName(it) },
    )
}

data class InstallSessionState(
    val phase: InstallPhase = InstallPhase.IDLE,
    val plan: Plan? = null,
    val progress: InstallProgress? = null,
    val error: String? = null,
    val request: InstallRequest? = null,
    val timedOut: Boolean = false,
)

/**
 * Process-scoped coordinator between [InstallService] and Compose UI.
 *
 * The install coroutine runs inside [InstallService] (not in a Compose UI scope), so leaving or recreating the
 * activity does not cancel an in-flight download. If the user pauses, or Android stops the foreground service
 * (including the Android 15 `dataSync` background time limit), `install-job.json` and partial `.part` files remain on
 * disk so reopening Lastbook resumes cleanly from where it stopped.
 */
object InstallController {
    private val _state = MutableStateFlow(InstallSessionState())
    val state: StateFlow<InstallSessionState> = _state.asStateFlow()

    @Volatile internal var pauseRequested: Boolean = false
    @Volatile internal var cancelRequested: Boolean = false
    @Volatile internal var timeoutRequested: Boolean = false
    @Volatile private var cancelActiveJob: (() -> Unit)? = null

    fun start(context: Context, request: InstallRequest, plan: Plan) {
        pauseRequested = false
        cancelRequested = false
        timeoutRequested = false
        InstallJob.write(LastbookCore.paths.installJobFile, request.toJob())
        _state.value = InstallSessionState(
            phase = InstallPhase.RUNNING,
            plan = plan,
            progress = null,
            error = null,
            request = request,
            timedOut = false,
        )
        InstallService.start(context)
    }

    fun pause(context: Context) {
        pauseRequested = true
        cancelActiveJob?.invoke()
        val cur = _state.value
        if (cur.phase == InstallPhase.RUNNING) {
            _state.value = cur.copy(phase = InstallPhase.PAUSED, error = null, timedOut = false)
        }
        InstallService.stop(context)
    }

    fun resume(context: Context): Boolean {
        val req = _state.value.request ?: return false
        val plan = LastbookCore.installer.plan(
            req.packId,
            req.stateId,
            req.wantAI,
            if (req.customUri != null) null else req.modelId,
            targetRoot = req.targetRoot,
        )
        start(context, req, plan)
        return true
    }

    fun cancel(context: Context) {
        cancelRequested = true
        pauseRequested = true
        cancelActiveJob?.invoke()
        LastbookCore.paths.installJobFile.delete()
        _state.value = InstallSessionState(phase = InstallPhase.IDLE)
        InstallService.stop(context)
    }

    fun acknowledgeDone() {
        if (_state.value.phase == InstallPhase.DONE) {
            _state.value = InstallSessionState(phase = InstallPhase.IDLE)
        }
    }

    /** Stops the service and returns UI to Setup without deleting `install-job.json` (e.g. to re-pick a custom GGUF). */
    fun returnToSetup(context: Context) {
        pauseRequested = true
        cancelActiveJob?.invoke()
        _state.value = InstallSessionState(phase = InstallPhase.IDLE)
        InstallService.stop(context)
    }

    internal fun attachCancel(cancelFn: () -> Unit) {
        cancelActiveJob = cancelFn
    }

    internal fun detachService() {
        cancelActiveJob = null
    }

    internal fun updateProgress(progress: InstallProgress) {
        val cur = _state.value
        if (cur.phase == InstallPhase.RUNNING) {
            _state.value = cur.copy(progress = progress)
        }
    }

    internal fun markDone() {
        val cur = _state.value
        _state.value = cur.copy(phase = InstallPhase.DONE, error = null, timedOut = false)
    }

    internal fun markPaused(message: String? = null, timedOut: Boolean = false) {
        val cur = _state.value
        if (cur.phase != InstallPhase.IDLE && cur.phase != InstallPhase.DONE) {
            _state.value = cur.copy(phase = InstallPhase.PAUSED, error = message, timedOut = timedOut)
        }
    }

    internal fun markTimedOut() {
        markPaused(
            message = "Android paused the background download after reaching its background time limit. Tap Resume to continue from where it stopped.",
            timedOut = true,
        )
    }

    internal fun markStoppedExternally() {
        markPaused(
            message = "The background install service stopped. Tap Resume to continue from where it stopped.",
            timedOut = false,
        )
    }

    internal fun markFailed(message: String) {
        val cur = _state.value
        if (cur.phase != InstallPhase.IDLE) {
            _state.value = cur.copy(phase = InstallPhase.FAILED, error = message, timedOut = false)
        }
    }

    /** Test helper to reset in-memory controller state between test cases. */
    internal fun resetForTest() {
        pauseRequested = false
        cancelRequested = false
        timeoutRequested = false
        cancelActiveJob = null
        _state.value = InstallSessionState(phase = InstallPhase.IDLE)
    }

    /** Test helper to install a synthetic session state without launching a real network download. */
    internal fun setStateForTest(state: InstallSessionState) {
        _state.value = state
    }
}

/**
 * Foreground `dataSync` service that actually owns and executes the install coroutine.
 *
 * Handles Android 15+ `dataSync` foreground-service timeouts via [onTimeout] by pausing gracefully, preserving
 * `install-job.json` and partial `.part` files on disk, notifying the user to reopen and resume, and calling
 * [stopSelf] immediately.
 */
class InstallService : Service() {
    companion object {
        const val CHANNEL = "lastbook-install"
        const val NOTIFICATION_ID = 41
        const val PAUSED_NOTIFICATION_ID = 42

        fun start(context: Context) {
            val i = Intent(context, InstallService::class.java)
            if (Build.VERSION.SDK_INT >= 26) context.startForegroundService(i) else context.startService(i)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, InstallService::class.java))
        }

        internal fun selectedModelFile(modelId: String?, customName: String?): String? =
            if (!customName.isNullOrBlank()) InstallJob.safeCustomModelName(customName)
            else LastbookCore.installCatalog.model(modelId ?: "")?.files?.firstOrNull()?.name

        internal fun copyCustomModel(
            context: Context,
            uri: Uri,
            name: String,
            targetRoot: File,
            isCancelled: () -> Boolean = { false },
        ) {
            val dir = targetRoot.resolve("models").apply { mkdirs() }
            val safeName = InstallJob.safeCustomModelName(name)
            val tmp = File(dir, "$safeName.part")
            val dst = File(dir, safeName)
            context.contentResolver.openInputStream(uri)?.use { input ->
                val header = ByteArray(4)
                val n = input.read(header)
                if (n < 4 || String(header, Charsets.US_ASCII) != "GGUF") {
                    throw IllegalStateException("That file is not a GGUF model (missing GGUF header).")
                }
                tmp.outputStream().use { out ->
                    out.write(header, 0, 4)
                    val buf = ByteArray(256 * 1024)
                    while (true) {
                        if (isCancelled()) {
                            tmp.delete()
                            throw CancellationException("cancelled")
                        }
                        val read = input.read(buf)
                        if (read < 0) break
                        out.write(buf, 0, read)
                    }
                }
            } ?: throw IllegalStateException("Could not open the selected model file. Select it again to resume.")
            if (dst.exists()) dst.delete()
            if (!tmp.renameTo(dst)) {
                tmp.delete()
                throw IllegalStateException("Could not save the selected model file.")
            }
        }
    }

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    @Volatile private var activeJob: Job? = null
    private var lastNotifyMs: Long = 0L
    private var lastNotifyState: ItemState? = null
    private var lastNotifyKey: String? = null

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        ensureChannel()
        val nm = getSystemService(NotificationManager::class.java)
        nm.cancel(PAUSED_NOTIFICATION_ID)
        startForegroundCompat(
            buildProgressNotification(
                title = "Installing Lastbook",
                text = "Preparing download…",
                max = 0,
                progress = 0,
                indeterminate = true,
            ),
        )

        val current = InstallController.state.value
        val request = current.request
        val plan = current.plan
        if (current.phase != InstallPhase.RUNNING || request == null || plan == null) {
            ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
            stopSelf(startId)
            return START_NOT_STICKY
        }

        if (activeJob?.isActive == true) {
            return START_NOT_STICKY
        }

        val job = serviceScope.launch {
            runInstall(request, plan, startId)
        }
        activeJob = job
        InstallController.attachCancel { job.cancel(CancellationException("user-stop")) }
        return START_NOT_STICKY
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        handleSystemTimeout(startId)
    }

    internal fun handleSystemTimeout(startId: Int = -1) {
        InstallController.timeoutRequested = true
        activeJob?.cancel(CancellationException("fgs-timeout"))
        InstallController.markTimedOut()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        postPausedNotification(
            title = "Lastbook install paused",
            text = "Android reached its background time limit. Open Lastbook and tap Resume to continue.",
        )
        if (startId >= 0) stopSelf(startId) else stopSelf()
    }

    override fun onDestroy() {
        val stillRunning = InstallController.state.value.phase == InstallPhase.RUNNING &&
            !InstallController.pauseRequested &&
            !InstallController.cancelRequested &&
            !InstallController.timeoutRequested
        if (stillRunning) {
            InstallController.markStoppedExternally()
        }
        InstallController.detachService()
        serviceScope.cancel()
        super.onDestroy()
    }

    private suspend fun runInstall(request: InstallRequest, plan: Plan, startId: Int) {
        val destRoot = plan.targetRoot ?: request.targetRoot
        val cancelled: () -> Boolean = {
            InstallController.pauseRequested || InstallController.cancelRequested || InstallController.timeoutRequested
        }
        try {
            LastbookCore.installer.run(
                plan = plan,
                onProgress = { pr ->
                    InstallController.updateProgress(pr)
                    maybeNotifyProgress(pr)
                    if (cancelled()) throw CancellationException("paused")
                },
                isCancelled = cancelled,
            )
            if (request.wantAI && request.customUri != null && !request.customName.isNullOrBlank()) {
                val safeName = InstallJob.safeCustomModelName(request.customName)
                if (!InstallJob.isCustomModelInstalled(destRoot, safeName)) {
                    val copyProgress = InstallProgress(
                        itemKey = "model:custom",
                        itemTitle = "Local AI ($safeName)",
                        state = ItemState.FINISHING,
                        itemDone = 0L,
                        itemTotal = 0L,
                        overallDone = plan.downloadBytes,
                        overallTotal = plan.downloadBytes,
                        message = "Copying custom model",
                    )
                    InstallController.updateProgress(copyProgress)
                    notifyProgressNow(
                        title = "Installing Lastbook",
                        text = "Copying $safeName…",
                        max = 0,
                        progress = 0,
                        indeterminate = true,
                    )
                    copyCustomModel(applicationContext, request.customUri, safeName, destRoot, isCancelled = cancelled)
                }
                if (Library.looksLikeLibrary(destRoot)) {
                    LastbookCore.paths.root = destRoot
                }
            }
            LastbookCore.chat.setAiEnabled(request.wantAI)
            if (request.wantAI) {
                LastbookCore.chat.setSelectedModel(selectedModelFile(request.modelId, request.customName))
            }
            LastbookCore.paths.installJobFile.delete()
            LastbookCore.reloadLibrary()
            InstallController.markDone()
        } catch (_: CancellationException) {
            when {
                InstallController.cancelRequested -> {
                    LastbookCore.paths.installJobFile.delete()
                }
                InstallController.timeoutRequested -> {
                    InstallController.markTimedOut()
                }
                InstallController.pauseRequested -> {
                    InstallController.markPaused(message = null, timedOut = false)
                }
                else -> {
                    InstallController.markStoppedExternally()
                }
            }
        } catch (e: Exception) {
            InstallController.markFailed(e.message ?: "Install failed.")
        } finally {
            ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
            stopSelf(startId)
        }
    }

    private fun startForegroundCompat(notification: Notification) {
        val type = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
        } else {
            0
        }
        ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, type)
    }

    private fun ensureChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            val nm = getSystemService(NotificationManager::class.java)
            nm.createNotificationChannel(NotificationChannel(CHANNEL, "Downloads", NotificationManager.IMPORTANCE_LOW))
        }
    }

    private fun openPendingIntent(): PendingIntent {
        val open = Intent(this, MainActivity::class.java).apply {
            addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        }
        return PendingIntent.getActivity(
            this,
            0,
            open,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun maybeNotifyProgress(pr: InstallProgress) {
        val now = SystemClock.elapsedRealtime()
        val changedPhase = pr.state != lastNotifyState || pr.itemKey != lastNotifyKey
        if (!changedPhase && now - lastNotifyMs < 500L) return
        lastNotifyMs = now
        lastNotifyState = pr.state
        lastNotifyKey = pr.itemKey

        val total = pr.overallTotal
        val done = (pr.overallDone + pr.itemDone).coerceIn(0L, total.coerceAtLeast(1L))
        val pct = if (total > 0L) ((done * 100L) / total).toInt().coerceIn(0, 100) else 0
        val text = when (pr.state) {
            ItemState.DOWNLOADING -> if (total > 0L) "Downloading ${pr.itemTitle} ($pct%)" else "Downloading ${pr.itemTitle}"
            ItemState.CHECKING -> "Checking ${pr.itemTitle}"
            ItemState.UNPACKING -> "Unpacking ${pr.itemTitle}"
            ItemState.FINISHING -> "Finishing ${pr.itemTitle}"
            else -> pr.itemTitle
        }
        notifyProgressNow(
            title = "Installing Lastbook",
            text = text,
            max = if (total > 0L) 100 else 0,
            progress = pct,
            indeterminate = total <= 0L || pr.state != ItemState.DOWNLOADING,
        )
    }

    private fun notifyProgressNow(title: String, text: String, max: Int, progress: Int, indeterminate: Boolean) {
        val nm = getSystemService(NotificationManager::class.java)
        nm.notify(NOTIFICATION_ID, buildProgressNotification(title, text, max, progress, indeterminate))
    }

    private fun buildProgressNotification(
        title: String,
        text: String,
        max: Int,
        progress: Int,
        indeterminate: Boolean,
    ): Notification = NotificationCompat.Builder(this, CHANNEL)
        .setSmallIcon(android.R.drawable.stat_sys_download)
        .setContentTitle(title)
        .setContentText(text)
        .setContentIntent(openPendingIntent())
        .setOngoing(true)
        .setOnlyAlertOnce(true)
        .setProgress(max, progress, indeterminate)
        .build()

    private fun postPausedNotification(title: String, text: String) {
        ensureChannel()
        val nm = getSystemService(NotificationManager::class.java)
        val n = NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_download_done)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setContentIntent(openPendingIntent())
            .setAutoCancel(true)
            .setOngoing(false)
            .build()
        nm.notify(PAUSED_NOTIFICATION_ID, n)
    }
}
