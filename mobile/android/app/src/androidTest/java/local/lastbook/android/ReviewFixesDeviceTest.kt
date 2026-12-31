package local.lastbook.android

import android.graphics.Color
import android.graphics.Paint
import android.graphics.pdf.PdfDocument
import android.net.Uri
import android.system.Os
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.test.ext.junit.runners.AndroidJUnit4
import local.lastbook.android.install.InstallController
import local.lastbook.android.install.InstallPhase
import local.lastbook.android.install.InstallRequest
import local.lastbook.android.install.InstallSessionState
import local.lastbook.android.ui.SetupScreen
import local.lastbook.android.ui.theme.LastbookTheme
import local.lastbook.core.LastbookCore
import local.lastbook.core.ai.LocalAiSupport
import local.lastbook.core.install.InstallJob
import org.json.JSONArray
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.io.FileOutputStream

@RunWith(AndroidJUnit4::class)
class ReviewFixesDeviceTest {

    @get:Rule
    val composeRule = createComposeRule()

    private lateinit var sandbox: File
    private lateinit var libraryPathFile: File
    private var previousLibraryPath: String? = null
    private lateinit var installJobFile: File
    private var previousInstallJob: String? = null

    @Before
    fun setUp() {
        InstallController.resetForTest()
        sandbox = File(LastbookCore.context.cacheDir, "review-fixes-test").apply {
            deleteRecursively()
            mkdirs()
        }
        libraryPathFile = File(LastbookCore.paths.settingsDir, "library-path.txt")
        previousLibraryPath = libraryPathFile.takeIf { it.isFile }?.readText()
        installJobFile = LastbookCore.paths.installJobFile
        previousInstallJob = installJobFile.takeIf { it.isFile }?.readText()
        installJobFile.delete()
    }

    @After
    fun tearDown() {
        InstallController.resetForTest()
        sandbox.deleteRecursively()
        if (previousLibraryPath != null) {
            libraryPathFile.parentFile?.mkdirs()
            libraryPathFile.writeText(previousLibraryPath!!)
        } else {
            libraryPathFile.delete()
        }
        if (previousInstallJob != null) {
            installJobFile.parentFile?.mkdirs()
            installJobFile.writeText(previousInstallJob!!)
        } else {
            installJobFile.delete()
        }
        LastbookCore.reloadLibrary()
    }

    @Test
    fun webRoutesContainEncodedTraversalAndSymlinksWhileServingLegitimateReaderAndPdf() {
        val root = File(sandbox, "LastbookData").apply { mkdirs() }
        val lib = File(root, "library-data").apply { mkdirs() }
        File(lib, "catalog.json").writeText(JSONArray().toString())
        File(lib, "pages/water").mkdirs()
        File(lib, "pages/water/boil guide.html").writeText("<html><body><h1>Boil water</h1></body></html>")
        File(lib, "documents").mkdirs()

        val validPdf = File(lib, "documents/field manual.pdf")
        writeOnePagePdf(validPdf)

        val outsideFile = File(sandbox, "outside-canary.txt").apply { writeText("secret-outside") }
        val outsidePdf = File(sandbox, "outside.pdf").also { writeOnePagePdf(it) }

        val escapeTxtLink = File(lib, "documents/escape.txt")
        val escapePdfLink = File(lib, "documents/escape.pdf")
        Os.symlink(outsideFile.absolutePath, escapeTxtLink.absolutePath)
        Os.symlink(outsidePdf.absolutePath, escapePdfLink.absolutePath)

        LastbookCore.paths.root = root
        assertTrue(LastbookCore.reloadLibrary())

        // Encoded traversal & symlink escapes must return 404 for library route.
        assertEquals(404, LastbookCore.web.handle("/documents/..%2f..%2foutside-canary.txt", emptyMap()).status)
        assertEquals(404, LastbookCore.web.handle("/documents/%2e%2e%2f%2e%2e%2foutside-canary.txt", emptyMap()).status)
        assertEquals(404, LastbookCore.web.handle("/documents/escape.txt", emptyMap()).status)
        assertEquals(404, LastbookCore.web.handle("/catalog.json", emptyMap()).status)

        // Encoded traversal, unencoded traversal, absolute path, and symlink escape must return 404 for /api/pdfpage.
        assertEquals(404, LastbookCore.web.handle("/api/pdfpage", mapOf("path" to "documents/..%2f..%2foutside.pdf", "n" to "1")).status)
        assertEquals(404, LastbookCore.web.handle("/api/pdfpage", mapOf("path" to "../../outside.pdf", "n" to "1")).status)
        assertEquals(404, LastbookCore.web.handle("/api/pdfpage", mapOf("path" to outsidePdf.absolutePath, "n" to "1")).status)
        assertEquals(404, LastbookCore.web.handle("/api/pdfpage", mapOf("path" to "documents/escape.pdf", "n" to "1")).status)
        assertEquals(404, LastbookCore.web.handle("/api/pdfpage", mapOf("path" to "pages/water/boil guide.html", "n" to "1")).status)

        // Legitimate reader HTML page returns 200 with sandbox CSP.
        val htmlResp = LastbookCore.web.handle("/pages/water/boil%20guide.html", emptyMap())
        assertEquals(200, htmlResp.status)
        assertTrue(String(htmlResp.bytes).contains("Boil water"))
        assertNotNull(htmlResp.headers["Content-Security-Policy"])

        // Legitimate PDF viewer page returns 200 and links to /api/pdfpage with %20 encoding.
        val pdfViewerResp = LastbookCore.web.handle("/documents/field%20manual.pdf", emptyMap())
        assertEquals(200, pdfViewerResp.status)
        val viewerHtml = String(pdfViewerResp.bytes)
        assertTrue("Expected /api/pdfpage image tag, got: $viewerHtml", viewerHtml.contains("/api/pdfpage?path=documents%2Ffield%20manual.pdf&n=1"))

        // Legitimate /api/pdfpage request renders a real PNG.
        val pngResp = LastbookCore.web.handle("/api/pdfpage", mapOf("path" to "documents/field manual.pdf", "n" to "1"))
        assertEquals(200, pngResp.status)
        assertEquals("image/png", pngResp.mime)
        assertTrue("Rendered PNG must be non-empty", pngResp.bytes.size > 100)
        assertEquals(0x89.toByte(), pngResp.bytes[0])
        assertEquals(0x50.toByte(), pngResp.bytes[1])
        assertEquals(0x4E.toByte(), pngResp.bytes[2])
        assertEquals(0x47.toByte(), pngResp.bytes[3])
    }

