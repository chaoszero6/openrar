package io.github.chaoszero6.openrar

import android.app.Application
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import io.github.chaoszero6.openrar.core.ArchiveEntry
import io.github.chaoszero6.openrar.core.ArchiveException
import io.github.chaoszero6.openrar.core.ArchiveInfo
import io.github.chaoszero6.openrar.core.ArchiveReader
import io.github.chaoszero6.openrar.core.ArchiveTree
import io.github.chaoszero6.openrar.core.ArchiveWriter
import io.github.chaoszero6.openrar.core.Archives
import io.github.chaoszero6.openrar.core.CancelledException
import io.github.chaoszero6.openrar.core.CreateOptions
import io.github.chaoszero6.openrar.core.ExtractOptions
import io.github.chaoszero6.openrar.core.OverwriteAnswer
import io.github.chaoszero6.openrar.core.OverwriteMode
import io.github.chaoszero6.openrar.core.PasswordRequiredException
import io.github.chaoszero6.openrar.core.Paths
import io.github.chaoszero6.openrar.core.Progress
import io.github.chaoszero6.openrar.core.WrongPasswordException
import io.github.chaoszero6.openrar.core.ZipEditor
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import java.io.File
import java.util.concurrent.Executors

class OpenArchive(
    val file: File,
    val displayName: String,
    val reader: ArchiveReader,
    val password: CharArray?,
    /** Where "Extract" goes by default (next to the archive, or Downloads for archives opened from other apps). */
    val extractBase: File,
) {
    val tree = ArchiveTree(reader.entries)
    val info: ArchiveInfo = reader.info()
}

class TaskState(val title: String, val determinate: Boolean = true) {
    var file by mutableStateOf("")
    var done by mutableLongStateOf(0L)
    var total by mutableLongStateOf(0L)
    @Volatile var cancelled = false
}

data class UiMessage(val text: String, val actionLabel: String? = null, val action: (() -> Unit)? = null)

sealed interface Dialog {
    data class Password(val name: String, val wrong: Boolean, val onResult: (CharArray?) -> Unit) : Dialog
    data class Overwrite(val target: File, val entry: ArchiveEntry, val answer: CompletableDeferred<OverwriteAnswer>) : Dialog
    data class Extract(val selection: List<String>?, val here: File, val subfolder: File, val useSubfolder: Boolean,
                       val stripPrefix: String) : Dialog
    /** `received`: copies of files shared by another app, so there are no originals to delete. */
    data class Create(val sources: List<File>, val destDir: File, val defaultName: String, val received: Boolean) : Dialog
    data class Info(val name: String, val info: ArchiveInfo) : Dialog
    data class Message(val title: String, val text: String) : Dialog
    data class Confirm(val title: String, val text: String, val confirm: String, val onConfirm: () -> Unit) : Dialog
    data class Rename(val title: String, val current: String, val onRename: (String) -> Unit) : Dialog
}

/** The passwords tried on one archive during one operation. */
private class PasswordTries {
    val tried = mutableSetOf<String>()
    var entered: String? = null
}

class MainViewModel(app: Application) : AndroidViewModel(app) {
    private val ctx get() = getApplication<Application>()
    private val worker = Executors.newSingleThreadExecutor().asCoroutineDispatcher()

    // ---------------------------------------------------------------- state
    var hasAccess by mutableStateOf(Storage.hasAccess(app))
    var dir by mutableStateOf(Storage.roots(app).first().dir)
    var files by mutableStateOf<List<File>>(emptyList())
    var showHidden by mutableStateOf(false)
    val selectedFiles = mutableStateListOf<File>()

    var archive by mutableStateOf<OpenArchive?>(null)
    var folder by mutableStateOf("")
    val selectedEntries = mutableStateListOf<String>()

    var task by mutableStateOf<TaskState?>(null)
    var dialog by mutableStateOf<Dialog?>(null)
    val messages = MutableSharedFlow<UiMessage>(extraBufferCapacity = 8)

    /** Passwords the user ticked "remember" for: in memory only, until the app is closed. Newest first. */
    private val remembered = java.util.concurrent.CopyOnWriteArrayList<String>()
    /** The "remember" box stays as it was used last. */
    var keepPasswords by mutableStateOf(false)
    val hasRemembered get() = remembered.isNotEmpty()

