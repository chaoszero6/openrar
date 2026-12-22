"""Copy and move files and folders between ordinary folders (drag & drop in the main window)."""
from __future__ import annotations

import os
import shutil
from datetime import datetime

from .model import ArchiveError, Cancelled, Entry, Interaction, Reporter
from .util import same_path, unique_path

CHUNK = 1 << 20


def _inside(path: str, folder: str) -> bool:
    p, f = (os.path.normcase(os.path.realpath(x)) for x in (path, folder))
    return p == f or p.startswith(f.rstrip(os.sep) + os.sep)


def _size(path: str) -> int:
    if os.path.islink(path) or not os.path.isdir(path):
        return os.lstat(path).st_size
    return sum(os.lstat(os.path.join(r, f)).st_size for r, _d, fs in os.walk(path) for f in fs)


def transfer(paths: list[str], dest: str, move: bool, reporter: Reporter | None = None,
             ui: Interaction | None = None) -> list[str]:
    """Copy or move `paths` into the folder `dest`. Asks before replacing files; folders are merged.
    When moving, an original is removed only after its copy is complete. Returns the new top-level paths."""
    reporter = reporter or Reporter()
    ui = ui or Interaction()
    policy = {"all": ""}
    if not os.path.isdir(dest):
        raise ArchiveError(f"The folder does not exist: {dest}")
    paths = [p for p in paths if not (move and same_path(os.path.dirname(os.path.abspath(p)), dest))]
    for p in paths:
        if os.path.isdir(p) and not os.path.islink(p) and _inside(dest, p):
            raise ArchiveError(f"Cannot put the folder \"{os.path.basename(p)}\" into itself.")
    reporter.set_total(sum(_size(p) for p in paths))

    def resolve(src, dst):
        """Where to write, or None to skip."""
        if not os.path.lexists(dst):
            return dst
        if same_path(src, dst):
            return unique_path(dst)                 # copy next to the original
        if os.path.isdir(dst):
            raise ArchiveError(f"A folder with this name already exists: {dst}")
        ans = policy["all"]
        if not ans:
            st = os.stat(src)
            ans = ui.ask_overwrite(dst, Entry(os.path.basename(src), size=st.st_size,
                                              mtime=datetime.fromtimestamp(st.st_mtime)))
            if ans in ("yes_all", "no_all"):
                ans = policy["all"] = ans[:-4]
        if ans == "cancel":
            raise Cancelled("Operation cancelled")
        return {"yes": dst, "rename": unique_path(dst)}.get(ans)

    def copy_file(src, dst):
        tmp = dst + ".openrar-tmp"
        try:
            with open(src, "rb") as i, open(tmp, "wb") as o:
                while chunk := i.read(CHUNK):
                    o.write(chunk)
                    reporter.advance(len(chunk))
            shutil.copystat(src, tmp)
            os.replace(tmp, dst)
        except BaseException:
            if os.path.exists(tmp):
                os.chmod(tmp, 0o666)
                os.remove(tmp)
            raise

    def one(src, dst):
        reporter.begin(os.path.basename(src))
        is_dir = os.path.isdir(src) and not os.path.islink(src)
        if move and not os.path.lexists(dst):
            try:
                os.rename(src, dst)                 # same drive: instant
                return dst
            except OSError:
                pass
        if is_dir:
            if same_path(src, dst):
                dst = unique_path(dst)
            if os.path.lexists(dst) and not os.path.isdir(dst):
                raise ArchiveError(f"A file with this name already exists: {dst}")
            names = os.listdir(src)
            os.makedirs(dst, exist_ok=True)
            for n in names:
                one(os.path.join(src, n), os.path.join(dst, n))
            shutil.copystat(src, dst)
            if move and not os.listdir(src):
                os.rmdir(src)
            return dst
        dst = resolve(src, dst)
        if dst is None:
            return None
        if os.path.islink(src):
            if os.path.lexists(dst):
                os.remove(dst)
            os.symlink(os.readlink(src), dst)
        else:
            copy_file(src, dst)
        if move:
            try:
                os.remove(src)
            except PermissionError:
                os.chmod(src, 0o666)
                os.remove(src)
        return dst

    done = [one(p, os.path.join(dest, os.path.basename(os.path.abspath(p)))) for p in paths]
    return [d for d in done if d]
