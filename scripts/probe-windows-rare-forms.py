"""Native use of rare but valid forms of WMF and EMF files.

Every case runs in a process of its own, since one of them may end it. Blue
belongs to an inner or only picture, red to what the outer file draws after it.

* ``type``: WMFs of several header types, versions and header sizes, in memory
  (SetMetaFileBitsEx and PlayMetaFile, SetWinMetaFileBits) and as a file, with
  and without a placeable header (GetMetaFileW, GdipLoadImageFromFile).
* ``frame``: EMFs whose frame or bounds are empty or reversed, among them the
  one that Windows records when nothing is drawn. PlayEnhMetaFile and GDI+.
* ``inner``: the same in a multi-format comment, before a red square.
* ``depth``: EMFs in the comments of EMFs, by both players.
* ``plus-depth``: EMF+ files that draw an EMF+ file as an image.
* ``blank``: WMFs without a placeable header that leave no mark, as versions 1
  and 2 of GDI+ load and draw them on a yellow page, and the EMFs it makes of
  them. Only with ``--blank``, which runs nothing else.
"""

import argparse
import ctypes
import platform
import struct
import subprocess
import sys
import tempfile
from collections import Counter
from ctypes import wintypes
from pathlib import Path

from windows_wmf_render import (
    HANDLE,
    HANDLE_OUT,
    INT,
    REAL,
    UINT,
    GdiplusError,
    bind,
    gdiplus_metafile,
    gdiplus_render,
    gdiplus_render_window,
    gdiplus_session,
    gdiplus_wmf,
    module_versions,
    reference_surface,
)

from pillow_wmf import Recorder
from pillow_wmf.constants import MFCOMMENT
from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emfplus import Writer
from pillow_wmf.emfplus.constants import MetafileType, UnitType
from pillow_wmf.emfplus.drawing import DrawImage, FillRects
from pillow_wmf.emfplus.images import MetafileImage
from pillow_wmf.emfplus.validation import NO_OBJECT
from pillow_wmf.mapping import ReferenceDevice

SIZE = 100
BLUE, RED = 0xFF0000, 0x0000FF
DEVICE = ReferenceDevice((1000, 1000), (250, 250))
FULL = {"bounds": (0, 0, 99, 99), "frame": (0, 0, 2500, 2500)}
DEPTHS = (1, 2, 8, 9, 12, 16, 32, 64, 128, 256, 512, 1024, 2048)
PLUS_DEPTHS = (1, 8, 9, 16, 32, 64, 128, 256)
GDIPLUS = {
    "GdipLoadImageFromFile": (ctypes.c_wchar_p, HANDLE_OUT),
    "GdipGetImageDimension": (HANDLE, ctypes.POINTER(REAL), ctypes.POINTER(REAL)),
    "GdipGetImageWidth": (HANDLE, ctypes.POINTER(UINT)),
    "GdipGetImageHeight": (HANDLE, ctypes.POINTER(UINT)),
    "GdipGetImageHorizontalResolution": (HANDLE, ctypes.POINTER(REAL)),
    "GdipGetImageBounds": (HANDLE, ctypes.POINTER(REAL * 4), ctypes.POINTER(INT)),
    "GdipGetImageVerticalResolution": (HANDLE, ctypes.POINTER(REAL)),
    "GdipGetMetafileHeaderFromMetafile": (HANDLE, HANDLE),
    "GdipGetHemfFromMetafile": (HANDLE, HANDLE_OUT),
}


def square(color, left, top, right, bottom):
    return (
        fixed.CreateBrushIndirect(1, 0, color, 0),
        fixed.SelectObject(1),
        fixed.Rectangle(left, top, right, bottom),
        fixed.SelectObject(0x80000000),
        fixed.DeleteObject(1),
    )


INNER, OUTER = square(BLUE, 10, 10, 40, 40), square(RED, 60, 60, 90, 90)


def emf(*records, **header):
    return Metafile.build(records, device=DEVICE, **(FULL | header)).to_bytes()


