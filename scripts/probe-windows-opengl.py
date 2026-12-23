"""Record OpenGL into EMFs natively, and play them back.

Everything runs in a process of its own, so that a picture can only come from
the file, and one that crashes ends nothing else. ``opengl/`` then holds:

* ``setup-*.emf``: a triangle, for each way to give the recording DC a pixel
  format that let a rendering context be made.
* ``direct-*.png``: OpenGL on each of ``SURFACES``, without a metafile. Nothing
  can be said about playing on one that shows nothing here.
* ``play-*.png``: files played in several ways onto white.
* ``record-*.emf``: the cases of ``CASES``, played where the triangle was drawn.
"""

import argparse
import ctypes
import platform
import re
import struct
import subprocess
import sys
from collections import Counter
from contextlib import contextmanager
from ctypes import wintypes
from itertools import product
from pathlib import Path

from windows_wmf_render import (
    bind,
    check,
    gdiplus_metafile,
    gdiplus_render,
    gdiplus_session,
    module_versions,
    reference_surface,
)

OUTPUT = Path("opengl")
SIZE = 128
PTR, INT, DWORD, BOOL = ctypes.c_void_p, ctypes.c_int, wintypes.DWORD, wintypes.BOOL
KINDS = {
    "i": INT,
    "I": ctypes.c_uint,
    "H": ctypes.c_ushort,
    "f": ctypes.c_float,
    "d": ctypes.c_double,
    "B": ctypes.c_ubyte,
    "p": PTR,
}
# The parameters of each function; those that return something are called apart.
SIGNATURES = {
    "glBegin": "I",
    "glBindTexture": "II",
    "glBitmap": "iiffffp",
    "glCallList": "I",
    "glClear": "I",
    "glClearColor": "ffff",
    "glClearDepth": "d",
    "glColor3f": "fff",
    "glColor3ub": "BBB",
    "glColorPointer": "iIip",
    "glDrawArrays": "Iii",
    "glDrawElements": "IiIp",
    "glDrawPixels": "iiIIp",
    "glEnable": "I",
    "glEnableClientState": "I",
    "glEnd": "",
    "glEndList": "",
    "glFinish": "",
    "glFlush": "",
    "glLightfv": "IIp",
    "glLineStipple": "iH",
    "glLineWidth": "f",
    "glLoadIdentity": "",
    "glMaterialfv": "IIp",
    "glMatrixMode": "I",
    "glNewList": "II",
    "glNormal3f": "fff",
    "glOrtho": "dddddd",
    "glPixelStorei": "Ii",
    "glPopMatrix": "",
    "glPushMatrix": "",
    "glRasterPos2f": "ff",
    "glRectf": "ffff",
    "glRotatef": "ffff",
    "glTexCoord2f": "ff",
    "glTexImage2D": "IiiiiiIIp",
    "glTexParameteri": "IIi",
    "glTranslatef": "fff",
    "glVertex2f": "ff",
    "glVertex2i": "ii",
    "glVertexPointer": "iIip",
    "glViewport": "iiii",
}


def floats(*values):
    return struct.pack(f"<{len(values)}f", *values)


VIEW = (
    ("glViewport", 0, 0, SIZE, SIZE),
    ("glMatrixMode", 0x1701),
    ("glLoadIdentity",),
    ("glOrtho", 0, SIZE, 0, SIZE, -100, 100),
    ("glMatrixMode", 0x1700),
    ("glLoadIdentity",),
)
YELLOW = (("glClearColor", 1, 1, 0, 1), ("glClear", 0x4000))
TRIANGLE = (
    ("glBegin", 4),
    ("glColor3f", 1, 0, 0),
    ("glVertex2f", 20, 20),
    ("glColor3f", 0, 1, 0),
    ("glVertex2f", 108, 20),
    ("glColor3f", 0, 0, 1),
    ("glVertex2f", 64, 100),
    ("glEnd",),
)
FLUSH = (("glFlush",),)
TEXTURED = (
    ("glEnable", 0x0DE1),
    ("glColor3f", 1, 1, 1),
    ("glBegin", 7),
    ("glTexCoord2f", 0, 0),
    ("glVertex2f", 16, 16),
    ("glTexCoord2f", 1, 0),
    ("glVertex2f", 112, 16),
    ("glTexCoord2f", 1, 1),
    ("glVertex2f", 112, 112),
    ("glTexCoord2f", 0, 1),
    ("glVertex2f", 16, 112),
    ("glEnd",),
)


