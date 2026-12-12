package local.lastbook.android

import androidx.compose.ui.test.assertCountEquals
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onFirst
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import androidx.compose.ui.test.performScrollTo
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import local.lastbook.android.ui.LastbookRoot
import local.lastbook.android.ui.SetupScreen
import local.lastbook.android.ui.theme.LastbookTheme
import local.lastbook.core.LastbookCore
import local.lastbook.core.LastbookPaths
import local.lastbook.core.Library
import local.lastbook.core.install.InstallCatalog
import local.lastbook.core.install.InstallEngine
import local.lastbook.core.install.ItemState
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File
import java.io.FileOutputStream
import java.security.MessageDigest
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

@RunWith(AndroidJUnit4::class)
class StorageSwitchTest {

    @get:Rule
    val composeRule = createComposeRule()

    private lateinit var externalRoot: File
    private lateinit var internalRoot: File
    private lateinit var libraryPathFile: File
    private var previousLibraryPath: String? = null
    private lateinit var installJobFile: File
    private var previousInstallJob: String? = null

    @Before
    fun setUp() {
        externalRoot = LastbookCore.paths.defaultRoot
        internalRoot = LastbookCore.paths.internalRoot
        libraryPathFile = File(LastbookCore.paths.settingsDir, "library-path.txt")
        previousLibraryPath = libraryPathFile.takeIf { it.isFile }?.readText()
        installJobFile = LastbookCore.paths.installJobFile
        previousInstallJob = installJobFile.takeIf { it.isFile }?.readText()
        installJobFile.delete()

        externalRoot.deleteRecursively()
        internalRoot.deleteRecursively()
        LastbookCore.paths.workDir(externalRoot).deleteRecursively()
        LastbookCore.paths.workDir(internalRoot).deleteRecursively()

        seedFixtureLibrary(externalRoot, title = "External Fixture Guide", packName = "small")
        LastbookCore.paths.root = externalRoot
        assertTrue(LastbookCore.reloadLibrary())
        assertEquals(externalRoot.absolutePath, LastbookCore.library.root?.absolutePath)
    }