    init {
        NativeRarReader.install()          // RAR5 / encrypted headers / volumes; junrar (RAR 4.x) otherwise
        refresh()
    }

    // ---------------------------------------------------------------- file browser
    fun onResume() {
        hasAccess = Storage.hasAccess(ctx)
        refresh()
    }

    fun refresh() {
        val list = dir.listFiles()?.toList().orEmpty()
            .filter { showHidden || !it.name.startsWith(".") }
            .sortedWith(compareBy<File>({ !it.isDirectory }, { it.name.lowercase() }))
        files = list
        selectedFiles.retainAll(list.toSet())
    }

    fun navigate(to: File) {
        dir = to
        selectedFiles.clear()
        refresh()
    }

    fun canGoUp(): Boolean {
        val roots = Storage.roots(ctx).map { it.dir.absolutePath }
        return dir.absolutePath !in roots && dir.parentFile != null
    }

    fun toggle(f: File) {
        if (f in selectedFiles) selectedFiles.remove(f) else selectedFiles.add(f)
    }

    fun openFile(f: File) {
        when {
            f.isDirectory -> navigate(f)
            Archives.looksLikeArchive(f.name) || isSfx(f) -> openArchive(f)
            else -> Storage.openExternally(ctx, f)
        }
    }

    private fun isSfx(f: File): Boolean = f.name.lowercase().let { it.endsWith(".run") || it.endsWith(".exe") } &&
        runCatching { Archives.sniff(f.inputStream().use { inp -> ByteArray(512).let { b -> b.copyOf(maxOf(0, inp.read(b))) } }) }.getOrNull() in
        setOf(Archives.Kind.LINUX_SFX, Archives.Kind.EXE)

    fun newFolder() {
        dialog = Dialog.Rename("New folder", "") { name ->
            val f = File(dir, name.trim())
            if (name.isBlank() || name.contains('/') || !f.mkdir()) toast("Cannot create folder \"$name\"") else refresh()
        }
    }

    fun deleteSelectedFiles() {
        val items = selectedFiles.toList()
        if (items.isEmpty()) return
        dialog = Dialog.Confirm("Delete ${items.size} item(s)?", items.joinToString("\n") { it.name }.take(600), "Delete") {
            runTask("Deleting") {
                val failed = items.filter { !it.deleteRecursively() }
                withContext(Dispatchers.Main) {
                    selectedFiles.clear()
                    refresh()
                    if (failed.isNotEmpty()) dialog = Dialog.Message("Delete", "Could not delete:\n" +
                        failed.joinToString("\n") { it.name }.take(600))
                }
            }
        }
    }

    fun renameFile(f: File) {
        dialog = Dialog.Rename("Rename", f.name) { name ->
            val t = File(f.parentFile, name.trim())
            // "a.txt" to "A.txt" is the same file on shared storage, which ignores case
            val taken = t.exists() && !runCatching { java.nio.file.Files.isSameFile(f.toPath(), t.toPath()) }.getOrDefault(false)
            if (name.isBlank() || name.contains('/') || taken || !f.renameTo(t)) toast("Cannot rename to \"$name\"")
            selectedFiles.clear()
            refresh()
        }
    }

    fun createArchiveDialog(sources: List<File> = selectedFiles.toList(), destDir: File = dir) {
        if (sources.isEmpty()) return
        val received = sources.all { it.absolutePath.startsWith(ctx.cacheDir.absolutePath) }
        val parent = sources[0].parentFile
        // the storage root is called "0" and received files are in a numbered cache folder: not useful names
        val folderName = parent?.takeIf { p -> !received && Storage.roots(ctx).none { it.dir == p } }?.name
        dialog = Dialog.Create(sources, destDir, Paths.suggestArchiveName(sources, destDir, folderName), received)
    }

    fun create(sources: List<File>, dest: File, opts: CreateOptions, addToExisting: Boolean) {
        runTask("Creating ${dest.name}") { p ->
            val outs = if (addToExisting) {
                ZipEditor.add(dest, sources, "", opts.password, opts.level, p, opts.deleteSources, opts.testAfter)
                listOf(dest)
            } else ArchiveWriter.create(dest, sources, opts, p)
            withContext(Dispatchers.Main) {
                selectedFiles.clear()
                if (dest.parentFile == dir) refresh() else navigate(dest.parentFile!!)
                val what = if (outs.size > 1) "${outs.size} volumes (${outs.first().name} …)" else outs.first().name
                messages.tryEmit(UiMessage("Created $what", "Open") { openArchive(outs.first()) })
            }
        }
    }