def texture(size):
    data = bytes(
        value for y in range(size) for x in range(size) for value in (x * 255 // size, y * 255 // size, 99, 255)
    )
    return (
        ("glBindTexture", 0x0DE1, 7),
        ("glTexParameteri", 0x0DE1, 0x2800, 0x2600),
        ("glTexParameteri", 0x0DE1, 0x2801, 0x2600),
        ("glTexImage2D", 0x0DE1, 0, 4, size, size, 0, 0x1908, 0x1401, data),
    )


CORNERS = floats(20, 20, 108, 20, 64, 100)
COLORS = floats(1, 0, 0, 0, 1, 0, 0, 0, 1)
CASES = {
    "triangle": VIEW + YELLOW + TRIANGLE + FLUSH,
    "uncleared": VIEW + TRIANGLE + FLUSH,
    "unflushed": VIEW + YELLOW + TRIANGLE,
    "finished": VIEW + YELLOW + TRIANGLE + (("glFinish",),),
    "double": VIEW + YELLOW + TRIANGLE + (("swap",),),
    "nothing": (),
    "no-context": (),
    "state": VIEW + YELLOW[:1],
    "clear": YELLOW,
    "flushes": VIEW + FLUSH + YELLOW + FLUSH + TRIANGLE + FLUSH + (("glRectf", 2, 2, 12, 12),) + FLUSH + FLUSH,
    "no-view": (*YELLOW, ("glColor3f", 1, 0, 0), ("glRectf", -0.5, -0.5, 0.5, 0.25), *FLUSH),
    "list": (*VIEW, *YELLOW, ("glNewList", 5, 0x1300), *TRIANGLE, ("glEndList",), ("glCallList", 5), *FLUSH),
    "arrays": (
        *VIEW,
        *YELLOW,
        ("glEnableClientState", 0x8074),
        ("glEnableClientState", 0x8076),
        ("glVertexPointer", 2, 0x1406, 0, CORNERS),
        ("glColorPointer", 3, 0x1406, 0, COLORS),
        ("glDrawArrays", 4, 0, 3),
        ("glDrawElements", 2, 3, 0x1401, bytes((2, 1, 0))),
        *FLUSH,
    ),
    "texture": VIEW + YELLOW + texture(4) + TEXTURED + FLUSH,
    "large-texture": VIEW + YELLOW + texture(256) + TEXTURED + FLUSH,
    "images": (
        *VIEW,
        *YELLOW,
        ("glRasterPos2f", 10, 10),
        ("glDrawPixels", 8, 8, 0x1908, 0x1401, bytes((0, 0, 255, 255)) * 64),
        ("glColor3f", 1, 0, 0),
        ("glRasterPos2f", 60, 60),
        ("glPixelStorei", 0x0CF5, 1),
        ("glBitmap", 8, 8, 0, 0, 10, 0, bytes((0xFF, 0x81, 0xBD, 0xA5, 0xA5, 0xBD, 0x81, 0xFF))),
        *FLUSH,
    ),
    "lighting": (
        *VIEW,
        *YELLOW,
        ("glClearDepth", 1),
        ("glClear", 0x100),
        ("glEnable", 0x0B71),
        ("glEnable", 0x0B50),
        ("glEnable", 0x4000),
        ("glLightfv", 0x4000, 0x1203, floats(1, 1, 1, 0)),
        ("glMaterialfv", 0x0404, 0x1602, floats(0.25, 0.5, 1, 1)),
        ("glPushMatrix",),
        ("glTranslatef", 64, 64, 0),
        ("glRotatef", 30, 0, 1, 0),
        ("glNormal3f", 0, 0, 1),
        ("glRectf", -40, -40, 40, 40),
        ("glPopMatrix",),
        *FLUSH,
    ),
    "lines": (
        *VIEW,
        ("glLineWidth", 3),
        ("glEnable", 0x0B24),
        ("glLineStipple", 2, 0x0F0F),
        ("glColor3ub", 10, 20, 30),
        ("glBegin", 1),
        ("glVertex2i", 5, 6),
        ("glVertex2i", 120, 90),
        ("glEnd",),
        *FLUSH,
    ),
    "gdi": (
        ("fill", 0, 0, 60, 60, 0x0000FF),
        *VIEW,
        *TRIANGLE,
        *FLUSH,
        ("fill", 50, 50, 80, 80, 0xFF0000),
        ("glColor3f", 0, 0, 0),
        ("glRectf", 60, 60, 70, 100),
        *FLUSH,
        ("fill", 100, 100, 128, 128, 0x008000),
    ),
    "gdi-unflushed": (
        ("fill", 0, 0, 60, 60, 0x0000FF),
        *VIEW,
        *TRIANGLE,
        ("fill", 50, 50, 80, 80, 0xFF0000),
    ),
    "two-contexts": (*VIEW, *YELLOW, *FLUSH, ("context",), *VIEW, *TRIANGLE, *FLUSH),
}
REFERENCES = ("bitmap", "window", "display", "none")
ORDERS = ("metafile", "reference", "both")
SURFACES = ("bottom-up", "24-bit", "compatible", "top-down", "window")
FORMATS = ("plain", "formatted")  # Whether the surface has a pixel format before the file is played.


def pixel_format(window, double=False):
    flags = (0x4 if window else 0x8) | (0x1 if double else 0x10) | 0x20  # Window or bitmap, double or GDI, OpenGL.
    return struct.pack("<HHI20B3I", 40, 1, flags, 0, 24, *bytes(13), 16, *bytes(4), 0, 0, 0)


class Native:
    """The functions of GDI and OpenGL that this takes, with a line printed for each step that can fail."""

    def __init__(self):
        self.gl = ctypes.WinDLL("opengl32", use_last_error=True)  # Before any pixel format is asked for.
        self.gdi = ctypes.WinDLL("gdi32", use_last_error=True)
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.functions = {
            name: bind(self.gl, name, None, *(KINDS[kind] for kind in kinds)) for name, kinds in SIGNATURES.items()
        }
        self.error = bind(self.gl, "glGetError", ctypes.c_uint)
        self.string = bind(self.gl, "glGetString", ctypes.c_char_p, ctypes.c_uint)
        self.integers = bind(self.gl, "glGetIntegerv", None, ctypes.c_uint, PTR)
        self.create = bind(self.gl, "wglCreateContext", PTR, PTR)
        self.current = bind(self.gl, "wglMakeCurrent", BOOL, PTR, PTR)
        self.delete = bind(self.gl, "wglDeleteContext", BOOL, PTR)
        self.choose = bind(self.gdi, "ChoosePixelFormat", INT, PTR, PTR)
        self.set_format = bind(self.gdi, "SetPixelFormat", BOOL, PTR, INT, PTR)
        self.get_format = bind(self.gdi, "GetPixelFormat", INT, PTR)
        self.swap = bind(self.gdi, "SwapBuffers", BOOL, PTR)
        self.flush = bind(self.gdi, "GdiFlush", BOOL)

    def step(self, name, function, *arguments):
        ctypes.set_last_error(0)
        result = function(*arguments)
        print(f"  {name}: {result} error={ctypes.get_last_error()}", flush=True)
        return result

    def give_format(self, name, dc, descriptor):
        number = self.step(f"ChoosePixelFormat({name})", self.choose, dc, descriptor)
        self.step(f"SetPixelFormat({name})", self.set_format, dc, number, descriptor)
        self.step(f"GetPixelFormat({name})", self.get_format, dc)

    def fill(self, dc, left, top, right, bottom, color):
        brush = bind(self.gdi, "CreateSolidBrush", PTR, DWORD)(color)
        rectangle = wintypes.RECT(left, top, right, bottom)
        bind(self.user, "FillRect", INT, PTR, PTR, PTR)(dc, ctypes.byref(rectangle), brush)
        bind(self.gdi, "DeleteObject", BOOL, PTR)(brush)

    def draw(self, dc, calls):
        """Make the calls with a new context; whether there was one."""
        context = self.step("wglCreateContext", self.create, dc)
        if not context or not self.step("wglMakeCurrent", self.current, dc, context):
            return False
        contexts = [context]
        try:
            names = {0x1F00: "vendor", 0x1F01: "renderer", 0x1F02: "version"}
            print(" ", {name: self.string(code) for code, name in names.items()})
            for name, *arguments in calls:
                if name == "fill":
                    self.fill(dc, *arguments)
                elif name == "swap":
                    self.step("SwapBuffers", self.swap, dc)
                elif name == "context":
                    contexts.append(self.step("wglCreateContext", self.create, dc))
                    self.step("wglMakeCurrent", self.current, dc, contexts[-1])
                else:
                    self.functions[name](*arguments)
            print(f"  glGetError: {self.error()}")
            viewport = (INT * 4)()
            self.integers(0x0BA2, viewport)
            print(f"  viewport: {tuple(viewport)}", flush=True)
        finally:
            self.step("wglMakeCurrent(none)", self.current, None, None)
            for context in contexts:
                self.step("wglDeleteContext", self.delete, context)
        return True

    @contextmanager
    def window(self):
        """The DC of a visible window of the size of the pictures, in white."""
        procedure = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, PTR, wintypes.UINT, ctypes.c_size_t, ctypes.c_ssize_t)

        class WindowClass(ctypes.Structure):
            _fields_ = [
                ("style", wintypes.UINT),
                ("procedure", procedure),
                ("extra", INT * 2),
                ("handles", PTR * 4),
                ("menu", ctypes.c_wchar_p),
                ("name", ctypes.c_wchar_p),
            ]

        default = bind(self.user, "DefWindowProcW", ctypes.c_ssize_t, *procedure._argtypes_)
        kind = WindowClass(style=0x20, procedure=procedure(default), name="opengl-probe")  # CS_OWNDC
        check(bind(self.user, "RegisterClassW", wintypes.ATOM, PTR)(ctypes.byref(kind)), "RegisterClassW")
        make = bind(self.user, "CreateWindowExW", PTR, DWORD, *(ctypes.c_wchar_p,) * 2, DWORD, *(INT,) * 4, *(PTR,) * 4)
        style = 0x96000000  # WS_POPUP, WS_VISIBLE, WS_CLIPSIBLINGS and WS_CLIPCHILDREN
        window = check(make(8, kind.name, "", style, 0, 0, SIZE, SIZE, None, None, None, None), "CreateWindowExW")
        message = ctypes.create_string_buffer(64)
        peek = bind(self.user, "PeekMessageW", BOOL, PTR, PTR, *(wintypes.UINT,) * 3)
        dispatch = bind(self.user, "DispatchMessageW", ctypes.c_ssize_t, PTR)
        while peek(message, None, 0, 0, 1):
            dispatch(message)
        dc = check(bind(self.user, "GetDC", PTR, PTR)(window), "GetDC")
        self.fill(dc, 0, 0, SIZE, SIZE, 0xFFFFFF)
        try:
            yield dc
        finally:
            bind(self.user, "ReleaseDC", INT, PTR, PTR)(window, dc)
            bind(self.user, "DestroyWindow", BOOL, PTR)(window)

    @contextmanager
    def reference(self, name):
        if name == "bitmap":
            with self.surface("top-down") as (dc, _):
                yield dc
        elif name == "window":
            with self.window() as dc:
                yield dc
        elif name == "display":
            dc = bind(self.user, "GetDC", PTR, PTR)(None)
            yield dc
            bind(self.user, "ReleaseDC", INT, PTR, PTR)(None, dc)
        else:
            yield None

    @contextmanager
    def surface(self, name):
        """The DC of a white surface in MM_TEXT, and a function that reads its picture."""
        from PIL import Image

        with reference_surface(SIZE, SIZE) as (gdi, own, bits):
            bind(gdi, "SetMapMode", INT, PTR, INT)(own, 1)
            copy = bind(gdi, "BitBlt", BOOL, PTR, *(INT,) * 4, PTR, INT, INT, DWORD)

            def picture(dc):
                self.flush()
                if dc != own:
                    check(copy(own, 0, 0, SIZE, SIZE, dc, 0, 0, 0x00CC0020), "BitBlt")
                    self.flush()
                return Image.frombytes("RGB", (SIZE, SIZE), ctypes.string_at(bits, SIZE * SIZE * 4), "raw", "BGRX")

            if name == "top-down":
                yield own, lambda: picture(own)
            elif name == "window":
                with self.window() as dc:
                    yield dc, lambda: picture(dc)
            else:
                select = bind(gdi, "SelectObject", PTR, PTR, PTR)
                dc = check(bind(gdi, "CreateCompatibleDC", PTR, PTR)(None), "CreateCompatibleDC")
                if name == "compatible":
                    screen = bind(self.user, "GetDC", PTR, PTR)(None)
                    bitmap = bind(gdi, "CreateCompatibleBitmap", PTR, PTR, INT, INT)(screen, SIZE, SIZE)
                    bind(self.user, "ReleaseDC", INT, PTR, PTR)(None, screen)
                else:
                    header = struct.pack("<IiiHH6I", 40, SIZE, SIZE, 1, 24 if name == "24-bit" else 32, *(0,) * 6)
                    create = bind(gdi, "CreateDIBSection", PTR, PTR, PTR, wintypes.UINT, PTR, PTR, DWORD)
                    bitmap = create(dc, header, 0, ctypes.byref(PTR()), None, 0)
                previous = check(select(dc, check(bitmap, name)), "SelectObject")
                self.fill(dc, 0, 0, SIZE, SIZE, 0xFFFFFF)
                yield dc, lambda: picture(dc)
                select(dc, previous)
                bind(gdi, "DeleteObject", BOOL, PTR)(bitmap)
                bind(gdi, "DeleteDC", BOOL, PTR)(dc)