    @After
    fun tearDown() {
        externalRoot.deleteRecursively()
        internalRoot.deleteRecursively()
        LastbookCore.paths.workDir(externalRoot).deleteRecursively()
        LastbookCore.paths.workDir(internalRoot).deleteRecursively()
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
    fun setupPlanTracksSelectedDestinationAndCancelKeepsExternalLibrary() {
        var closed = false
        composeRule.setContent {
            LastbookTheme {
                SetupScreen(manage = true, onDone = { closed = true })
            }
        }

        // Initially targeting External app where the small pack is already installed.
        composeRule.onNodeWithText("What will be installed").performScrollTo().assertIsDisplayed()
        composeRule.onNodeWithText("Installed").performScrollTo().assertIsDisplayed()

        // Switch destination to empty Internal app storage.
        composeRule.onNodeWithText("Internal app").performScrollTo().performClick()
        composeRule.onNodeWithText(internalRoot.absolutePath).performScrollTo().assertIsDisplayed()

        // The install plan must no longer report the pack as Installed for the empty destination.
        composeRule.onNodeWithText("What will be installed").performScrollTo().assertIsDisplayed()
        composeRule.onAllNodesWithText("Installed").assertCountEquals(0)
        composeRule.onAllNodesWithText("To download:", substring = true).onFirst().performScrollTo().assertIsDisplayed()

        // Active path and open library remain on External app until an install actually activates.
        assertEquals(externalRoot.absolutePath, LastbookCore.paths.root.absolutePath)
        assertEquals(externalRoot.absolutePath, LastbookCore.library.root?.absolutePath)

        // Cancel out of Setup via Back navigation; External library stays active and readable.
        composeRule.onNodeWithContentDescription("Back").performClick()
        assertTrue(closed)
        assertTrue(LastbookCore.reloadLibrary())
        assertEquals(externalRoot.absolutePath, LastbookCore.paths.root.absolutePath)
        assertEquals(externalRoot.absolutePath, LastbookCore.library.root?.absolutePath)
    }

    @Test
    fun installEnginePlansCancelsAndActivatesIntoInternalAppStorage() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val work = LastbookCore.paths.workDir(internalRoot)
        val downloads = File(work, "downloads").apply { mkdirs() }
        val fixtureZip = File(downloads, "fixture-small.zip")
        writeFixturePackZip(fixtureZip, title = "Internal Fixture Guide", packName = "small")
        val zipSize = fixtureZip.length()
        val zipSha = sha256(fixtureZip)

        val catalogJson = JSONObject(
            mapOf(
                "version" to 1,
                "packs" to listOf(
                    mapOf(
                        "id" to "small",
                        "title" to "Small",
                        "installed_bytes" to zipSize * 2,
                        "available" to true,
                        "files" to listOf(
                            mapOf(
                                "name" to fixtureZip.name,
                                "url" to "https://downloads.lastbook.org/${fixtureZip.name}",
                                "size" to zipSize,
                                "sha256" to zipSha,
                                "kind" to "zip",
                            ),
                        ),
                    ),
                ),
            ),
        ).toString()

        val engine = InstallEngine(context, LastbookCore.paths, LastbookCore.library, InstallCatalog.parse(catalogJson))

        // Plan against External sees "small" as INSTALLED.
        val externalPlan = engine.plan("small", null, false, null, targetRoot = externalRoot)
        assertEquals(externalRoot.absolutePath, externalPlan.targetRoot?.absolutePath)
        assertEquals(ItemState.INSTALLED, externalPlan.items.first { it.key == "pack:small" }.state)

        // Plan against empty Internal sees "small" as TO_DOWNLOAD with Internal free space.
        val internalPlan = engine.plan("small", null, false, null, targetRoot = internalRoot)
        assertEquals(internalRoot.absolutePath, internalPlan.targetRoot?.absolutePath)
        assertEquals(ItemState.TO_DOWNLOAD, internalPlan.items.first { it.key == "pack:small" }.state)
        assertTrue(internalPlan.freeBytes > 0L)

        // Canceling mid-install leaves External active and Internal absent.
        var cancelled = false
        try {
            engine.run(internalPlan, onProgress = {}, isCancelled = { true })
        } catch (_: CancellationException) {
            cancelled = true
        }
        assertTrue(cancelled)
        assertFalse(Library.looksLikeLibrary(internalRoot))
        assertEquals(externalRoot.absolutePath, LastbookCore.paths.root.absolutePath)
        assertEquals(externalRoot.absolutePath, LastbookCore.library.root?.absolutePath)

        // Running the same plan to completion verifies, unpacks, and activates in Internal app storage.
        engine.run(internalPlan, onProgress = {}, isCancelled = { false })
        assertTrue(Library.looksLikeLibrary(internalRoot))
        assertEquals(internalRoot.absolutePath, LastbookCore.paths.root.absolutePath)
        assertEquals(internalRoot.absolutePath, LastbookCore.library.root?.absolutePath)

        // Fresh Library/LastbookPaths (cold reopen after force-stop) opens Internal app storage even with External still present.
        assertTrue(Library.looksLikeLibrary(externalRoot))
        val coldPaths = LastbookPaths(context)
        val coldLibrary = Library(coldPaths)
        assertTrue(coldLibrary.locate())
        assertEquals(internalRoot.absolutePath, coldPaths.root.absolutePath)
        assertEquals(internalRoot.absolutePath, coldLibrary.root?.absolutePath)
        val catalogText = File(coldLibrary.root, "library-data/catalog.json").readText()
        assertTrue(catalogText.contains("Internal Fixture Guide"))
    }

    @Test
    fun twoItemInstallLatePauseKeepsOriginalFolderAndCompletionReopensDestination() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val work = LastbookCore.paths.workDir(internalRoot)
        val downloads = File(work, "downloads").apply { mkdirs() }

        val packZip = File(downloads, "fixture-small.zip")
        writeFixturePackZip(packZip, title = "Internal Fixture Guide", packName = "small")
        val mapZip = File(downloads, "fixture-map-RI.zip")
        writeFixtureMapZip(mapZip, stateId = "RI")

