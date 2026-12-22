"""Drag files that do not exist yet to Explorer or any other program.

Qt needs the files before a drag starts. Here the drag starts at once with the paths the files *will* have, and
`unpack` is called when the button is released over something that accepts them, before the drop is delivered
(IDropSource::QueryContinueDrag). WinRAR and 7-Zip work the same way.

IDropSource and IDataObject are written with ctypes, so no extra package is needed.
"""
from __future__ import annotations

import ctypes
import struct
import sys
import traceback
from ctypes import POINTER, Structure, byref, c_long, c_ulong, c_ushort, c_void_p, wintypes

S_OK, S_FALSE = 0, 1
DRAGDROP_S_DROP, DRAGDROP_S_CANCEL, DRAGDROP_S_USEDEFAULTCURSORS = 0x40100, 0x40101, 0x40102


def _hr(code: int) -> int:
    return code - (1 << 32) if code & 0x80000000 else code


E_NOTIMPL, E_NOINTERFACE, E_FAIL = _hr(0x80004001), _hr(0x80004002), _hr(0x80004005)
DV_E_FORMATETC, OLE_E_ADVISENOTSUPPORTED = _hr(0x80040064), _hr(0x80040003)
DATA_S_SAMEFORMATETC = 0x40130
DROPEFFECT_NONE, DROPEFFECT_COPY = 0, 1
MK_LBUTTON, MK_RBUTTON = 1, 2
CF_HDROP, TYMED_HGLOBAL, DVASPECT_CONTENT, DATADIR_GET = 15, 1, 1, 1
GMEM_MOVEABLE = 2
WM_LBUTTONUP = 0x0202


class FORMATETC(Structure):
    _fields_ = [("cfFormat", c_ushort), ("ptd", c_void_p), ("dwAspect", c_ulong), ("lindex", c_long),
                ("tymed", c_ulong)]


class STGMEDIUM(Structure):
    _fields_ = [("tymed", c_ulong), ("handle", c_void_p), ("pUnkForRelease", c_void_p)]


def _iid(text: str) -> bytes:
    import uuid
    return uuid.UUID(text).bytes_le


IID_IUnknown = _iid("00000000-0000-0000-C000-000000000046")
IID_IDataObject = _iid("0000010E-0000-0000-C000-000000000046")
IID_IDropSource = _iid("00000121-0000-0000-C000-000000000046")

_objects: list["_ComObject"] = []       # a drop target may keep the data object after the drag


class _ComObject:
    """A COM object whose methods are Python methods. `METHODS` follows IUnknown in vtable order."""

    IID = IID_IUnknown
    METHODS: list[tuple] = []

    def __init__(self):
        self.refs = 1
        methods = [("QueryInterface", c_void_p, POINTER(c_void_p)), ("AddRef",), ("Release",), *self.METHODS]
        self._thunks = [ctypes.WINFUNCTYPE(c_long, c_void_p, *args)(self._guard(getattr(self, name)))
                        for name, *args in methods]
        self._vtable = (c_void_p * len(methods))(*[ctypes.cast(t, c_void_p) for t in self._thunks])
        self._this = (c_void_p * 1)(ctypes.addressof(self._vtable))
        self.ptr = c_void_p(ctypes.addressof(self._this))
        _objects.append(self)

    @staticmethod
    def _guard(method):
        def call(_this, *args):
            try:
                return method(*args)
            except BaseException:  # noqa: BLE001 - must not travel through COM
                if sys.stderr:
                    traceback.print_exc()
                return E_FAIL
        return call

    def QueryInterface(self, iid, out):
        if ctypes.string_at(iid, 16) in (IID_IUnknown, self.IID):
            out[0] = self.ptr.value
            self.refs += 1
            return S_OK
        out[0] = None
        return E_NOINTERFACE

    def AddRef(self):
        self.refs += 1
        return self.refs

    def Release(self):
        self.refs -= 1                  # freed by _collect(): never while one of its own methods is running
        return self.refs


def _collect():
    _objects[:] = [o for o in _objects if o.refs > 0]