def report(name, image):
    """The commonest colours of a picture, which is saved under ``name``."""
    image.save(OUTPUT / f"{name}.png")
    count = Counter(image.get_flattened_data() if hasattr(image, "get_flattened_data") else image.getdata())
    common = " ".join(f"{bytes(color).hex()}:{number}" for color, number in count.most_common(5))
    print(f"  picture {name}: {len(count)} colours {common}", flush=True)


def record(name, calls, reference, order):
    """Record ``calls`` as the EMF ``name``."""
    native = Native()
    gdi = native.gdi
    descriptor = pixel_format(reference != "bitmap", "double" in name)
    capability = bind(gdi, "GetDeviceCaps", INT, PTR, INT)
    create = bind(gdi, "CreateEnhMetaFileW", PTR, PTR, ctypes.c_wchar_p, PTR, ctypes.c_wchar_p)
    with native.reference(reference) as dc:
        if order != "metafile" and dc:
            native.give_format("reference", dc, descriptor)
        screen = dc or bind(native.user, "GetDC", PTR, PTR)(None)
        edges = [
            round(SIZE * 100 * capability(screen, size) / capability(screen, pixels))
            for size, pixels in ((4, 8), (6, 10))
        ]
        frame = wintypes.RECT(0, 0, *edges)
        recording = native.step("CreateEnhMetaFile", create, dc, None, ctypes.byref(frame), None)
        if order != "reference":
            native.give_format("metafile", recording, descriptor)
        if name != "record-no-context":
            native.draw(recording, calls)
        metafile = native.step("CloseEnhMetaFile", bind(gdi, "CloseEnhMetaFile", PTR, PTR), recording)
        if not metafile:
            return
        read = bind(gdi, "GetEnhMetaFileBits", wintypes.UINT, PTR, wintypes.UINT, PTR)
        data = ctypes.create_string_buffer(read(metafile, 0, None))
        read(metafile, len(data), data)
        kept = ctypes.create_string_buffer(40)
        read_format = bind(gdi, "GetEnhMetaFilePixelFormat", wintypes.UINT, PTR, wintypes.UINT, PTR)
        print(f"  GetEnhMetaFilePixelFormat: {read_format(metafile, 40, kept)} {kept.raw.hex()}")
        (OUTPUT / f"{name}.emf").write_bytes(data.raw)
        show(data.raw)


