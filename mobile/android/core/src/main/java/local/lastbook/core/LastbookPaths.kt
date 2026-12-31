package local.lastbook.core

import android.content.Context
import org.json.JSONObject
import java.io.File

/**
 * Where the library, downloads and settings live. The two app storage locations are app-specific external storage
 * (default) and internal app storage; neither requires storage permissions and both keep atomic renames on one volume.
 * The chosen path is remembered in library-path.txt inside the app's internal settings directory.
 */
class LastbookPaths(private val context: Context) {
    val settingsDir: File = File(context.filesDir, "settings").apply { mkdirs() }
    private val settingsFile = File(settingsDir, "library-path.txt")

    val defaultRoot: File
        get() = File(context.getExternalFilesDir(null) ?: context.filesDir, "LastbookData")

    val internalRoot: File
        get() = File(context.filesDir, "LastbookData")

    val savedRoot: File?
        get() = settingsFile.takeIf { it.isFile }?.readText()?.trim()?.takeIf { it.isNotEmpty() }?.let(::File)

    var root: File
        get() = savedRoot ?: defaultRoot
        set(value) {
            settingsFile.parentFile?.mkdirs()
            settingsFile.writeText(value.absolutePath)
        }

    /** Work in progress, beside the target folder, as the desktop uses LastbookData.setup. */
    fun workDir(root: File = this.root): File = File(root.parentFile ?: context.filesDir, "${root.name}.setup")

    val libraryDir: File get() = File(root, "library-data")
    val modelsDir: File get() = File(root, "models")
    val geoDir: File get() = File(root, "derived/geo")
    val addressesDir: File get() = File(geoDir, "addresses")
    val installCatalogFile: File get() = File(settingsDir, "install-catalog.json")
    val installJobFile: File get() = File(settingsDir, "install-job.json")

    fun hasPendingFirstInstall(): Boolean {
        val f = installJobFile
        if (!f.isFile) return false
        return runCatching {
            val job = JSONObject(f.readText())
            if (job.has("firstInstall")) {
                job.optBoolean("firstInstall", false)
            } else {
                val active = savedRoot
                active == null || !Library.looksLikeLibrary(active)
            }
        }.getOrDefault(false)
    }
}
