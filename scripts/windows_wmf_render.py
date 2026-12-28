"""Minimal native metafile oracle.

``render_wmf`` and ``render_emf`` play with GDI into a top-down 32-bit DIB.
``render_emf_plus`` and ``render_wmf_plus`` draw with GDI+ into a GDI+ bitmap, or
with ``window`` on the device context of such a DIB, as GDI+ draws in windows.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import struct
import tempfile
from contextlib import contextmanager, suppress
from ctypes import wintypes
from pathlib import Path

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
def private_fonts(paths, refusable=(), refused=None):
    """Make supplied oracle fonts available only to this process.

    Windows may load no font from one of ``refusable``, which is reported. One of ``paths`` that it refuses is an error,
    or added to the list ``refused``.
    """
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    add = bind(gdi, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    remove = bind(gdi, "RemoveFontResourceExW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    loaded = []
    try:
        for source, required in [*((path, True) for path in paths), *((path, False) for path in refusable)]:
            path = str(source.resolve())
            count = add(path, 0x10, None)  # FR_PRIVATE
            if not required:
                print(f"Windows loaded {count} fonts from {Path(path).name}")
                if not count:
                    continue
            if not count and refused is not None:
                refused.append(source)
                continue
            check(count, f"AddFontResourceExW({path})")
            loaded.append(path)
        yield
    finally:
        for path in reversed(loaded):
            check(remove(path, 0x10, None), "RemoveFontResourceExW")


@contextmanager
def gdi_links(links, paths):
    """Link families for GDI while the context lasts, as Windows' registry key ``FontLink\\SystemLink`` does.

    ``links`` maps a family to the files and families that it links to, in order, and ``paths`` has the files. GDI
    reads that key only when a session starts, but takes links from a process too, from files in Windows' font folder.
    Private fonts must be loaded afterwards, as GDI looks for their links only then: see ``check_links``.
    """
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    names = wintypes.LPCWSTR, wintypes.LPCWSTR
    link = bind(gdi, "EudcLoadLinkW", wintypes.BOOL, *names, ctypes.c_int, ctypes.c_int)
    unlink = bind(gdi, "EudcUnloadLinkW", wintypes.BOOL, *names)
    files = {path.name: path for path in paths}
    folder = Path(os.environ["SYSTEMROOT"]) / "Fonts"
    linked = []
    try:
        for family, targets in links.items():
            for name, _ in targets:
                copy = folder / f"pillow-wmf-{name}"
                if not copy.exists():
                    shutil.copy(files[name], copy)
                # Below 0 the link goes after the others, else before them.
                check(link(family, copy.name, -1, 0), f"EudcLoadLinkW({family}, {name})")
                linked.append((family, copy))
        yield
    finally:
        for family, copy in linked:
            print(f"unlinked {copy.name} from {family}: {unlink(family, copy.name)}", flush=True)
        for copy in {copy for _, copy in linked}:
            with suppress(OSError):  # Windows may keep the file open.
                copy.unlink()


def check_links(families):
    """Make sure that GDI has a link for each of these families."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    ptr, integer = ctypes.c_void_p, ctypes.c_int
    create = bind(gdi, "CreateFontW", ptr, *(integer,) * 5, *(wintypes.DWORD,) * 8, wintypes.LPCWSTR)
    select = bind(gdi, "SelectObject", ptr, ptr, ptr)
    is_linked = bind(gdi, "FontIsLinked", wintypes.BOOL, ptr)
    with reference_surface(1, 1) as (_, dc, _bits):
        for family in families:
            font = check(create(-20, 0, 0, 0, 400, *(0,) * 8, family), "CreateFontW")
            previous = select(dc, font)
            result = is_linked(dc)
            select(dc, previous)
            bind(gdi, "DeleteObject", wintypes.BOOL, ptr)(font)
            check(result, f"FontIsLinked({family})")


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


# GDI+, through its flat API. Every function below returns a status; GdiplusShutdown returns nothing.
HANDLE, INT, UINT, REAL = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_float
HANDLE_OUT = ctypes.POINTER(HANDLE)
PIXEL_FORMAT_24BPP_RGB = 0x00021808
PIXEL_FORMAT_32BPP_RGB = 0x00022009
PIXEL_FORMAT_32BPP_ARGB = 0x0026200A
PIXEL_FORMAT_32BPP_PARGB = 0x000E200B
IMAGE_LOCK_MODE_READ = 1
OPAQUE_WHITE = 0xFFFFFFFF