def records(data):
    position = 0
    while position + 8 <= len(data):
        kind, size = struct.unpack_from("<II", data, position)
        yield kind, data[position : position + size]
        position += max(size, 8)


def show(data):
    for kind, record in records(data):
        if kind == 1:
            bounds, frame = struct.unpack_from("<4i", record, 8), struct.unpack_from("<4i", record, 24)
            extension = struct.unpack_from("<3I", record, 88)
            print(
                f"  header {len(record)} bytes: bounds {bounds} frame {frame} format size, offset, OpenGL {extension}"
            )
        print(
            f"  record {kind} of {len(record)} bytes: {record[8:168].hex(' ', 4)}{' ...' if len(record) > 168 else ''}"
        )
    sys.stdout.flush()


def direct(name, surface):
    """What the calls draw on a surface without a metafile."""
    native = Native()
    with native.surface(surface) as (dc, picture):
        native.give_format(surface, dc, pixel_format(surface == "window", "double" in name))
        native.draw(dc, CASES[name])
        report(f"direct-{name}-{surface}", picture())


OPENGL = (102, 103)


def rebuilt(data, change):
    """The file with what ``change`` makes of each of its records, or without those it makes nothing of."""
    changed = list(filter(None, (change(kind, record) for kind, record in records(data))))
    result = bytearray(b"".join(changed))
    struct.pack_into("<II", result, 48, len(result), len(changed))
    return bytes(result)