    // ---------------------------------------------------------------- archives
    fun openArchive(file: File, password: CharArray? = null, displayName: String = file.name, extractBase: File? = null) {
        runTask("Opening $displayName", determinate = false) { openNow(file, password, displayName, extractBase) }
    }

    /** Open inside an already running task. */
    private suspend fun openNow(file: File, password: CharArray?, displayName: String, extractBase: File?) {
        val tries = PasswordTries()
        var pw = password
        while (true) {
            val wrong = try {
                val r = Archives.open(file, pw)
                val a = OpenArchive(file, displayName, r, pw, extractBase ?: file.parentFile ?: Storage.downloads())
                withContext(Dispatchers.Main) {
                    archive?.reader?.let { old -> closeReader(old) }
                    archive = a
                    folder = ""
                    selectedEntries.clear()
                }
                return
            } catch (e: PasswordRequiredException) {
                false
            } catch (e: WrongPasswordException) {
                true
            }
            pw = nextPassword(displayName, wrong, tries) ?: return
        }
    }

    private fun closeReader(r: ArchiveReader) {
        viewModelScope.launch(worker) { runCatching { r.close() } }
    }

    fun closeArchive() {
        archive?.reader?.let { closeReader(it) }
        archive = null
        folder = ""
        selectedEntries.clear()
        refresh()
    }

    /** Re-open after the archive changed or a password became known. */
    private suspend fun reopen(a: OpenArchive, password: CharArray? = a.password): OpenArchive {
        runCatching { a.reader.close() }
        val n = OpenArchive(a.file, a.displayName, Archives.open(a.file, password), password, a.extractBase)
        withContext(Dispatchers.Main) {
            archive = n
            selectedEntries.retainAll(n.reader.entries.map { it.path }.toSet())
            if (!n.tree.isFolder(folder)) folder = ""
        }
        return n
    }

    fun enterFolder(path: String) {
        folder = path
        selectedEntries.clear()
    }

    fun folderUp(): Boolean {
        if (folder.isEmpty()) return false
        folder = folder.substringBeforeLast('/', "")
        selectedEntries.clear()
        return true
    }

    fun toggleEntry(path: String) {
        if (path in selectedEntries) selectedEntries.remove(path) else selectedEntries.add(path)
    }

    fun extractDialog(selection: List<String>? = selectedEntries.toList().ifEmpty { null }) {
        val a = archive ?: return
        val stem = Paths.stripArchiveExtension(a.displayName).ifEmpty { "extracted" }
        val chosen = selection ?: a.reader.entries.map { it.path }
        val tops = chosen.map { it.removePrefix(if (folder.isEmpty()) "" else "$folder/").substringBefore('/') }.toSet()
        dialog = Dialog.Extract(selection, a.extractBase, File(a.extractBase, stem), tops.size > 1,
            stripPrefix = if (selection != null && folder.isNotEmpty()) folder else "")
    }

    fun extract(selection: List<String>?, dest: File, mode: OverwriteMode, keepPaths: Boolean, stripPrefix: String) {
        val a0 = archive ?: return
        runTask("Extracting ${a0.displayName}") { p ->
            var a = a0
            val tries = PasswordTries()
            while (true) {
                try {
                    val res = a.reader.extract(selection, ExtractOptions(dest, mode, keepPaths, stripPrefix), p, ::askOverwrite)
                    withContext(Dispatchers.Main) {
                        if (res.errors.isNotEmpty()) {
                            dialog = Dialog.Message("Extracted with errors", res.errors.joinToString("\n").take(3000))
                        } else {
                            val n = res.extracted.size
                            messages.tryEmit(UiMessage("Extracted $n file(s)" + (if (res.skipped.isNotEmpty()) ", skipped ${res.skipped.size}" else ""),
                                "Show") { closeArchive(); navigate(dest) })
                        }
                    }
                    return@runTask
                } catch (e: PasswordRequiredException) {
                    a = unlock(a, false, tries) ?: return@runTask
                } catch (e: WrongPasswordException) {
                    a = unlock(a, true, tries) ?: return@runTask
                }
            }
        }
    }