# The version that GDI+ is started as. 1 is the default of GdiplusStartupInput
# in the Windows headers, and what .NET Framework and .NET Core 3 use; .NET 5
# and later start version 2. The choice affects pixels, see ``Graphics`` in
# pillow_wmf.emfplus. Once a process has started version 2, its settings
# outlast GdiplusShutdown, so one process must never mix the two.
GDIPLUS_VERSION = 1


class GdiplusStartupInput(ctypes.Structure):
    """GdiplusStartupInput, with the last field of GdiplusStartupInputEx, which only version 2 reads."""

    _fields_ = [
        ("version", UINT),
        ("debug_event_callback", HANDLE),
        ("suppress_background_thread", INT),
        ("suppress_external_codecs", INT),
        ("startup_parameters", INT),
    ]


class GdiplusBitmapData(ctypes.Structure):
    _fields_ = [
        ("width", UINT),
        ("height", UINT),
        ("stride", INT),
        ("pixel_format", INT),
        ("scan0", HANDLE),
        ("reserved", ctypes.c_size_t),
    ]


GDIPLUS_API = {
    "GdiplusStartup": (ctypes.POINTER(ctypes.c_size_t), ctypes.POINTER(GdiplusStartupInput), HANDLE),
    "GdipCreateMetafileFromEmf": (HANDLE, INT, HANDLE_OUT),
    "GdipCreateMetafileFromFile": (ctypes.c_wchar_p, HANDLE_OUT),
    "GdipCreateBitmapFromScan0": (INT, INT, INT, INT, HANDLE, HANDLE_OUT),
    "GdipBitmapSetResolution": (HANDLE, REAL, REAL),
    "GdipGetImageGraphicsContext": (HANDLE, HANDLE_OUT),
    "GdipCreateFromHDC": (HANDLE, HANDLE_OUT),
    "GdipGraphicsClear": (HANDLE, UINT),
    "GdipDrawImageRectI": (HANDLE, HANDLE, INT, INT, INT, INT),
    "GdipDeleteGraphics": (HANDLE,),
    "GdipBitmapLockBits": (HANDLE, HANDLE, UINT, INT, ctypes.POINTER(GdiplusBitmapData)),
    "GdipBitmapUnlockBits": (HANDLE, ctypes.POINTER(GdiplusBitmapData)),
    "GdipDisposeImage": (HANDLE,),
    "GdipCreateFontFamilyFromName": (ctypes.c_wchar_p, HANDLE, HANDLE_OUT),
    "GdipGetFamilyName": (HANDLE, HANDLE, ctypes.c_ushort),
    "GdipDeleteFontFamily": (HANDLE,),
}


class GdiplusError(OSError):
    def __init__(self, name, status):
        # Status 7, Win32Error, leaves the reason in the thread's last error.
        reason = f" (Windows error {ctypes.get_last_error()})" if status == 7 else ""
        super().__init__(f"{name} failed with GDI+ status {status}{reason}")
        self.status = status


class Gdiplus:
    """Calls into gdiplus.dll that check the status. Probes pass further signatures as ``api``."""

    def __init__(self, api=None):
        self.api = GDIPLUS_API | (api or {})
        self.dll = ctypes.WinDLL("gdiplus", use_last_error=True)

    def __call__(self, name, *args):
        status = bind(self.dll, name, INT, *self.api[name])(*args)
        if status:
            raise GdiplusError(name, status)

    @contextmanager
    def created(self, name, *args, delete):
        """The handle that ``name`` returns through its last parameter, deleted afterwards."""
        handle = HANDLE()
        self(name, *args, ctypes.byref(handle))
        check(handle, name)
        try:
            yield handle
        finally:
            self(delete, handle)


