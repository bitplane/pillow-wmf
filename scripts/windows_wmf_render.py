"""Minimal native metafile oracle: PlayMetaFile or PlayEnhMetaFile into a top-down 32-bit DIB."""

from __future__ import annotations

import ctypes
import os
import struct
from contextlib import contextmanager
from ctypes import wintypes

from PIL import Image


class BitmapInfoHeader(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("width", wintypes.LONG),
        ("height", wintypes.LONG),
        ("planes", wintypes.WORD),
        ("bit_count", wintypes.WORD),
        ("compression", wintypes.DWORD),
        ("size_image", wintypes.DWORD),
        ("x_pixels_per_meter", wintypes.LONG),
        ("y_pixels_per_meter", wintypes.LONG),
        ("colors_used", wintypes.DWORD),
        ("colors_important", wintypes.DWORD),
    ]


class BitmapInfo(ctypes.Structure):
    _fields_ = [("header", BitmapInfoHeader), ("colors", wintypes.DWORD * 1)]


def bind(gdi, name, result, *args):
    function = getattr(gdi, name)
    function.restype = result
    function.argtypes = args
    return function


def check(handle, name):
    if not handle:
        raise OSError(ctypes.get_last_error(), f"{name} failed")
    return handle


@contextmanager
def private_fonts(paths):
    """Make supplied oracle fonts available only to this process."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    add = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    remove = bind(gdi, "RemoveFontResourceExW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    loaded = []
    try:
        for path in paths:
            path = str(path.resolve())
            check(add(path, 0x10, None), f"AddFontResourceExW({path})")  # FR_PRIVATE
            loaded.append(path)
        yield
    finally:
        for path in reversed(loaded):
            check(remove(path, 0x10, None), "RemoveFontResourceExW")


@contextmanager
def reference_surface(width: int, height: int):
    """The shared native DC/DIB and initial mapping for images and probes."""
    if os.name != "nt":
        raise RuntimeError("Native WMF rendering requires Windows")
    if width < 1 or height < 1:
        raise ValueError("Expected positive dimensions")

    gdi = ctypes.WinDLL("gdi32", use_last_error=True)

    def api(name, result, *args):
        return bind(gdi, name, result, *args)

    ptr = ctypes.c_void_p
    dword = wintypes.DWORD
    integer = ctypes.c_int
    create_dc = api("CreateCompatibleDC", ptr, ptr)
    delete_dc = api("DeleteDC", wintypes.BOOL, ptr)
    create_dib = api("CreateDIBSection", ptr, ptr, ptr, wintypes.UINT, ctypes.POINTER(ptr), ptr, dword)
    select = api("SelectObject", ptr, ptr, ptr)
    delete_object = api("DeleteObject", wintypes.BOOL, ptr)
    set_map_mode = api("SetMapMode", integer, ptr, integer)
    set_window = api("SetWindowExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
    set_viewport = api("SetViewportExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
    dc = None
    bitmap = None
    previous = None
    try:
        dc = check(create_dc(None), "CreateCompatibleDC")
        info = BitmapInfo()
        info.header = BitmapInfoHeader(40, width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
        bits = ptr()
        bitmap = check(create_dib(dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0), "CreateDIBSection")
        previous = check(select(dc, bitmap), "SelectObject")
        ctypes.memset(bits, 255, width * height * 4)
        check(set_map_mode(dc, 8), "SetMapMode")  # MM_ANISOTROPIC
        check(set_window(dc, width, height, None), "SetWindowExtEx")
        check(set_viewport(dc, width, height, None), "SetViewportExtEx")
        yield gdi, dc, bits
    finally:
        if previous and dc:
            select(dc, previous)
        if bitmap:
            delete_object(bitmap)
        if dc:
            delete_dc(dc)


def leading_comment_data(source: bytes) -> bytes:
    """Concatenated data of the WMFC comments that begin a WMF, unvalidated."""
    position, pieces = 18, []
    while position + 10 <= len(source):
        words, function, escape, count = struct.unpack_from("<IHHH", source, position)
        data = source[position + 10 : position + 10 + count]
        if function != 0x0626 or escape != 0x000F or data[:4] != b"WMFC" or len(data) < 34 or words < 3:
            break
        pieces.append(data[34 : 34 + struct.unpack_from("<I", data, 22)[0]])
        position += words * 2
    return b"".join(pieces)


def render_wmf(source: bytes, width: int, height: int, *, require_success: bool = True) -> Image.Image:
    """Render WMF bytes as SetWinMetaFileBits chooses the picture.

    When SetWinMetaFileBits returns exactly the EMF embedded in the leading
    WMFC comments, GDI considers the wrapper intact: that EMF is rendered as
    ``render_emf`` does. Otherwise PlayMetaFile plays the records, which may
    change the initial 1:1 mapping. The optional 22-byte placeable wrapper is
    not passed to GDI; its suggested bounds do not override the DC profile.
    Probes use ``require_success`` to report a failed PlayMetaFile; reference
    images keep whatever playback drew, as ``render_emf`` does.
    """
    if source.startswith(bytes.fromhex("d7cdc69a")):
        if len(source) < 22:
            raise ValueError("Truncated placeable WMF header")
        source = source[22:]
    if not source:
        raise ValueError("Expected nonempty WMF bytes")
    if embedded := native_embedded_emf(source):
        return render_emf(embedded, width, height)
    with reference_surface(width, height) as (gdi, dc, bits):
        ptr = ctypes.c_void_p
        set_bits = bind(gdi, "SetMetaFileBitsEx", ptr, wintypes.UINT, ptr)
        delete_meta = bind(gdi, "DeleteMetaFile", wintypes.BOOL, ptr)
        play = bind(gdi, "PlayMetaFile", wintypes.BOOL, ptr, ptr)
        flush = bind(gdi, "GdiFlush", wintypes.BOOL)
        source_buffer = ctypes.create_string_buffer(source)
        metafile = check(set_bits(len(source), source_buffer), "SetMetaFileBitsEx")
        try:
            played = play(dc, metafile)
            if require_success:
                check(played, "PlayMetaFile")
            check(flush(), "GdiFlush")
            pixels = ctypes.string_at(bits, width * height * 4)
            return Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX")
        finally:
            delete_meta(metafile)


def native_embedded_emf(source: bytes) -> bytes | None:
    """The embedded EMF, when SetWinMetaFileBits returns it unchanged."""
    candidate = leading_comment_data(source)
    if not candidate:
        return None
    with reference_surface(1, 1) as (gdi, dc, _bits):
        ptr = ctypes.c_void_p
        set_win = bind(gdi, "SetWinMetaFileBits", ptr, wintypes.UINT, ptr, ptr, ptr)
        get_bits = bind(gdi, "GetEnhMetaFileBits", wintypes.UINT, ptr, wintypes.UINT, ptr)
        delete_meta = bind(gdi, "DeleteEnhMetaFile", wintypes.BOOL, ptr)
        source_buffer = ctypes.create_string_buffer(source)
        metafile = check(set_win(len(source), source_buffer, dc, None), "SetWinMetaFileBits")
        try:
            size = get_bits(metafile, 0, None)
            buffer = ctypes.create_string_buffer(size)
            get_bits(metafile, size, buffer)
        finally:
            delete_meta(metafile)
    return candidate if buffer.raw == candidate else None


def render_emf(source: bytes, width: int, height: int) -> Image.Image:
    """Render EMF bytes with PlayEnhMetaFile, fitting the picture frame to the canvas.

    The result is the image even when a record failed natively. The target
    rectangle is the whole canvas in the reference DC's 1:1
    logical units, as Pillow loading fits the frame to the requested size.
    """
    if not source:
        raise ValueError("Expected nonempty EMF bytes")
    with reference_surface(width, height) as (gdi, dc, bits):
        ptr = ctypes.c_void_p
        set_bits = bind(gdi, "SetEnhMetaFileBits", ptr, wintypes.UINT, ptr)
        delete_meta = bind(gdi, "DeleteEnhMetaFile", wintypes.BOOL, ptr)
        play = bind(gdi, "PlayEnhMetaFile", wintypes.BOOL, ptr, ptr, ctypes.POINTER(wintypes.RECT))
        flush = bind(gdi, "GdiFlush", wintypes.BOOL)
        source_buffer = ctypes.create_string_buffer(source)
        metafile = check(set_bits(len(source), source_buffer), "SetEnhMetaFileBits")
        try:
            # PlayEnhMetaFile reports FALSE when any record fails, for example
            # SetPixelV outside the surface, after drawing everything else.
            play(dc, metafile, ctypes.byref(wintypes.RECT(0, 0, width, height)))
            check(flush(), "GdiFlush")
            pixels = ctypes.string_at(bits, width * height * 4)
            return Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX")
        finally:
            delete_meta(metafile)


def module_versions(names=("gdi32.dll", "gdi32full.dll", "win32u.dll", "gdiplus.dll")) -> dict[str, str]:
    """File versions of the native graphics modules, to notice oracle changes."""
    version = ctypes.WinDLL("version", use_last_error=True)
    size_of = bind(version, "GetFileVersionInfoSizeW", wintypes.DWORD, ctypes.c_wchar_p, ctypes.c_void_p)
    info_of = bind(
        version, "GetFileVersionInfoW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p
    )
    query = bind(
        version,
        "VerQueryValueW",
        wintypes.BOOL,
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.UINT),
    )
    result = {}
    for name in names:
        size = size_of(name, None)
        buffer = ctypes.create_string_buffer(size)
        value, length = ctypes.c_void_p(), wintypes.UINT()
        if (
            not size
            or not info_of(name, 0, size, buffer)
            or not query(buffer, "\\", ctypes.byref(value), ctypes.byref(length))
        ):
            result[name] = "unavailable"
            continue
        # VS_FIXEDFILEINFO: signature, struct version, then file version MS and LS.
        ms, ls = ctypes.cast(value, ctypes.POINTER(wintypes.DWORD))[2:4]
        result[name] = f"{ms >> 16}.{ms & 0xFFFF}.{ls >> 16}.{ls & 0xFFFF}"
    return result
