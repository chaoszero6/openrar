package io.github.chaoszero6.openrar.core

import java.io.File

object Paths {
    private val BAD_CHARS = Regex("[\\\\:*?\"<>|\\u0000-\\u001f]")

    /** Normalise an archive member name: '/' separators, no leading '/', no '.' segments. */
    fun normalize(name: String): String =
        name.replace('\\', '/').split('/').filter { it.isNotEmpty() && it != "." }.joinToString("/")

    /**
     * Safe relative path for extraction: refuses '..' and absolute paths (zip-slip) and replaces characters
     * that SD cards (FAT/exFAT) reject. Returns null for entries that would escape the destination.
     */
    fun safeRelative(name: String): String? {
        val parts = normalize(name).split('/').filter { it.isNotEmpty() }
        if (parts.isEmpty() || parts.any { it == ".." }) return null
        return parts.joinToString("/") { p -> p.replace(BAD_CHARS, "_").trimEnd(' ', '.').ifEmpty { "_" } }
    }

    /** "dir/photo.jpg", 2 -> "dir/photo (2).jpg" */
    fun numbered(path: String, i: Int): String {
        val name = path.substringAfterLast('/')
        val dot = name.lastIndexOf('.')
        val ext = if (dot > 0) name.substring(dot) else ""
        return path.removeSuffix(ext) + " ($i)" + ext
    }

    fun uniqueFile(f: File): File {
        if (!f.exists()) return f
        var i = 1
        while (true) {
            val c = File(f.parentFile, numbered(f.name, i))
            if (!c.exists()) return c
            i++
        }
    }

    /** Suggested name (without extension) for an archive of `sources`; never the name of one of them. */
    fun suggestArchiveName(sources: List<File>, destDir: File, folderName: String?): String {
        val one = sources.singleOrNull()
        val base = when {
            one == null -> folderName ?: "archive"
            one.isDirectory -> one.name
            else -> stripArchiveExtension(one.name).ifEmpty { one.name }
        }
        var name = base
        var i = 1
        while (sources.any { it.absoluteFile == File(destDir, "$name.zip").absoluteFile }) name = "$base (${i++})"
        return name
    }

    /** "photos.tar.gz" -> "photos", "a.7z.001" -> "a", "b.part1.rar" -> "b" */
    fun stripArchiveExtension(name: String): String {
        var n = name.replace(Regex("\\.\\d{3}$"), "").replace(Regex("(?i)\\.part\\d+\\.rar$"), "")
        for (ext in listOf(".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tgz", ".tbz2", ".txz")) {
            if (n.lowercase().endsWith(ext)) return n.dropLast(ext.length)
        }
        if (n.contains('.')) n = n.substringBeforeLast('.')
        return n
    }

    fun humanSize(n: Long): String {
        if (n < 1024) return "$n B"
        val units = listOf("KB", "MB", "GB", "TB")
        var v = n / 1024.0
        var i = 0
        while (v >= 1024 && i < units.size - 1) {
            v /= 1024
            i++
        }
        return if (v >= 100) "%.0f %s".format(v, units[i]) else "%.1f %s".format(v, units[i])
    }
}
