package io.github.chaoszero6.openrar.core

import org.junit.jupiter.api.assertThrows
import org.junit.jupiter.api.io.TempDir
import org.junit.jupiter.params.ParameterizedTest
import org.junit.jupiter.params.provider.CsvSource
import java.io.File
import kotlin.random.Random
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Several selected files, "test afterwards" and "delete the files": nothing may disappear that is not in the archive. */
class ArchivingOptionsTest {
    @TempDir
    lateinit var tmp: File
    private lateinit var src: File

    @BeforeTest
    fun files() {
        src = File(tmp, "src").apply { mkdirs() }
        File(src, "one.txt").writeText("one ".repeat(5000))
        File(src, "two ü.bin").writeBytes(Random(1).nextBytes(60_000))
        File(src, "three.txt").writeText("")
        File(src, "folder/deep").mkdirs()
        File(src, "folder/deep/four.txt").writeText("four")
    }

    private fun content(dir: File) = dir.walk().filter { it.isFile }.associate { it.relativeTo(dir).path to it.readBytes().toList() }

    private fun selection() = src.listFiles()!!.toList()

    private fun unpack(archive: File, password: CharArray? = null): Map<String, List<Byte>> {
        val out = File(tmp, "x" + System.nanoTime())
        Archives.open(archive, password).use { assertEquals(emptyList<String>(), it.extract(null, ExtractOptions(out)).errors) }
        return content(out)
    }

    @ParameterizedTest
    @CsvSource("ZIP,0,,0", "ZIP,1,,0", "ZIP,2,,0", "ZIP,3,,0", "ZIP,4,,0", "ZIP,5,,0", "ZIP,3,pw,0", "ZIP,3,,20000",
        "ZIP,3,pw,20000", "SEVEN_ZIP,0,,0", "SEVEN_ZIP,1,,0", "SEVEN_ZIP,3,,0", "SEVEN_ZIP,5,,0", "SEVEN_ZIP,3,,20000",
        "TAR,3,,0", "TAR_GZ,1,,0", "TAR_GZ,5,,20000", "TAR_BZ2,3,,0", "TAR_XZ,3,,0")
    fun `every selected file is archived, tested and deleted`(format: Format, level: Int, password: String?, volume: Long) {
        val before = content(src)
        val pw = password?.toCharArray()
        val out = ArchiveWriter.create(File(tmp, "a.${format.extension}"), selection(),
            CreateOptions(format, level, pw, volume, deleteSources = true, testAfter = true))
        assertEquals(0, src.list()!!.size)
        assertEquals(before, unpack(out.first(), pw))
    }

    @Test
    fun `encrypted volumes ask for the password`() {
        val out = ArchiveWriter.create(File(tmp, "a.zip"), selection(), CreateOptions(password = "pw".toCharArray(), volumeSize = 20_000))
        assertTrue(out.size > 2)
        Archives.open(out.first()).use { r -> assertThrows<PasswordRequiredException> { r.test() } }
        Archives.open(out.last(), "no".toCharArray()).use { r -> assertThrows<WrongPasswordException> { r.test() } }
        Archives.open(out.last(), "pw".toCharArray()).use { r -> assertEquals(emptyList<String>(), r.test()) }
        assertEquals(emptyList<File>(), File(System.getProperty("java.io.tmpdir")).listFiles { f -> f.name.startsWith("openrar-join") }!!.toList())
    }

    @Test
    fun `adding to an existing archive tests and deletes too`() {
        val z = File(tmp, "a.zip")
        val before = content(src)
        ArchiveWriter.create(z, listOf(File(src, "one.txt")), CreateOptions())
        ZipEditor.add(z, selection(), deleteSources = true, testAfter = true)
        assertEquals(0, src.list()!!.size)
        assertEquals(before, unpack(z))
    }

    @Test
    fun `a file that changes while archiving is kept`() {
        val notes = mutableListOf<String>()
        val p = object : Progress {
            override fun file(name: String) {
                if (name == "Testing archive") File(src, "one.txt").writeText("edited")
            }
            override fun message(text: String) { notes.add(text) }
        }
        ArchiveWriter.create(File(tmp, "a.zip"), selection(), CreateOptions(deleteSources = true, testAfter = true), p)
        assertEquals(setOf("one.txt"), content(src).keys)
        assertTrue("one.txt" in notes.single())
    }

    @Test
    fun `a failed archive deletes nothing`() {
        val before = content(src)
        assertThrows<ArchiveException> {
            ArchiveWriter.create(File(tmp, "a.7z"), selection(),
                CreateOptions(Format.SEVEN_ZIP, password = "x".toCharArray(), deleteSources = true))
        }
        assertEquals(before, content(src))
    }

    @Test
    fun `files with the same name from different folders are all kept`() {
        val a = File(tmp, "a/photo.jpg").apply { parentFile.mkdirs(); writeText("a") }
        val b = File(tmp, "b/photo.jpg").apply { parentFile.mkdirs(); writeText("b") }
        val z = File(tmp, "p.zip")
        ArchiveWriter.create(z, listOf(a, b, a), CreateOptions())
        assertEquals(setOf("photo.jpg", "photo (1).jpg"), unpack(z).keys)
    }

    @Test
    fun `an archive is never added to itself`() {
        val z = File(src, "one.zip")
        ArchiveWriter.create(z, listOf(File(src, "one.txt")), CreateOptions())
        ZipEditor.add(z, listOf(z, File(src, "three.txt")), deleteSources = true)
        assertTrue(z.exists())
        assertFalse(File(src, "three.txt").exists())
        assertEquals(setOf("one.txt", "three.txt"), unpack(z).keys)
        assertThrows<ArchiveException> { ZipEditor.add(z, listOf(z)) }
    }

    @Test
    fun `suggested names`() {
        val dotted = File(src, "photos.2026").apply { mkdirs() }
        val zip = File(src, "a.zip").apply { writeText("") }
        assertEquals("photos.2026", Paths.suggestArchiveName(listOf(dotted), src, "src"))
        assertEquals("a (1)", Paths.suggestArchiveName(listOf(zip), src, "src"))
        assertEquals("one", Paths.suggestArchiveName(listOf(File(src, "one.txt")), src, "src"))
        assertEquals("src", Paths.suggestArchiveName(selection(), src, "src"))
        assertEquals("archive", Paths.suggestArchiveName(selection(), src, null))
        assertEquals("d/.nomedia (1)", Paths.numbered("d/.nomedia", 1))
    }

    @Test
    fun `rename in archive never replaces another entry`() {
        val zip = File(tmp, "rename.zip")
        java.util.zip.ZipOutputStream(zip.outputStream()).use { z ->
            for (n in listOf("a.txt", "b.txt", "sub/c.txt")) { z.putNextEntry(java.util.zip.ZipEntry(n)); z.write(n.toByteArray()) }
        }
        fun content() = java.util.zip.ZipFile(zip).use { z ->
            z.entries().toList().associate { it.name to z.getInputStream(it).readBytes().decodeToString() }
        }
        val before = content()
        for (taken in listOf("b.txt", "sub")) {
            assertThrows<ArchiveException> { ZipEditor.rename(zip, "a.txt", taken) }
            assertEquals(before, content())
        }
        ZipEditor.rename(zip, "a.txt", "A.txt")
        ZipEditor.rename(zip, "sub", "sub2")
        assertEquals(mapOf("A.txt" to "a.txt", "b.txt" to "b.txt", "sub2/c.txt" to "sub/c.txt"), content())
    }
}