def header_fields(**fields):
    offsets = {"size": 88, "opengl": 96}

    def change(kind, record):
        if kind != 1:
            return record
        record = bytearray(record)
        for name, value in fields.items():
            struct.pack_into("<I", record, offsets[name], value)
        return bytes(record)

    return change


def zeroed(kind, record):
    fixed = {102: 12, 103: 28}.get(kind)
    return record if fixed is None else record[:fixed] + bytes(len(record) - fixed)


EDITS = {
    "whole": lambda kind, record: record,
    "without": lambda kind, record: None if kind in OPENGL else record,
    "zeroed": zeroed,
    "no-flag": header_fields(opengl=0),
    "no-format": header_fields(size=0),
    "neither": header_fields(opengl=0, size=0),
}
WAYS = ("whole", "twice", "small", "clipped", "enumerated", "gdi+")


def play(name, edit, surface, form, way="whole"):
    """Play a file on a surface; one that is ``image`` is a bitmap of GDI+'s own."""
    data = rebuilt((OUTPUT / f"{name}.emf").read_bytes(), EDITS[edit])
    label = f"play-{name}-{edit}-{surface}-{form}-{way}"
    if surface == "image":
        with gdiplus_session() as gdiplus, gdiplus_metafile(gdiplus, data) as image:
            report(label, gdiplus_render(gdiplus, SIZE, SIZE, lambda graphics: draw_image(gdiplus, graphics, image)))
        loaded()
        return
    native = Native()
    gdi = native.gdi
    metafile = bind(gdi, "SetEnhMetaFileBits", PTR, wintypes.UINT, PTR)(len(data), data)
    play_file = bind(gdi, "PlayEnhMetaFile", BOOL, PTR, PTR, PTR)
    with native.surface(surface) as (dc, picture):
        if form == "formatted":
            native.give_format(surface, dc, pixel_format(surface == "window"))

        def played(left, top, right, bottom):
            rectangle = wintypes.RECT(left, top, right, bottom)
            native.step("PlayEnhMetaFile", play_file, dc, metafile, ctypes.byref(rectangle))

        if way == "gdi+":
            with (
                gdiplus_session() as gdiplus,
                gdiplus_metafile(gdiplus, data) as image,
                gdiplus.created("GdipCreateFromHDC", dc, delete="GdipDeleteGraphics") as graphics,
            ):
                draw_image(gdiplus, graphics, image)
        elif way == "small":
            played(10, 20, 90, 60)
        elif way == "twice":
            played(0, 0, 64, 64)
            played(64, 64, 128, 128)
        elif way == "enumerated":
            enumerate_records(native, dc, metafile)
        else:
            if way == "clipped":
                bind(gdi, "IntersectClipRect", INT, PTR, *(INT,) * 4)(dc, 40, 40, 100, 70)
            played(0, 0, SIZE, SIZE)
        native.step(f"GetPixelFormat({surface})", native.get_format, dc)
        report(label, picture())
    loaded()


