package local.lastbook.core

import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Before
import org.junit.Test
import java.io.File
import java.nio.file.Files

class WebRoutesTest {

    private lateinit var sandbox: File
    private lateinit var libRoot: File
    private lateinit var siblingDir: File
    private lateinit var outsideFile: File
    private lateinit var outsidePdf: File
    private lateinit var siblingPrefixFile: File

    @Before
    fun setUp() {
        sandbox = Files.createTempDirectory("lastbook-webroutes-test").toFile()
        libRoot = File(sandbox, "library-data").apply { mkdirs() }
        siblingDir = File(sandbox, "library-data-secret").apply { mkdirs() }

        outsideFile = File(sandbox, "outside-canary.txt").apply { writeText("outside secret") }
        outsidePdf = File(sandbox, "outside.pdf").apply { writeBytes("%PDF-1.4\n".toByteArray()) }
        siblingPrefixFile = File(siblingDir, "sibling.html").apply { writeText("<h1>sibling</h1>") }

        File(libRoot, "catalog.json").writeText("[]")
        File(libRoot, "reader.css").writeText("body { color: #111; }")
        File(libRoot, "pages/water").mkdirs()
        File(libRoot, "pages/water/boil guide.html").writeText("<h1>Boil water</h1>")
        File(libRoot, "documents").mkdirs()
        File(libRoot, "documents/field manual.pdf").writeBytes("%PDF-1.4\n".toByteArray())
        File(libRoot, "documents/c++_guide.pdf").writeBytes("%PDF-1.4\n".toByteArray())
        File(libRoot, "collections").mkdirs()
        File(libRoot, "collections/wiki.zim").writeBytes("ZIM".toByteArray())
        File(libRoot, "metadata/videos").mkdirs()
        File(libRoot, "metadata/videos/demo.info.json").writeText("{}")
    }

    @After
    fun tearDown() {
        sandbox.deleteRecursively()
    }

    @Test
    fun `legitimate reader and PDF paths resolve inside canonical library root`() {
        val html = WebRoutes.resolveLibraryFile(libRoot, "pages/water/boil%20guide.html")
        assertNotNull(html)
        assertEquals("pages/water/boil guide.html", html!!.first)
        assertEquals(File(libRoot, "pages/water/boil guide.html").canonicalFile, html.second)

        val css = WebRoutes.resolveLibraryFile(libRoot, "reader.css")
        assertNotNull(css)
        assertEquals("reader.css", css!!.first)

        val pdf = WebRoutes.resolveLibraryFile(libRoot, "documents/field%20manual.pdf", requirePdf = true)
        assertNotNull(pdf)
        assertEquals("documents/field manual.pdf", pdf!!.first)
        assertEquals(File(libRoot, "documents/field manual.pdf").canonicalFile, pdf.second)

        val plusPdf = WebRoutes.resolveLibraryFile(libRoot, "documents/c++_guide.pdf", requirePdf = true)
        assertNotNull(plusPdf)
        assertEquals("documents/c++_guide.pdf", plusPdf!!.first)
    }

    @Test
    fun `encoded separator and parent traversal are blocked for both library and PDF routes`() {
        val attacks = listOf(
            "documents/..%2f..%2foutside-canary.txt",
            "documents/%2e%2e%2f%2e%2e%2foutside-canary.txt",
            "documents/..%2F..%2Flibrary-data-secret%2Fsibling.html",
            "pages/..%5c..%5coutside-canary.txt",
            "pages/../../outside-canary.txt",
            "../outside-canary.txt",
            "%2e%2e/outside-canary.txt",
            outsideFile.absolutePath,
            outsideFile.absolutePath.replace("/", "%2f"),
            "documents/..%2fcatalog.json",
            "documents/field%20manual.pdf%00.txt",
        )
        for (attack in attacks) {
            assertNull("Library route must reject: $attack", WebRoutes.resolveLibraryFile(libRoot, attack))
        }

        val pdfAttacks = listOf(
            "documents/..%2f..%2foutside.pdf",
            "documents%2F..%2F..%2Foutside.pdf",
            "%2e%2e%2foutside.pdf",
            "../outside.pdf",
            outsidePdf.absolutePath,
            outsidePdf.absolutePath.replace("/", "%2f"),
            "pages/water/boil%20guide.html", // valid library file, but not a PDF
            "catalog.json",
        )
        for (attack in pdfAttacks) {
            assertNull("PDF route must reject: $attack", WebRoutes.resolveLibraryFile(libRoot, attack, requirePdf = true))
        }
    }

    @Test
    fun `symlink escapes outside library or to disallowed library files are blocked`() {
        val escapeLink = File(libRoot, "documents/escape.txt")
        Files.createSymbolicLink(escapeLink.toPath(), outsideFile.toPath())
        assertNull(WebRoutes.resolveLibraryFile(libRoot, "documents/escape.txt"))

        val escapePdfLink = File(libRoot, "documents/escape.pdf")
        Files.createSymbolicLink(escapePdfLink.toPath(), outsidePdf.toPath())
        assertNull(WebRoutes.resolveLibraryFile(libRoot, "documents/escape.pdf", requirePdf = true))

        val siblingPrefixLink = File(libRoot, "pages/sibling.html")
        Files.createSymbolicLink(siblingPrefixLink.toPath(), siblingPrefixFile.toPath())
        assertNull(WebRoutes.resolveLibraryFile(libRoot, "pages/sibling.html"))

        val catalogLink = File(libRoot, "documents/cat.html")
        Files.createSymbolicLink(catalogLink.toPath(), File(libRoot, "catalog.json").toPath())
        assertNull(WebRoutes.resolveLibraryFile(libRoot, "documents/cat.html"))

        val zimLink = File(libRoot, "documents/wiki.html")
        Files.createSymbolicLink(zimLink.toPath(), File(libRoot, "collections/wiki.zim").toPath())
        assertNull(WebRoutes.resolveLibraryFile(libRoot, "documents/wiki.html"))

        assertNull(WebRoutes.resolveLibraryFile(libRoot, "collections/wiki.zim"))
        assertNull(WebRoutes.resolveLibraryFile(libRoot, "metadata/videos/demo.info.json"))
    }
}