def comment(data, output=(0, 0, SIZE, SIZE)):
    header = struct.pack("<II4iI4I", 0x43494447, 0x40000004, *output, 1, 0x464D4520, 0x10000, len(data), 44)
    return variable.Comment(header + data)


def native_empty():
    """The EMF of a context that nothing was drawn on, which Windows gives a frame of its own."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    create = bind(gdi, "CreateEnhMetaFileW", HANDLE, HANDLE, ctypes.c_wchar_p, HANDLE, ctypes.c_wchar_p)
    close = bind(gdi, "CloseEnhMetaFile", HANDLE, HANDLE)
    bits = bind(gdi, "GetEnhMetaFileBits", UINT, HANDLE, UINT, HANDLE)
    metafile = close(create(None, None, None, None))
    buffer = ctypes.create_string_buffer(bits(metafile, 0, None))
    bits(metafile, len(buffer), buffer)
    return buffer.raw


NOTHING = (0, 0, -1, -1)
FRAMES = {
    "whole": lambda: emf(*INNER),
    "native-empty": native_empty,
    "recorded-empty": lambda: emf(bounds=NOTHING, frame=(0, 0, -26, -26)),
    "empty-with-square": lambda: emf(*INNER, bounds=NOTHING, frame=(0, 0, -26, -26)),
    "one-hundredth": lambda: emf(*INNER, bounds=NOTHING, frame=(0, 0, -1, -1)),
    "empty-frame-only": lambda: emf(*INNER, frame=(0, 0, -26, -26)),
    "empty-moved": lambda: emf(*INNER, bounds=(10, 10, 9, 9), frame=(250, 250, 225, 225)),
    "empty-across": lambda: emf(*INNER, bounds=NOTHING, frame=(0, 0, -26, 2500)),
    "zero-frame": lambda: emf(*INNER, bounds=(0, 0, 0, 0), frame=(0, 0, 0, 0)),
    "empty-bounds": lambda: emf(*INNER, bounds=NOTHING),
    "reversed": lambda: emf(*INNER, frame=(2500, 2500, 0, 0)),
    "reversed-both": lambda: emf(*INNER, bounds=(99, 99, 0, 0), frame=(2500, 2500, 0, 0)),
    "reversed-a-little": lambda: emf(*INNER, bounds=NOTHING, frame=(0, 0, -52, -52)),
    "no-device": lambda: (data := emf(*INNER))[:72] + bytes(16) + data[88:],
}


def wmf(kind=1, version=0x300, header_size=9):
    recorder = Recorder()
    recorder.set_window_extent(SIZE, SIZE)
    recorder.select_object(recorder.create_brush(0, BLUE, 0))
    recorder.rectangle(10, 10, 40, 40)
    data = bytearray(recorder.to_bytes())
    struct.pack_into("<3H", data, 0, kind, header_size, version)
    return bytes(data)


def placeable(data):
    header = struct.pack("<IH4hHI", 0x9AC6CDD7, 0, 0, 0, SIZE, SIZE, 96, 0)
    checksum = 0
    for word in struct.unpack("<10H", header):
        checksum ^= word
    return header + struct.pack("<H", checksum) + data


TYPES = {
    **{f"type-{kind}-version-{version:x}": (kind, version) for kind in (0, 1, 2, 3) for version in (0x300, 0x100)},
    "type-256": (256, 0x300),
    "type-0-version-200": (0, 0x200),
    "type-0-version-0": (0, 0),
    "type-0-header-0": (0, 0x300, 0),
}


def nested(depth):
    data = emf(*INNER)
    for _ in range(depth - 1):
        data = emf(comment(data))
    return emf(comment(data), *OUTER)


def plus_nested(depth):
    def fill(color, left, top):
        return FillRects(color, ((left, top, 30.0, 30.0),), color_brush=True)

    def finish(writer):
        return writer.metafile(bounds=(0, 0, 99, 99), frame=(0, 0, 2475, 2475), device=DEVICE)

    writer = Writer()
    writer.add(fill(0xFF0000FF, 10.0, 10.0))  # Blue.
    metafile = finish(writer)
    for level in range(depth):
        writer = Writer()
        writer.define(0, MetafileImage(MetafileType.EMF_PLUS_ONLY, metafile.to_bytes()))
        whole = (0.0, 0.0, 100.0, 100.0)
        writer.add(DrawImage(NO_OBJECT, UnitType.PIXEL, whole, whole, image=0))
        if level == depth - 1:
            writer.add(fill(0xFFFF0000, 60.0, 60.0))
        metafile = finish(writer)
    return metafile.to_bytes()


def blank_wmf(draw=lambda recorder: None, *, window=True, brush=True):
    """A WMF for ``draw``, with a blue brush selected unless the case has its own."""
    recorder = Recorder()
    if window:
        recorder.set_window_origin(0, 0)
        recorder.set_window_extent(SIZE, SIZE)
    if brush:
        recorder.select_object(recorder.create_brush(0, BLUE, 0))
    draw(recorder)
    return recorder.to_bytes()


def without_marks(recorder):
    recorder.select_object(recorder.create_brush(1, 0, 0))
    recorder.select_object(recorder.create_pen(5, 0, 0))
    recorder.rectangle(20, 20, 80, 80)


def clipped(recorder):
    recorder.intersect_clip_rect(5, 5, 10, 10)
    recorder.rectangle(20, 20, 80, 80)


def without_effect(recorder):
    recorder.set_rop2(11)  # R2_NOP
    recorder.rectangle(20, 20, 80, 80)


def converted(metafile):
    """The WMF that GetWinMetaFileBits makes of an EMF, which has the EMF in its comments."""
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    handle = bind(gdi, "SetEnhMetaFileBits", HANDLE, UINT, HANDLE)(len(metafile), ctypes.create_string_buffer(metafile))
    convert = bind(gdi, "GetWinMetaFileBits", UINT, HANDLE, UINT, HANDLE, INT, HANDLE)
    dc = bind(gdi, "CreateCompatibleDC", HANDLE, HANDLE)(None)
    buffer = ctypes.create_string_buffer(convert(handle, 0, None, 8, dc))
    convert(handle, len(buffer), buffer, 8, dc)
    return buffer.raw


def embedding(metafile):
    """A WMF that has a small EMF in a comment as GetWinMetaFileBits writes it, and records that draw a square."""

    def file(checksum):
        def draw(recorder):
            fields = (b"WMFC", 1, 0x10000, checksum, 0, 1, len(metafile), 0, len(metafile))
            recorder.escape(MFCOMMENT, struct.pack("<4sIIHIIIII", *fields) + metafile)
            recorder.select_object(recorder.create_brush(0, BLUE, 0))
            recorder.rectangle(10, 10, 40, 40)

        return blank_wmf(draw, window=False, brush=False)

    data = file(0)
    return file(-sum(struct.unpack(f"<{len(data) // 2}H", data)) & 0xFFFF)


BLANKS = {
    "control-pixel": lambda: blank_wmf(lambda recorder: recorder.set_pixel(30, 30, BLUE)),
    "control-pixel-no-window": lambda: blank_wmf(lambda recorder: recorder.set_pixel(30, 30, BLUE), window=False),
    "no-records": lambda: blank_wmf(window=False, brush=False),
    "window-only": lambda: blank_wmf(brush=False),
    "small-window-only": lambda: wmf()[:18] + struct.pack("<IHhhIHhhIH", 5, 0x20C, 1, 1, 5, 0x20B, 7, 7, 3, 0),
    "clipped-away": lambda: blank_wmf(clipped),
    "clipped-away-no-window": lambda: blank_wmf(clipped, window=False),
    "outside-window": lambda: blank_wmf(lambda recorder: recorder.rectangle(220, 220, 380, 380)),
    "outside-display": lambda: blank_wmf(lambda recorder: recorder.rectangle(20000, 20000, 20100, 20100)),
    "null-pen-and-brush": lambda: blank_wmf(without_marks, brush=False),
    "null-no-window": lambda: blank_wmf(without_marks, window=False, brush=False),
    "rop2-nop": lambda: blank_wmf(without_effect),
    "patblt-nop": lambda: blank_wmf(lambda recorder: recorder.pat_blt(20, 20, 60, 60, 0x00AA0029)),
    "converted-empty": lambda: converted(native_empty()),
    "converted-whole": lambda: converted(emf(*INNER)),
    "embedded-empty": lambda: embedding(native_empty()),
    "embedded-whole": lambda: embedding(emf(*INNER)),
}


def seen(image):
    """How many pixels are blue, red, and neither these nor white; and the box of the blue ones."""
    image = image.convert("RGB")
    count = Counter(image.get_flattened_data() if hasattr(image, "get_flattened_data") else image.getdata())
    blue, red = count.pop((0, 0, 255), 0), count.pop((255, 0, 0), 0)
    count.pop((255, 255, 255), 0)
    mask = image.split()[0].point(lambda value: 255 if value < 128 else 0)
    return f"blue={blue} red={red} other={sum(count.values())} box={mask.getbbox()}"


def on_surface(play):
    from PIL import Image

    with reference_surface(SIZE, SIZE) as (gdi, dc, bits):
        result = play(gdi, dc)
        gdi.GdiFlush()
        return result, seen(
            Image.frombytes("RGB", (SIZE, SIZE), ctypes.string_at(bits, SIZE * SIZE * 4), "raw", "BGRX")
        )


def play_emf(name, data):
    def play(gdi, dc):
        handle = bind(gdi, "SetEnhMetaFileBits", HANDLE, UINT, HANDLE)(len(data), ctypes.create_string_buffer(data))
        if not handle:
            return f"not loaded, error {ctypes.get_last_error()}"
        ctypes.set_last_error(0)
        rect = wintypes.RECT(0, 0, SIZE, SIZE)
        play = bind(gdi, "PlayEnhMetaFile", wintypes.BOOL, HANDLE, HANDLE, ctypes.POINTER(wintypes.RECT))
        played = play(dc, handle, ctypes.byref(rect))
        return f"loaded, played={played} error={ctypes.get_last_error()}"

    print(f"{name} PlayEnhMetaFile:", *on_surface(play), flush=True)


def play_wmf(name, data):
    source = ctypes.create_string_buffer(data)

    def in_memory(gdi, dc):
        handle = bind(gdi, "SetMetaFileBitsEx", HANDLE, UINT, HANDLE)(len(data), source)
        if not handle:
            return f"not loaded, error {ctypes.get_last_error()}"
        return f"loaded, played={bind(gdi, 'PlayMetaFile', wintypes.BOOL, HANDLE, HANDLE)(dc, handle)}"

    def converted(gdi, dc):
        handle = bind(gdi, "SetWinMetaFileBits", HANDLE, UINT, HANDLE, HANDLE, HANDLE)(len(data), source, dc, None)
        if not handle:
            return f"not loaded, error {ctypes.get_last_error()}"
        rect = wintypes.RECT(0, 0, SIZE, SIZE)
        play = bind(gdi, "PlayEnhMetaFile", wintypes.BOOL, HANDLE, HANDLE, ctypes.POINTER(wintypes.RECT))
        return f"loaded, played={play(dc, handle, ctypes.byref(rect))}"

    def from_file(gdi, dc):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "drawing.wmf"
            path.write_bytes(data)
            handle = bind(gdi, "GetMetaFileW", HANDLE, ctypes.c_wchar_p)(str(path))
            if not handle:
                return f"not loaded, error {ctypes.get_last_error()}"
            played = bind(gdi, "PlayMetaFile", wintypes.BOOL, HANDLE, HANDLE)(dc, handle)
            bind(gdi, "DeleteMetaFile", wintypes.BOOL, HANDLE)(handle)
            return f"loaded, played={played}"

    for how, play in (("SetMetaFileBitsEx", in_memory), ("SetWinMetaFileBits", converted), ("GetMetaFile", from_file)):
        print(f"{name} {how}:", *on_surface(play), flush=True)


def describe(gdiplus, image):
    def value(name, kind):
        result = kind()
        try:
            gdiplus(name, image, ctypes.byref(result))
        except GdiplusError as error:
            return f"status {error.status}"
        return result.value

    across, down, bounds, unit = REAL(), REAL(), (REAL * 4)(), INT()
    gdiplus("GdipGetImageDimension", image, ctypes.byref(across), ctypes.byref(down))
    gdiplus("GdipGetImageBounds", image, ctypes.byref(bounds), ctypes.byref(unit))
    size = value("GdipGetImageWidth", UINT), value("GdipGetImageHeight", UINT)
    resolution = tuple(value(f"GdipGetImage{axis}Resolution", REAL) for axis in ("Horizontal", "Vertical"))
    return f"size={size} dimension={across.value, down.value} bounds={tuple(bounds)} unit={unit.value} dpi={resolution}"


def gdiplus_draw(name, load):
    """What GDI+ says about an image and draws of it, on a bitmap and on a device context."""
    with gdiplus_session(api=GDIPLUS) as gdiplus:
        try:
            with load(gdiplus) as image:
                print(f"{name} loaded:", describe(gdiplus, image), flush=True)
                status = []

                def draw(graphics):
                    try:
                        gdiplus("GdipDrawImageRectI", graphics, image, 0, 0, SIZE, SIZE)
                        status.append(0)
                    except GdiplusError as error:
                        status.append(error.status)

                for where, render in (("bitmap", gdiplus_render), ("window", gdiplus_render_window)):
                    picture = render(gdiplus, SIZE, SIZE, draw)
                    print(f"{name} {where}: status={status.pop()}", seen(picture), flush=True)
        except (GdiplusError, OSError) as error:
            print(f"{name}: {error}", flush=True)


def gdiplus_file(name, data, suffix):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / f"drawing{suffix}"
        path.write_bytes(data)
        gdiplus_draw(
            f"{name} GdipLoadImageFromFile",
            lambda gdiplus: gdiplus.created("GdipLoadImageFromFile", str(path), delete="GdipDisposeImage"),
        )


def gdiplus_emf(name, data):
    gdiplus_draw(f"{name} GdipCreateMetafileFromEmf", lambda gdiplus: gdiplus_metafile(gdiplus, data))


class MetafileHeader(ctypes.Structure):
    _fields_ = [
        ("type", INT),
        ("size", UINT),
        ("version", UINT),
        ("flags", UINT),
        ("dpi_x", REAL),
        ("dpi_y", REAL),
        ("x", INT),
        ("y", INT),
        ("width", INT),
        ("height", INT),
        ("native", ctypes.c_byte * 88),  # A METAHEADER or an ENHMETAHEADER3.
        ("emf_plus_size", INT),
        ("logical_dpi_x", INT),
        ("logical_dpi_y", INT),
    ]


def colours(image):
    """The colours of a picture with their counts, and the box of what is not the yellow page."""
    from PIL import Image, ImageChops

    image = image.convert("RGB")
    box = ImageChops.difference(image, Image.new("RGB", image.size, (255, 255, 0))).getbbox()
    return f"{sorted(image.getcolors(1 << 16), reverse=True)[:4]} box={box}"


def blank(name, data, version):
    """How GDI+ loads and draws a WMF, and the EMF that it holds then."""
    label = f"blank {name} v{version}"
    loaders = {
        "GdipCreateMetafileFromFile": lambda gdiplus, path: gdiplus_wmf(gdiplus, data),
        "GdipLoadImageFromFile": lambda gdiplus, path: gdiplus.created(
            "GdipLoadImageFromFile", path, delete="GdipDisposeImage"
        ),
    }
    with tempfile.TemporaryDirectory() as directory, gdiplus_session(version, GDIPLUS) as gdiplus:
        path = Path(directory) / "drawing.wmf"
        path.write_bytes(data)
        for how, load in loaders.items():
            try:
                with load(gdiplus, str(path)) as image:
                    try:
                        print(f"{label} {how}:", describe(gdiplus, image), flush=True)
                    except GdiplusError as error:
                        print(f"{label} {how}: loaded, but {error}", flush=True)
                    blank_drawn(label, gdiplus, image)
            except (GdiplusError, OSError) as error:
                print(f"{label} {how}: {error}", flush=True)


def blank_drawn(label, gdiplus, image):
    header = MetafileHeader()
    try:
        gdiplus("GdipGetMetafileHeaderFromMetafile", image, ctypes.byref(header))
        fields = {key: getattr(header, key) for key, _ in header._fields_ if key != "native"}
        print(f"{label} header:", fields, bytes(header.native).hex(), flush=True)
    except GdiplusError as error:
        print(f"{label} header: {error}", flush=True)
    status = []

    def draw(graphics):
        gdiplus("GdipGraphicsClear", graphics, 0xFFFFFF00)
        try:
            gdiplus("GdipDrawImageRectI", graphics, image, 0, 0, SIZE, SIZE)
            status.append(0)
        except GdiplusError as error:
            status.append(error.status)

    for where, render in (("bitmap", gdiplus_render), ("window", gdiplus_render_window)):
        picture = render(gdiplus, SIZE, SIZE, draw)
        print(f"{label} {where}: status={status.pop()}", colours(picture), flush=True)
    # Last, as the image is of no use after it.
    handle = ctypes.c_void_p()
    try:
        gdiplus("GdipGetHemfFromMetafile", image, ctypes.byref(handle))
    except GdiplusError as error:
        print(f"{label} emf: {error}", flush=True)
        return
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    bits = bind(gdi, "GetEnhMetaFileBits", UINT, HANDLE, UINT, HANDLE)
    buffer = ctypes.create_string_buffer(bits(handle, 0, None))
    bits(handle, len(buffer), buffer)
    bind(gdi, "DeleteEnhMetaFile", INT, HANDLE)(handle)
    print(f"{label} emf:", buffer.raw.hex(), flush=True)


def case(group, name):
    label = f"{group} {name}"
    if group.startswith("blank"):
        data = BLANKS[name]()
        if group == "blank-1":
            print(f"blank {name} bytes:", data.hex(), flush=True)
        blank(name, data, int(group[-1]))
    elif group == "type":
        data = wmf(*TYPES[name])
        play_wmf(label, data)
        gdiplus_file(label, data, ".wmf")
        gdiplus_file(f"{label} placeable", placeable(data), ".wmf")
    elif group == "frame":
        data = FRAMES[name]()
        if name == "native-empty":
            print(f"{label} bytes:", data.hex(), flush=True)
        play_emf(label, data)
        gdiplus_emf(label, data)
        gdiplus_file(label, data, ".emf")
    elif group == "inner":
        data = emf(comment(FRAMES[name](), (0, 0, 50, 50)), *OUTER)
        play_emf(label, data)
        gdiplus_emf(label, data)
    elif group == "depth-gdi":
        play_emf(label, nested(int(name)))
    elif group == "depth-gdiplus":
        gdiplus_emf(label, nested(int(name)))
    else:
        gdiplus_emf(label, plus_nested(int(name)))


GROUPS = {
    "type": TYPES,
    "frame": FRAMES,
    "inner": FRAMES,
    "depth-gdi": DEPTHS,
    "depth-gdiplus": DEPTHS,
    "plus-depth": PLUS_DEPTHS,
}
# A group for each version of GDI+, as a process may only use one.
BLANK_GROUPS = {"blank-1": BLANKS, "blank-2": BLANKS}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs=2)
    parser.add_argument("--blank", action="store_true")
    arguments = parser.parse_args()
    selected = arguments.case
    if selected:
        case(*selected)
        return
    print(f"Windows rare forms probe: {platform.platform()}")
    print(f"Module versions: {module_versions()}", flush=True)
    for group, names in (BLANK_GROUPS if arguments.blank else GROUPS).items():
        for name in names:
            command = (sys.executable, __file__, "--case", group, str(name))
            try:
                done = subprocess.run(command, capture_output=True, text=True, timeout=90, check=False)
            except subprocess.TimeoutExpired:
                print(f"{group} {name}: took over 90 seconds", flush=True)
                continue
            print(done.stdout, end="")
            if done.returncode:
                tail = done.stderr.strip().splitlines()[-3:]
                print(f"{group} {name}: ended with 0x{done.returncode & 0xFFFFFFFF:08x} {tail}")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