    /** Extract one entry to the cache and hand it to another app. */
    fun viewEntry(path: String) = extractToCache(listOf(path), "view") { files ->
        files.firstOrNull()?.let { Storage.openExternally(ctx, it) }
    }

    fun shareEntries(paths: List<String>) = extractToCache(paths, "share") { files ->
        if (files.isNotEmpty()) Storage.share(ctx, files)
    }

    private fun extractToCache(paths: List<String>, kind: String, then: (List<File>) -> Unit) {
        val a0 = archive ?: return
        runTask("Preparing ${paths.size} file(s)") { p ->
            val dest = File(ctx.cacheDir, "$kind/${SystemClock.elapsedRealtime()}")
            var a = a0
            val tries = PasswordTries()
            while (true) {
                try {
                    val res = a.reader.extract(paths, ExtractOptions(dest, OverwriteMode.RENAME, keepPaths = false), p)
                    if (res.errors.isNotEmpty()) throw ArchiveException(res.errors.joinToString("\n"))
                    withContext(Dispatchers.Main) { then(res.extracted) }
                    return@runTask
                } catch (e: PasswordRequiredException) {
                    a = unlock(a, false, tries) ?: return@runTask
                } catch (e: WrongPasswordException) {
                    a = unlock(a, true, tries) ?: return@runTask
                }
            }
        }
    }

    fun testArchive() {
        val a0 = archive ?: return
        runTask("Testing ${a0.displayName}") { p ->
            var a = a0
            val tries = PasswordTries()
            while (true) {
                try {
                    val errs = a.reader.test(p)
                    withContext(Dispatchers.Main) {
                        dialog = if (errs.isEmpty()) Dialog.Message("Test", "No errors found in ${a.displayName}.")
                        else Dialog.Message("Test found problems", errs.joinToString("\n").take(3000))
                    }
                    return@runTask
                } catch (e: PasswordRequiredException) {
                    a = unlock(a, false, tries) ?: return@runTask
                } catch (e: WrongPasswordException) {
                    a = unlock(a, true, tries) ?: return@runTask
                }
            }
        }
    }

    fun showInfo() {
        archive?.let { dialog = Dialog.Info(it.displayName, it.info) }
    }

    fun deleteEntries(paths: List<String>) {
        val a = archive ?: return
        dialog = Dialog.Confirm("Delete from archive?", paths.joinToString("\n") { it.substringAfterLast('/') }.take(600), "Delete") {
            runTask("Deleting from ${a.displayName}", determinate = false) {
                ZipEditor.delete(a.file, paths)
                reopen(a)
                withContext(Dispatchers.Main) { selectedEntries.clear() }
            }
        }
    }

    fun renameEntry(path: String) {
        val a = archive ?: return
        dialog = Dialog.Rename("Rename in archive", path.substringAfterLast('/')) { name ->
            runTask("Renaming", determinate = false) {
                ZipEditor.rename(a.file, path, name.trim())
                reopen(a)
                withContext(Dispatchers.Main) { selectedEntries.clear() }
            }
        }
    }