        val catalogJson = JSONObject(
            mapOf(
                "version" to 1,
                "packs" to listOf(
                    mapOf(
                        "id" to "small",
                        "title" to "Small",
                        "installed_bytes" to packZip.length() * 2,
                        "available" to true,
                        "files" to listOf(
                            mapOf(
                                "name" to packZip.name,
                                "url" to "https://downloads.lastbook.org/${packZip.name}",
                                "size" to packZip.length(),
                                "sha256" to sha256(packZip),
                                "kind" to "zip",
                            ),
                        ),
                    ),
                ),
                "maps" to listOf(
                    mapOf(
                        "id" to "RI",
                        "title" to "Rhode Island",
                        "installed_bytes" to mapZip.length() * 2,
                        "available" to true,
                        "files" to listOf(
                            mapOf(
                                "name" to mapZip.name,
                                "url" to "https://downloads.lastbook.org/${mapZip.name}",
                                "size" to mapZip.length(),
                                "sha256" to sha256(mapZip),
                                "kind" to "zip",
                            ),
                        ),
                    ),
                ),
            ),
        ).toString()

        val engine = InstallEngine(context, LastbookCore.paths, LastbookCore.library, InstallCatalog.parse(catalogJson))

        // Two-item plan targeting empty Internal app storage: both pack and map are TO_DOWNLOAD.
        val initialPlan = engine.plan("small", "RI", false, null, targetRoot = internalRoot)
        assertEquals(internalRoot.absolutePath, initialPlan.targetRoot?.absolutePath)
        assertEquals(ItemState.TO_DOWNLOAD, initialPlan.items.first { it.key == "pack:small" }.state)
        assertEquals(ItemState.TO_DOWNLOAD, initialPlan.items.first { it.key == "map:RI" }.state)

        // Existing-library switch records firstInstall = false in install-job.json.
        installJobFile.parentFile?.mkdirs()
        installJobFile.writeText(
            JSONObject(
                mapOf(
                    "pack" to "small",
                    "state" to "RI",
                    "model" to "",
                    "ai" to false,
                    "target" to internalRoot.absolutePath,
                    "firstInstall" to false,
                ),
            ).toString(),
        )

        // Pause/cancel right after the pack is placed into Internal, while the RI map is still pending.
        var pauseAfterPack = false
        var paused = false
        try {
            engine.run(
                initialPlan,
                onProgress = { pr ->
                    if (pr.itemKey == "pack:small" && pr.state == ItemState.DONE) {
                        pauseAfterPack = true
                    }
                },
                isCancelled = { pauseAfterPack },
            )
        } catch (_: CancellationException) {
            paused = true
        }
        assertTrue(paused)

        // The pack has been placed in Internal, while the RI map is still pending.
        assertTrue(Library.looksLikeLibrary(internalRoot))
        assertFalse(File(internalRoot, "map-set.json").isFile)

        // Active folder must still be External, both in-process and on a fresh cold reopen, and LastbookRoot stays in MainShell.
        assertFalse(LastbookCore.paths.hasPendingFirstInstall())
        assertEquals(externalRoot.absolutePath, LastbookCore.paths.root.absolutePath)
        assertEquals(externalRoot.absolutePath, LastbookCore.library.root?.absolutePath)
        val pausedColdPaths = LastbookPaths(context)
        val pausedColdLibrary = Library(pausedColdPaths)
        assertTrue(pausedColdLibrary.locate())
        assertEquals(externalRoot.absolutePath, pausedColdPaths.root.absolutePath)
        assertEquals(externalRoot.absolutePath, pausedColdLibrary.root?.absolutePath)
        assertTrue(File(pausedColdLibrary.root, "library-data/catalog.json").readText().contains("External Fixture Guide"))

        composeRule.setContent {
            LastbookTheme {
                LastbookRoot()
            }
        }
        composeRule.onNodeWithText("Watch it done — practical how-tos first").assertIsDisplayed()
        composeRule.onAllNodesWithText("Resume install").assertCountEquals(0)