@contextmanager
def gdiplus_session(version: int = GDIPLUS_VERSION, api=None):
    """GDI+ started as .NET starts it, and shut down after everything inside has been deleted."""
    gdiplus = Gdiplus(api)
    shutdown = bind(gdiplus.dll, "GdiplusShutdown", None, ctypes.c_size_t)
    token = ctypes.c_size_t()
    gdiplus("GdiplusStartup", ctypes.byref(token), ctypes.byref(GdiplusStartupInput(version)), None)
    try:
        yield gdiplus
    finally:
        shutdown(token)


@contextmanager
def gdiplus_metafile(gdiplus, source: bytes):
    """A GDI+ image of EMF bytes, loaded as GDI+ loads an EMF stream or file."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    set_bits = bind(gdi, "SetEnhMetaFileBits", HANDLE, UINT, HANDLE)
    delete_meta = bind(gdi, "DeleteEnhMetaFile", INT, HANDLE)
    handle = check(set_bits(len(source), ctypes.create_string_buffer(source)), "SetEnhMetaFileBits")
    try:
        # FALSE: the handle stays ours. GDI+ uses it until the image is disposed.
        with gdiplus.created("GdipCreateMetafileFromEmf", handle, False, delete="GdipDisposeImage") as metafile:
            yield metafile
    finally:
        check(delete_meta(handle), "DeleteEnhMetaFile")


@contextmanager
def gdiplus_wmf(gdiplus, source: bytes):
    """A GDI+ image of a WMF file, loaded as .NET's ``new Metafile("drawing.wmf")`` does.

    GDI+ reads the placeable header itself, and decides by it whether the file
    stays a WMF or becomes an EMF.
    """
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "drawing.wmf"
        path.write_bytes(source)
        with gdiplus.created("GdipCreateMetafileFromFile", str(path), delete="GdipDisposeImage") as metafile:
            yield metafile


def gdiplus_bitmap_pixels(gdiplus, bitmap, width: int, height: int) -> Image.Image:
    """The pixels as RGB, or as RGBA if any is not opaque, so that a comparison cannot overlook alpha."""
    data = GdiplusBitmapData()
    gdiplus(
        "GdipBitmapLockBits", bitmap, None, IMAGE_LOCK_MODE_READ, PIXEL_FORMAT_32BPP_ARGB, ctypes.byref(data)
    )  # No rectangle: the whole bitmap.
    try:
        if (data.width, data.height, data.stride) != (width, height, 4 * width):
            raise RuntimeError(f"Unexpected bitmap layout {data.width}x{data.height}, stride {data.stride}")
        pixels = ctypes.string_at(data.scan0, data.stride * height)
    finally:
        gdiplus("GdipBitmapUnlockBits", bitmap, ctypes.byref(data))
    image = Image.frombytes("RGBA", (width, height), pixels, "raw", "BGRA")
    return image.convert("RGB") if image.getextrema()[3] == (255, 255) else image


def gdiplus_render(
    gdiplus, width: int, height: int, draw, *, pixel_format: int = PIXEL_FORMAT_32BPP_ARGB, dpi: float | None = 96
) -> Image.Image:
    """What ``draw(graphics)`` draws with the default state on a new opaque white GDI+ bitmap.

    Without a ``dpi`` the bitmap keeps the display's, as one made by .NET does.
    """
    with gdiplus.created(
        "GdipCreateBitmapFromScan0", width, height, 0, pixel_format, None, delete="GdipDisposeImage"
    ) as bitmap:
        if dpi is not None:
            # The graphics takes the resolution when it is created.
            gdiplus("GdipBitmapSetResolution", bitmap, dpi, dpi)
        with gdiplus.created("GdipGetImageGraphicsContext", bitmap, delete="GdipDeleteGraphics") as graphics:
            gdiplus("GdipGraphicsClear", graphics, OPAQUE_WHITE)
            draw(graphics)
        # Deleting the graphics finishes its drawing.
        return gdiplus_bitmap_pixels(gdiplus, bitmap, width, height)


def gdiplus_render_window(gdiplus, width: int, height: int, draw) -> Image.Image:
    """What ``draw(graphics)`` draws with the default state on a white memory device context, ``Graphics.FromHdc``.

    The context has a 32-bit DIB section. GDI+ draws the same on one with a bitmap
    that is compatible with the screen, as on that of a window.
    """
    with reference_surface(width, height) as (gdi, dc, bits):
        check(bind(gdi, "SetMapMode", INT, HANDLE, INT)(dc, 1), "SetMapMode")  # MM_TEXT, as a new context has.
        with gdiplus.created("GdipCreateFromHDC", dc, delete="GdipDeleteGraphics") as graphics:
            draw(graphics)
        check(bind(gdi, "GdiFlush", wintypes.BOOL)(), "GdiFlush")
        return Image.frombytes("RGB", (width, height), ctypes.string_at(bits, width * height * 4), "raw", "BGRX")


def check_gdiplus_family(gdiplus, family: str) -> None:
    """Raise unless GDI+ finds a font family by its name, and not another one in its place."""
    with gdiplus.created("GdipCreateFontFamilyFromName", family, None, delete="GdipDeleteFontFamily") as handle:
        name = ctypes.create_unicode_buffer(32)  # LF_FACESIZE
        gdiplus("GdipGetFamilyName", handle, name, 0)
        if name.value != family:
            raise RuntimeError(f"GDI+ takes the font family {name.value!r} for {family!r}")


def render_emf_plus(
    source: bytes,
    width: int,
    height: int,
    *,
    version: int = GDIPLUS_VERSION,
    load=gdiplus_metafile,
    families=(),
    window: bool = False,
    **target,
) -> Image.Image:
    """Render EMF bytes as ``Graphics.DrawImage(metafile, new Rectangle(0, 0, width, height))`` in .NET.

    GDI+ draws into a 32-bit ARGB bitmap at 96 DPI that was cleared to opaque
    white, with the settings of a new Graphics. Its source rectangle is the
    header frame in pixels of the header's device, plus one on both axes. With ``window`` it draws on a device context instead,
    which has no opacity. ``load`` makes the GDI+ image. GDI+ must find each of
    ``families``, for text in EMF+ records. No process may draw with more than
    one ``version``. ``target`` exists for probes.

    Unlike .NET, which ignores the failure of a metafile to draw, this raises
    on every failed call: a partial picture must not become a reference.
    """
    if os.name != "nt":
        raise RuntimeError("Native GDI+ rendering requires Windows")
    if width < 1 or height < 1:
        raise ValueError("Expected positive dimensions")
    if not source:
        raise ValueError("Expected nonempty metafile bytes")
    with gdiplus_session(version) as gdiplus, load(gdiplus, source) as metafile:
        for family in families:
            check_gdiplus_family(gdiplus, family)

        def draw(graphics):
            gdiplus("GdipDrawImageRectI", graphics, metafile, 0, 0, width, height)

        if window:
            return gdiplus_render_window(gdiplus, width, height, draw)
        return gdiplus_render(gdiplus, width, height, draw, **target)


def render_wmf_plus(source: bytes, width: int, height: int, **options) -> Image.Image:
    """Render WMF bytes, with any placeable header, as ``render_emf_plus`` renders an EMF."""
    return render_emf_plus(source, width, height, load=gdiplus_wmf, **options)


def module_versions(names=("gdi32.dll", "gdi32full.dll", "win32u.dll", "gdiplus.dll")) -> dict[str, str]:
    """File versions of the native graphics modules, to notice oracle changes."""
    version = ctypes.WinDLL("version", use_last_error=True)
    size_of = bind(version, "GetFileVersionInfoSizeW", wintypes.DWORD, ctypes.c_wchar_p, ctypes.c_void_p)
    info_of = bind(
        version, "GetFileVersionInfoW", INT, ctypes.c_wchar_p, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p
    )
    query = bind(
        version,
        "VerQueryValueW",
        INT,
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(UINT),
    )
    result = {}
    for name in names:
        size = size_of(name, None)
        buffer = ctypes.create_string_buffer(size)
        value, length = ctypes.c_void_p(), UINT()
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


def loaded_path(name: str) -> str:
    """The file that a module is loaded from; several copies of a module may be installed."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    file_name = bind(kernel, "GetModuleFileNameW", wintypes.DWORD, HANDLE, ctypes.c_wchar_p, wintypes.DWORD)
    buffer = ctypes.create_unicode_buffer(1024)
    check(file_name(ctypes.WinDLL(name)._handle, buffer, len(buffer)), "GetModuleFileNameW")
    return buffer.value
