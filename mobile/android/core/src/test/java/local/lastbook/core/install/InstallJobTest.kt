package local.lastbook.core.install

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

class InstallJobTest {

    @Test
    fun `custom GGUF job persists and reloads uri and name`() {
        val dir = Files.createTempDirectory("lastbook-job-test").toFile()
        try {
            val file = File(dir, "install-job.json")
            val job = InstallJob(
                packId = "small",
                stateId = "RI",
                modelId = null,
                wantAI = true,
                targetRoot = "/storage/LastbookData",
                firstInstall = true,
                customModelUri = "content://com.android.externalstorage.documents/document/primary%3Amodel.gguf",
                customModelName = "model.gguf",
            )
            InstallJob.write(file, job)

            val loaded = InstallJob.read(file)
            assertNotNull(loaded)
            assertEquals(job, loaded)
            assertTrue(loaded!!.isCustomModel)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `legacy job without firstInstall or custom fields loads cleanly`() {
        val dir = Files.createTempDirectory("lastbook-job-legacy").toFile()
        try {
            val file = File(dir, "install-job.json")
            file.writeText("""{"pack":"small","state":"RI","model":"gemma-4-e2b","ai":true}""")
            val loaded = InstallJob.read(file)
            assertNotNull(loaded)
            assertEquals("small", loaded!!.packId)
            assertEquals("RI", loaded.stateId)
            assertEquals("gemma-4-e2b", loaded.modelId)
            assertTrue(loaded.wantAI)
            assertNull(loaded.firstInstall)
            assertNull(loaded.customModelUri)
            assertNull(loaded.customModelName)
            assertFalse(loaded.isCustomModel)
        } finally {
            dir.deleteRecursively()
        }
    }

    @Test
    fun `safeCustomModelName sanitizes traversal and ensures gguf suffix`() {
        assertEquals("my-model.gguf", InstallJob.safeCustomModelName("my-model"))
        assertEquals("my-model.gguf", InstallJob.safeCustomModelName("my-model.gguf"))
        assertEquals("evil.gguf", InstallJob.safeCustomModelName("../../evil.gguf"))
        assertEquals("custom-model.gguf", InstallJob.safeCustomModelName(".."))
        assertEquals("custom-model.gguf", InstallJob.safeCustomModelName(".hidden"))
        assertEquals("custom-model.gguf", InstallJob.safeCustomModelName(null))
    }

    @Test
    fun `isCustomModelInstalled checks GGUF header inside target models folder`() {
        val dir = Files.createTempDirectory("lastbook-custom-gguf").toFile()
        try {
            assertFalse(InstallJob.isCustomModelInstalled(dir, "demo.gguf"))
            val models = File(dir, "models").apply { mkdirs() }
            File(models, "bad.gguf").writeBytes("NOTG1234".toByteArray())
            assertFalse(InstallJob.isCustomModelInstalled(dir, "bad.gguf"))

            File(models, "demo.gguf").writeBytes("GGUF\u0003\u0000\u0000\u0000".toByteArray())
            assertTrue(InstallJob.isCustomModelInstalled(dir, "demo.gguf"))
            assertTrue(InstallJob.isCustomModelInstalled(dir, "demo"))
        } finally {
            dir.deleteRecursively()
        }
    }
}