def draw_image(gdiplus, graphics, image):
    gdiplus("GdipDrawImageRectI", graphics, image, 0, 0, SIZE, SIZE)


def enumerate_records(native, dc, metafile):
    results = []
    function = ctypes.WINFUNCTYPE(INT, PTR, PTR, PTR, INT, ctypes.c_ssize_t)
    play_record = bind(native.gdi, "PlayEnhMetaFileRecord", BOOL, PTR, PTR, PTR, wintypes.UINT)

    def each(dc, table, record, count, _):
        results.append((ctypes.cast(record, ctypes.POINTER(DWORD))[0], play_record(dc, table, record, count)))
        return 1

    enumerate_file = bind(native.gdi, "EnumEnhMetaFile", BOOL, PTR, PTR, function, PTR, PTR)
    rectangle = wintypes.RECT(0, 0, SIZE, SIZE)
    native.step("EnumEnhMetaFile", enumerate_file, dc, metafile, function(each), None, ctypes.byref(rectangle))
    print(f"  records {results}")


def loaded():
    module = bind(ctypes.WinDLL("kernel32"), "GetModuleHandleW", PTR, ctypes.c_wchar_p)
    print("  loaded:", [name for name in ("opengl32", "glmf32", "glu32") if module(name)], flush=True)


def child(*arguments):
    """Run one step in a process of its own; what it printed."""
    print(" ".join(arguments), flush=True)
    command = (sys.executable, __file__, "--output", str(OUTPUT), "--step", *arguments)
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=30, check=False)
    except subprocess.TimeoutExpired as error:
        print(f"  took over 30 seconds: {error.stdout}", flush=True)
        return ""
    print(done.stdout, end="")
    if done.returncode:
        print(f"  ended with 0x{done.returncode & 0xFFFFFFFF:08x} {done.stderr.strip().splitlines()[-4:]}")
    sys.stdout.flush()
    return done.stdout