class _Files(_ComObject):
    """IDataObject with one format: a list of files (CF_HDROP)."""

    IID = IID_IDataObject
    METHODS = [("GetData", POINTER(FORMATETC), POINTER(STGMEDIUM)), ("GetDataHere", c_void_p, c_void_p),
               ("QueryGetData", POINTER(FORMATETC)), ("GetCanonicalFormatEtc", c_void_p, POINTER(FORMATETC)),
               ("SetData", c_void_p, c_void_p, wintypes.BOOL), ("EnumFormatEtc", c_ulong, POINTER(c_void_p)),
               ("DAdvise", c_void_p, c_ulong, c_void_p, c_void_p), ("DUnadvise", c_ulong),
               ("EnumDAdvise", POINTER(c_void_p))]

    def __init__(self, paths: list[str]):
        super().__init__()
        self.paths = paths

    def QueryGetData(self, fmt):
        f = fmt[0]
        return S_OK if f.cfFormat == CF_HDROP and f.tymed & TYMED_HGLOBAL and f.dwAspect == DVASPECT_CONTENT \
            else DV_E_FORMATETC

    def GetData(self, fmt, medium):
        if self.QueryGetData(fmt) != S_OK:
            return DV_E_FORMATETC
        # DROPFILES: offset of the names, drop point, "in client area", "names are UTF-16"
        data = struct.pack("<IiiII", 20, 0, 0, 0, 1) + ("\0".join(self.paths) + "\0\0").encode("utf-16-le", "surrogatepass")
        k = ctypes.windll.kernel32
        k.GlobalAlloc.restype, k.GlobalAlloc.argtypes = c_void_p, [wintypes.UINT, ctypes.c_size_t]
        k.GlobalLock.restype, k.GlobalLock.argtypes = c_void_p, [c_void_p]
        k.GlobalUnlock.argtypes = [c_void_p]
        h = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not h:
            return E_FAIL
        ctypes.memmove(k.GlobalLock(h), data, len(data))
        k.GlobalUnlock(h)
        medium[0].tymed, medium[0].handle, medium[0].pUnkForRelease = TYMED_HGLOBAL, h, None
        return S_OK

    def EnumFormatEtc(self, direction, out):
        out[0] = None
        if direction != DATADIR_GET:
            return E_NOTIMPL
        fmt = FORMATETC(CF_HDROP, None, DVASPECT_CONTENT, -1, TYMED_HGLOBAL)
        return ctypes.windll.shell32.SHCreateStdEnumFmtEtc(1, byref(fmt), out)

    def GetCanonicalFormatEtc(self, _fmt, out):
        out[0].ptd = None
        return DATA_S_SAMEFORMATETC

    def GetDataHere(self, *_):
        return E_NOTIMPL

    def SetData(self, *_):
        return E_NOTIMPL

    def DAdvise(self, *_):
        return OLE_E_ADVISENOTSUPPORTED

    def DUnadvise(self, *_):
        return OLE_E_ADVISENOTSUPPORTED

    def EnumDAdvise(self, *_):
        return OLE_E_ADVISENOTSUPPORTED


class _Source(_ComObject):
    IID = IID_IDropSource
    METHODS = [("QueryContinueDrag", wintypes.BOOL, c_ulong), ("GiveFeedback", c_ulong)]

    def __init__(self, files: _Files, unpack):
        super().__init__()
        self.files, self.unpack = files, unpack
        self.effect = DROPEFFECT_NONE
        self.answer: int | None = None
        self.unpacking = False

    def QueryContinueDrag(self, escape, keys):
        if self.unpacking:              # the progress window handles messages, so this can be called again
            return S_OK
        if self.answer is None:
            if escape or keys & MK_RBUTTON:
                self.answer = DRAGDROP_S_CANCEL
            elif not keys & MK_LBUTTON:
                self.answer = self._released()
        return S_OK if self.answer is None else self.answer

    def _released(self):
        if self.effect == DROPEFFECT_NONE:
            return DRAGDROP_S_CANCEL    # nothing here takes files: do not unpack for nothing
        self.unpacking = True
        try:
            ctypes.windll.user32.ReleaseCapture()     # lets the mouse reach the progress window
            paths = self.unpack()
        finally:
            self.unpacking = False
        if not paths:
            return DRAGDROP_S_CANCEL
        self.files.paths = paths
        return DRAGDROP_S_DROP

    def GiveFeedback(self, effect):
        self.effect = effect & 0xFFFF   # without DROPEFFECT_SCROLL
        return DRAGDROP_S_USEDEFAULTCURSORS


def drag(paths: list[str], unpack) -> bool:
    """Drag `paths`. `unpack()` creates them and returns those that exist now ([] = cancel). True if dropped."""
    _collect()
    files = _Files(paths)
    source = _Source(files, unpack)
    effect = c_ulong(0)
    do = ctypes.windll.ole32.DoDragDrop
    do.restype, do.argtypes = c_long, [c_void_p, c_void_p, c_ulong, POINTER(c_ulong)]
    try:
        # only "copy": with "move" the target would take the files away while others may still need them
        return do(files.ptr, source.ptr, DROPEFFECT_COPY, byref(effect)) == DRAGDROP_S_DROP
    finally:
        source.Release()
        files.Release()


def release_button(hwnd: int):
    """Tell Qt that the button is up. Windows sends the real release to the drag, so Qt would never see it and
    would treat the next click as part of the old one."""
    send = ctypes.windll.user32.SendMessageW
    send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    send(hwnd, WM_LBUTTONUP, 0, 0)