        // Re-planning against Internal skips the already-placed pack and completes the pending RI map.
        val resumePlan = engine.plan("small", "RI", false, null, targetRoot = internalRoot)
        assertEquals(ItemState.INSTALLED, resumePlan.items.first { it.key == "pack:small" }.state)
        assertEquals(ItemState.TO_DOWNLOAD, resumePlan.items.first { it.key == "map:RI" }.state)

        engine.run(resumePlan, onProgress = {}, isCancelled = { false })
        installJobFile.delete()

        // Once the full plan completes, active folder switches to Internal with both pack and RI map.
        assertEquals(internalRoot.absolutePath, LastbookCore.paths.root.absolutePath)
        assertEquals(internalRoot.absolutePath, LastbookCore.library.root?.absolutePath)
        assertEquals("RI", engine.installedMap(internalRoot))
        assertTrue(File(internalRoot, "derived/geo/RI.sqlite").isFile)

        // Cold reopen opens Internal app storage even though External app storage still exists.
        assertTrue(Library.looksLikeLibrary(externalRoot))
        val completedColdPaths = LastbookPaths(context)
        val completedColdLibrary = Library(completedColdPaths)
        assertTrue(completedColdLibrary.locate())
        assertEquals(internalRoot.absolutePath, completedColdPaths.root.absolutePath)
        assertEquals(internalRoot.absolutePath, completedColdLibrary.root?.absolutePath)
        assertEquals("RI", engine.installedMap(completedColdLibrary.root))
        assertTrue(File(completedColdLibrary.root, "library-data/catalog.json").readText().contains("Internal Fixture Guide"))
    }

    @Test
    fun legacyPendingJobWithoutFirstInstallFlagKeepsSavedActiveLibraryOpen() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext

        // Simulate a pending pre-flag storage switch (External -> Internal) where the new pack landed in Internal,
        // External is still the valid saved active folder in library-path.txt, and install-job.json omits firstInstall.
        seedFixtureLibrary(internalRoot, title = "Internal Pending Pack", packName = "small")
        installJobFile.parentFile?.mkdirs()
        installJobFile.writeText(
            JSONObject(
                mapOf(
                    "pack" to "small",
                    "state" to "RI",
                    "model" to "",
                    "ai" to false,
                    "target" to internalRoot.absolutePath,
                ),
            ).toString(),
        )

        assertFalse(JSONObject(installJobFile.readText()).has("firstInstall"))
        assertEquals(externalRoot.absolutePath, LastbookCore.paths.savedRoot?.absolutePath)
        assertFalse(LastbookCore.paths.hasPendingFirstInstall())

        composeRule.setContent {
            LastbookTheme {
                LastbookRoot()
            }
        }
        composeRule.onNodeWithText("Watch it done — practical how-tos first").assertIsDisplayed()
        composeRule.onAllNodesWithText("Resume install").assertCountEquals(0)
        assertEquals(externalRoot.absolutePath, LastbookCore.library.root?.absolutePath)

        // Reverse direction (saved active folder is Internal, legacy job omits firstInstall): still keeps Internal open.
        LastbookCore.paths.root = internalRoot
        installJobFile.writeText(
            JSONObject(
                mapOf(
                    "pack" to "small",
                    "state" to "RI",
                    "model" to "",
                    "ai" to false,
                    "target" to externalRoot.absolutePath,
                ),
            ).toString(),
        )
        val coldPaths = LastbookPaths(context)
        val coldLibrary = Library(coldPaths)
        assertFalse(coldPaths.hasPendingFirstInstall())
        assertTrue(coldLibrary.locate())
        assertEquals(internalRoot.absolutePath, coldPaths.savedRoot?.absolutePath)
        assertEquals(internalRoot.absolutePath, coldLibrary.root?.absolutePath)
    }

    @Test
    fun firstInstallInterruptedAfterPackInInternalKeepsResumeInstallReachableAndOnlyMapRemains() {
        verifyFirstInstallInterruptedAfterPack(targetRoot = internalRoot, fixtureTitle = "Internal First Install Guide")
    }

    @Test
    fun firstInstallInterruptedAfterPackInExternalKeepsResumeInstallReachableAndOnlyMapRemains() {
        verifyFirstInstallInterruptedAfterPack(targetRoot = externalRoot, fixtureTitle = "External First Install Guide")
    }

    private fun verifyFirstInstallInterruptedAfterPack(targetRoot: File, fixtureTitle: String) = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext

        // Start with both app storage locations completely empty.
        externalRoot.deleteRecursively()
        internalRoot.deleteRecursively()
        libraryPathFile.delete()
        installJobFile.delete()
        assertFalse(LastbookCore.reloadLibrary())

        val work = LastbookCore.paths.workDir(targetRoot)
        val downloads = File(work, "downloads").apply { mkdirs() }
        val packZip = File(downloads, "fixture-small.zip")
        writeFixturePackZip(packZip, title = fixtureTitle, packName = "small")
        val mapZip = File(downloads, "fixture-map-RI.zip")
        writeFixtureMapZip(mapZip, stateId = "RI")

        val catalogJson = JSONObject(
            mapOf(
                "version" to 1,
                "packs" to listOf(
                    mapOf(
                        "id" to "small",
                        "title" to "Small",
                        "installed_bytes" to packZip.length() * 2,
                        "available" to true,
                        "files" to listOf(
                            mapOf(
                                "name" to packZip.name,
                                "url" to "https://downloads.lastbook.org/${packZip.name}",
                                "size" to packZip.length(),
                                "sha256" to sha256(packZip),
                                "kind" to "zip",
                            ),
                        ),
                    ),
                ),
                "maps" to listOf(
                    mapOf(
                        "id" to "RI",
                        "title" to "Rhode Island",
                        "installed_bytes" to mapZip.length() * 2,
                        "available" to true,
                        "files" to listOf(
                            mapOf(
                                "name" to mapZip.name,
                                "url" to "https://downloads.lastbook.org/${mapZip.name}",
                                "size" to mapZip.length(),
                                "sha256" to sha256(mapZip),
                                "kind" to "zip",
                            ),
                        ),
                    ),
                ),
            ),
        ).toString()

        val engine = InstallEngine(context, LastbookCore.paths, LastbookCore.library, InstallCatalog.parse(catalogJson))
        val initialPlan = engine.plan("small", "RI", false, null, targetRoot = targetRoot)
        assertEquals(listOf("pack:small", "map:RI"), initialPlan.toDo.map { it.key })

        // Save pending first-install job just as SetupScreen.startInstall() does.
        installJobFile.parentFile?.mkdirs()
        installJobFile.writeText(
            JSONObject(
                mapOf(
                    "pack" to "small",
                    "state" to "RI",
                    "model" to "",
                    "ai" to false,
                    "target" to targetRoot.absolutePath,
                    "firstInstall" to true,
                ),
            ).toString(),
        )

        // Pause right after the pack lands in targetRoot, before the RI map is unpacked.
        var pauseAfterPack = false
        var paused = false
        try {
            engine.run(
                initialPlan,
                onProgress = { pr ->
                    if (pr.itemKey == "pack:small" && pr.state == ItemState.DONE) {
                        pauseAfterPack = true
                    }
                },
                isCancelled = { pauseAfterPack },
            )
        } catch (_: CancellationException) {
            paused = true
        }
        assertTrue(paused)
        assertTrue(Library.looksLikeLibrary(targetRoot))
        assertFalse(File(targetRoot, "map-set.json").isFile)
        assertTrue(LastbookCore.paths.hasPendingFirstInstall())

        // Cold reopen finds the landed pack by catalog.json, yet LastbookRoot must stay in Setup with Resume install reachable.
        composeRule.setContent {
            LastbookTheme {
                LastbookRoot()
            }
        }
        composeRule.onNodeWithText("An install was interrupted").assertIsDisplayed()
        composeRule.onNodeWithText("Resume install").assertIsDisplayed()

        // Resuming from the saved job plans against targetRoot and confirms ONLY the pending RI map remains.
        val job = JSONObject(installJobFile.readText())
        val resumedTarget = File(job.getString("target"))
        assertEquals(targetRoot.absolutePath, resumedTarget.absolutePath)
        val resumePlan = engine.plan(
            job.getString("pack"),
            job.getString("state"),
            job.getBoolean("ai"),
            job.optString("model").takeIf { it.isNotEmpty() },
            targetRoot = resumedTarget,
        )
        assertEquals(ItemState.INSTALLED, resumePlan.items.first { it.key == "pack:small" }.state)
        assertEquals(listOf("map:RI"), resumePlan.toDo.map { it.key })

        // Completing the resumed plan installs RI map, commits targetRoot, and clears the pending job.
        engine.run(resumePlan, onProgress = {}, isCancelled = { false })
        installJobFile.delete()
        assertFalse(LastbookCore.paths.hasPendingFirstInstall())

        val coldPaths = LastbookPaths(context)
        val coldLibrary = Library(coldPaths)
        assertTrue(coldLibrary.locate())
        assertEquals(targetRoot.absolutePath, coldPaths.root.absolutePath)
        assertEquals(targetRoot.absolutePath, coldLibrary.root?.absolutePath)
        assertEquals("RI", engine.installedMap(coldLibrary.root))
        assertTrue(File(coldLibrary.root, "library-data/catalog.json").readText().contains(fixtureTitle))
    }

    private fun seedFixtureLibrary(root: File, title: String, packName: String) {
        File(root, "library-data/pages").mkdirs()
        File(root, "pack.json").writeText(JSONObject(mapOf("name" to packName, "size" to packName, "map" to "base")).toString())
        File(root, "library-data/pages/guide.html").writeText("<html><body><h1>$title</h1></body></html>")
        val rec = JSONObject(
            mapOf(
                "id" to "doc-1",
                "title" to title,
                "kind" to "html",
                "publisher" to "Fixture",
                "path" to "pages/guide.html",
            ),
        )
        File(root, "library-data/catalog.json").writeText(JSONArray().put(rec).toString())
    }

    private fun writeFixturePackZip(zipFile: File, title: String, packName: String) {
        val packJson = JSONObject(mapOf("name" to packName, "size" to packName, "map" to "base")).toString()
        val html = "<html><body><h1>$title</h1><p>Stored in internal app storage.</p></body></html>"
        val catalog = JSONArray().put(
            JSONObject(
                mapOf(
                    "id" to "doc-internal-1",
                    "title" to title,
                    "kind" to "html",
                    "publisher" to "Internal Fixture",
                    "path" to "pages/internal-guide.html",
                ),
            ),
        ).toString()
        ZipOutputStream(FileOutputStream(zipFile)).use { zos ->
            fun add(name: String, content: String) {
                zos.putNextEntry(ZipEntry(name))
                zos.write(content.toByteArray(Charsets.UTF_8))
                zos.closeEntry()
            }
            add("LastbookData/pack.json", packJson)
            add("LastbookData/library-data/catalog.json", catalog)
            add("LastbookData/library-data/pages/internal-guide.html", html)
        }
    }

    private fun writeFixtureMapZip(zipFile: File, stateId: String) {
        val mapSet = JSONObject(
            mapOf(
                "name" to stateId,
                "files" to mapOf("derived/geo/$stateId.sqlite" to "fixture"),
            ),
        ).toString()
        ZipOutputStream(FileOutputStream(zipFile)).use { zos ->
            fun add(name: String, content: ByteArray) {
                zos.putNextEntry(ZipEntry(name))
                zos.write(content)
                zos.closeEntry()
            }
            add("LastbookData/map-set.json", mapSet.toByteArray(Charsets.UTF_8))
            add("LastbookData/derived/geo/$stateId.sqlite", "SQLite fixture".toByteArray(Charsets.UTF_8))
        }
    }

    private fun sha256(file: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        file.inputStream().use { input ->
            val buf = ByteArray(8192)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}