def drew(output):
    """Whether the picture of a step holds the triangle, whose colours blend."""
    count = re.search(r"picture \S+ (\d+) colours", output)
    return bool(count) and int(count[1]) > 100


def has_opengl(name):
    path = OUTPUT / f"{name}.emf"
    return path.exists() and any(kind in OPENGL for kind, _ in records(path.read_bytes()))


def main():
    global OUTPUT
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--step", nargs="+")
    arguments = parser.parse_args()
    OUTPUT = arguments.output
    if arguments.step:
        step, *rest = arguments.step
        if step == "record":
            name, case, reference, order = rest
            record(name, CASES[case], reference, order)
        elif step == "direct":
            direct(*rest)
        else:
            play(*rest)
        return
    OUTPUT.mkdir(exist_ok=True)
    print(f"Windows OpenGL probe: {platform.platform()}")
    print(f"Module versions: {module_versions(('gdi32full.dll', 'opengl32.dll', 'glmf32.dll', 'gdiplus.dll'))}")
    library = Path("C:/Windows/System32/glmf32.dll")
    if library.exists():
        names = sorted(set(re.findall(rb"\0((?:__gls|gls|Glmf)\w+)(?=\0)", library.read_bytes())))
        print(f"Names in glmf32.dll: {b' '.join(names).decode()}")
    recorded = []
    for reference, order in product(REFERENCES, ORDERS):
        if reference == "none" and order != "metafile":
            continue
        name = f"setup-{reference}-{order}"
        child("record", name, "triangle", reference, order)
        if has_opengl(name):
            recorded.append((reference, order))
    print(f"Setups that recorded OpenGL: {recorded}", flush=True)
    able = [surface for surface in SURFACES if drew(child("direct", "triangle", surface))]
    print(f"Surfaces that OpenGL draws on: {able}", flush=True)
    files = [f"setup-{setup}" for setup in ("bitmap-metafile", "window-metafile", "bitmap-reference")]
    playing = [
        (name, surface, form)
        for name, surface, form in product(filter(has_opengl, files), SURFACES, FORMATS)
        if drew(child("play", name, "whole", surface, form))
    ]
    print(f"Files, surfaces and formats that played OpenGL: {playing}", flush=True)
    # The first surface of each kind that showed a triangle, or one that OpenGL draws on.
    targets = {surface == "window": (surface, "plain") for surface in reversed(able)}
    targets |= {surface == "window": (surface, form) for _, surface, form in reversed(playing)}
    for case, (window, (surface, form)) in product(CASES, sorted(targets.items())):
        name = f"record-{'window' if window else 'bitmap'}-{case}"
        child("record", name, case, "window" if window else "bitmap", "metafile")
        child("direct", case, surface)
        child("play", name, "whole", surface, form)
        if case in ("triangle", "gdi"):
            for edit in list(EDITS)[1:]:
                child("play", name, edit, surface, form)
            for way in WAYS[1:]:
                child("play", name, "whole", surface, form, way)
            child("play", name, "whole", "image", "plain", "gdi+")


if __name__ == "__main__":
    main()