    // ---------------------------------------------------------------- intents from other apps
    fun handleIntent(intent: Intent?) {
        intent ?: return
        when (intent.action) {
            Intent.ACTION_VIEW -> intent.data?.let { uri -> openUri(uri) }
            Intent.ACTION_SEND, Intent.ACTION_SEND_MULTIPLE -> {
                val uris = streams(intent)
                if (uris.isNotEmpty()) importAndCompress(uris)
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun streams(intent: Intent): List<Uri> = if (intent.action == Intent.ACTION_SEND) {
        listOfNotNull(if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
            else intent.getParcelableExtra(Intent.EXTRA_STREAM))
    } else {
        (if (Build.VERSION.SDK_INT >= 33) intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else intent.getParcelableArrayListExtra(Intent.EXTRA_STREAM)).orEmpty()
    }

    private fun openUri(uri: Uri) {
        runTask("Opening", determinate = false) {
            val name = Storage.displayName(ctx, uri)
            val f = Storage.copyToCache(ctx, uri, "incoming")
            val base = if (f.absolutePath.startsWith(ctx.cacheDir.absolutePath)) Storage.downloads() else f.parentFile!!
            openNow(f, null, name, base)
        }
    }

    private fun importAndCompress(uris: List<Uri>) {
        runTask("Receiving ${uris.size} file(s)", determinate = false) {
            val folder = "shared/${SystemClock.elapsedRealtime()}"
            val files = uris.map { Storage.copyToCache(ctx, it, folder, unique = true) }
            withContext(Dispatchers.Main) { createArchiveDialog(files, Storage.downloads()) }
        }
    }

    // ---------------------------------------------------------------- tasks, questions
    private fun runTask(title: String, determinate: Boolean = true, block: suspend (Progress) -> Unit) {
        if (task != null) {
            toast("Please wait for the current operation to finish")
            return
        }
        val t = TaskState(title, determinate)
        task = t
        val notes = mutableListOf<String>()
        val progress = object : Progress {
            private var last = 0L
            private var done = 0L
            override fun total(bytes: Long) {
                t.total = bytes
                done = 0
                t.done = 0
            }

            override fun file(name: String) {
                t.file = name
            }

            override fun message(text: String) {
                notes.add(text)
            }

            override fun advance(bytes: Long) {
                done += bytes
                val now = SystemClock.uptimeMillis()
                if (now - last > 80) {
                    last = now
                    t.done = done
                }
            }

            override val isCancelled get() = t.cancelled
        }
        viewModelScope.launch(worker) {
            try {
                block(progress)
                if (notes.isNotEmpty()) withContext(Dispatchers.Main) { dialog = Dialog.Message(title, notes.joinToString("\n\n")) }
            } catch (e: CancelledException) {
                messages.tryEmit(UiMessage("Cancelled"))
            } catch (e: ArchiveException) {
                withContext(Dispatchers.Main) { dialog = Dialog.Message(title, e.message ?: e.toString()) }
            } catch (e: Exception) {
                withContext(Dispatchers.Main) { dialog = Dialog.Message(title, "Error: ${e.message ?: e}") }
            } finally {
                withContext(Dispatchers.Main) {
                    if (task === t) task = null
                    refresh()
                }
            }
        }
    }

    fun cancelTask() {
        task?.cancelled = true
    }

    /** Re-open `a` with the next password. Null when the user cancels. */
    private suspend fun unlock(a: OpenArchive, wrong: Boolean, tries: PasswordTries): OpenArchive? {
        var isWrong = wrong
        var closed = false
        while (true) {
            val pw = nextPassword(a.displayName, isWrong, tries)
            if (pw == null) {
                if (closed) reopen(a)            // the archive on screen must stay usable
                return null
            }
            try {
                return reopen(a, pw)
            } catch (e: WrongPasswordException) {
                isWrong = true
                closed = true
            }
        }
    }

    /** Remembered passwords first, without asking; then the user, from the worker thread. */
    private suspend fun nextPassword(name: String, wrong: Boolean, tries: PasswordTries): CharArray? {
        val last = tries.entered
        if (wrong && last != null) remembered.remove(last)
        remembered.firstOrNull { tries.tried.add(it) }?.let { return it.toCharArray() }
        val d = CompletableDeferred<CharArray?>()
        withContext(Dispatchers.Main) { dialog = Dialog.Password(name, wrong && last != null) { d.complete(it) } }
        val pw = d.await() ?: return null
        tries.entered = String(pw)
        tries.tried.add(String(pw))
        if (keepPasswords) {
            remembered.remove(String(pw))
            remembered.add(0, String(pw))
        }
        return pw
    }

    fun forgetPasswords() {
        remembered.clear()
        toast("Remembered passwords forgotten")
    }

    /** Called by the extractor on the worker thread; blocks until the user answers. */
    private fun askOverwrite(target: File, entry: ArchiveEntry): OverwriteAnswer {
        val d = CompletableDeferred<OverwriteAnswer>()
        dialog = Dialog.Overwrite(target, entry, d)
        return runBlocking { d.await() }
    }

    fun dismissDialog() {
        when (val d = dialog) {
            is Dialog.Password -> d.onResult(null)
            is Dialog.Overwrite -> d.answer.complete(OverwriteAnswer.CANCEL)
            else -> Unit
        }
        dialog = null
    }

    fun toast(text: String) {
        messages.tryEmit(UiMessage(text))
    }

    override fun onCleared() {
        remembered.clear()
        archive?.reader?.let { runCatching { it.close() } }
        worker.close()
    }
}