    @Test
    fun deviceCpuSupportsArmv82AndCoilNetworkFetcherIsAbsent() {
        val support = LocalAiSupport.current()
        assertTrue("Expected ARMv8.2+dotprod+fp16 support on device, missing=${support.missingFeatures}", support.supported)

        try {
            Class.forName("coil3.network.okhttp.OkHttpNetworkFetcherFactory")
            fail("coil-network-okhttp should not be packaged in the app")
        } catch (_: ClassNotFoundException) {
            // Expected: image loading uses local files only.
        }
    }

    @Test
    fun interruptedCustomGgufWithoutReadableUriPromptsToReselect() {
        InstallJob.write(
            installJobFile,
            InstallJob(
                packId = "small",
                stateId = "RI",
                modelId = null,
                wantAI = true,
                targetRoot = LastbookCore.paths.defaultRoot.absolutePath,
                firstInstall = true,
                customModelUri = "content://local.lastbook.expired.provider/document/my-model.gguf",
                customModelName = "my-model.gguf",
            ),
        )
        composeRule.setContent {
            LastbookTheme {
                SetupScreen(manage = false, onDone = {})
            }
        }
        composeRule.onNodeWithText("An install was interrupted").assertIsDisplayed()
        composeRule.onNodeWithText("my-model.gguf", substring = true).assertIsDisplayed()
        composeRule.onNodeWithText("Select GGUF file…").assertIsDisplayed()
        composeRule.onNodeWithText("Resume without AI").assertIsDisplayed()
    }

    @Test
    fun interruptedCustomGgufWithReadableUriKeepsResumeInstallAvailable() {
        val gguf = File(sandbox, "local-custom.gguf").apply {
            writeBytes("GGUF\u0003\u0000\u0000\u0000".toByteArray())
        }
        InstallJob.write(
            installJobFile,
            InstallJob(
                packId = "small",
                stateId = "RI",
                modelId = null,
                wantAI = true,
                targetRoot = LastbookCore.paths.defaultRoot.absolutePath,
                firstInstall = true,
                customModelUri = Uri.fromFile(gguf).toString(),
                customModelName = gguf.name,
            ),
        )
        composeRule.setContent {
            LastbookTheme {
                SetupScreen(manage = false, onDone = {})
            }
        }
        composeRule.onNodeWithText("An install was interrupted").assertIsDisplayed()
        composeRule.onNodeWithText("Resume install").assertIsDisplayed()
    }

    @Test
    fun android15TimeoutTransitionsControllerToPausedAndShowsResumeUi() {
        val req = InstallRequest(
            packId = "small",
            stateId = "RI",
            wantAI = false,
            modelId = null,
            customUri = null,
            customName = null,
            targetRoot = LastbookCore.paths.defaultRoot,
            firstInstall = true,
        )
        val plan = LastbookCore.installer.plan("small", "RI", false, null, targetRoot = req.targetRoot)
        InstallJob.write(installJobFile, req.toJob())

        // Simulate active install state followed by Android 15 dataSync foreground-service timeout.
        InstallController.setStateForTest(
            InstallSessionState(
                phase = InstallPhase.RUNNING,
                plan = plan,
                request = req,
            ),
        )
        InstallController.markTimedOut()

        val st = InstallController.state.value
        assertEquals(InstallPhase.PAUSED, st.phase)
        assertTrue(st.timedOut)
        assertTrue(installJobFile.isFile)
        assertFalse(st.error.isNullOrBlank())

        composeRule.setContent {
            LastbookTheme {
                SetupScreen(manage = false, onDone = {})
            }
        }
        composeRule.onNodeWithText("Paused").assertIsDisplayed()
        composeRule.onNodeWithText("Android paused the background download", substring = true).assertIsDisplayed()
        composeRule.onNodeWithText("Resume").assertIsDisplayed()

        InstallController.cancel(LastbookCore.context)
        assertFalse(installJobFile.exists())
    }

    private fun writeOnePagePdf(dest: File) {
        val doc = PdfDocument()
        val pageInfo = PdfDocument.PageInfo.Builder(200, 200, 1).create()
        val page = doc.startPage(pageInfo)
        val paint = Paint().apply {
            color = Color.BLACK
            textSize = 18f
        }
        page.canvas.drawText("Lastbook test PDF", 16f, 48f, paint)
        doc.finishPage(page)
        FileOutputStream(dest).use { doc.writeTo(it) }
        doc.close()
    }
}
