"""Whether GDI+ draws a metafile on a device context as on its own bitmap, and where not.

Every picture of emfplus_dc_target_cases.py and every EMF+ fixture is drawn by
``Graphics.DrawImage`` on white

* ``bitmap``: the 32-bit ARGB bitmap of the references;
* ``rgb``: a bitmap without opacity, in the format of the device contexts below;
* ``dib``: a memory device context with a 32-bit DIB section, ``Graphics.FromHdc``;
* ``unbatched``: the same while GDI must carry out every operation at once, so
  that a difference from ``dib`` shows operations that GDI+ has overtaken;
* ``compatible``: a memory device context with a bitmap that is compatible with
  the screen, whose pixels GDI+ has no pointer to. It is drawn on by the same
  driver as a window.

Lines are ``picture NAME TARGET``, with the number of pixels that differ from
``bitmap``, the largest difference of a channel and the box around them. For a
fixture ``reference`` tells whether ``bitmap`` is the committed picture. The line
``system`` has what the default smoothing and the formats depend on. The
output directory has NAME.emf and NAME-TARGET.png, and NAME-TARGET-differs.png
in black and white if any pixel does. GDI gets the same fonts as GDI+, and the
``font`` lines tell whether it selects them.
"""

import argparse
import ctypes
import sys
import traceback
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

import emfplus_dc_target_cases
import emfplus_fonts
import windows_wmf_render as native
from PIL import Image, ImageChops
from reference_cases import playback_of
from windows_wmf_render import HANDLE, HANDLE_OUT, INT, UINT, bind, check

ROOT = Path(__file__).resolve().parents[1]
FONTS = [
    ROOT / "test/fonts/layout.ttf",
    ROOT / "test/fonts/kerning.ttf",
    ROOT / "src/pillow_wmf/fonts/liberation/LiberationSans-Regular.ttf",
]
FIXTURES = ROOT / "test/compatibility/emf"
SIZE = WIDTH, HEIGHT = 128, 128
API = {"GdipCreateFromHDC": (HANDLE, HANDLE_OUT)}


@contextmanager
def memory_dc(gdi):
    create = bind(gdi, "CreateCompatibleDC", HANDLE, HANDLE)
    delete = bind(gdi, "DeleteDC", INT, HANDLE)
    dc = check(create(None), "CreateCompatibleDC")
    try:
        yield dc
    finally:
        delete(dc)


@contextmanager
def selected(gdi, dc, bitmap):
    """Select a bitmap, which is deleted afterwards."""
    select = bind(gdi, "SelectObject", HANDLE, HANDLE, HANDLE)
    delete = bind(gdi, "DeleteObject", INT, HANDLE)
    previous = check(select(dc, bitmap), "SelectObject")
    try:
        yield
    finally:
        select(dc, previous)
        delete(bitmap)


@contextmanager
def dib_dc(gdi):
    """A memory device context with a white 32-bit DIB section, and what reads its pixels."""
    create = bind(gdi, "CreateDIBSection", HANDLE, HANDLE, HANDLE, UINT, HANDLE_OUT, HANDLE, wintypes.DWORD)
    flush = bind(gdi, "GdiFlush", INT)
    info, bits = native.BitmapInfo(), HANDLE()
    info.header = native.BitmapInfoHeader(40, WIDTH, -HEIGHT, 1, 32, 0, WIDTH * HEIGHT * 4, 0, 0, 0, 0)

    def pixels():
        flush()
        return Image.frombytes("RGB", SIZE, ctypes.string_at(bits, WIDTH * HEIGHT * 4), "raw", "BGRX")

    with memory_dc(gdi) as dc:
        bitmap = check(create(dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0), "CreateDIBSection")
        with selected(gdi, dc, bitmap):
            ctypes.memset(bits, 255, WIDTH * HEIGHT * 4)
            yield dc, pixels


def draw_on_dc(gdiplus, metafile, dc):
    """``Graphics.FromHdc(dc).DrawImage(metafile, 0, 0, 128, 128)``, finished."""
    with gdiplus.created("GdipCreateFromHDC", dc, delete="GdipDeleteGraphics") as graphics:
        gdiplus("GdipDrawImageRectI", graphics, metafile, 0, 0, WIDTH, HEIGHT)


def on_dib(gdiplus, metafile):
    with dib_dc(ctypes.WinDLL("gdi32", use_last_error=True)) as (dc, pixels):
        draw_on_dc(gdiplus, metafile, dc)
        return pixels()


def unbatched(gdiplus, metafile):
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    limit = bind(gdi, "GdiSetBatchLimit", wintypes.DWORD, wintypes.DWORD)
    before = check(limit(1), "GdiSetBatchLimit")
    try:
        return on_dib(gdiplus, metafile)
    finally:
        limit(before)


def on_compatible(gdiplus, metafile):
    gdi, user = ctypes.WinDLL("gdi32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)
    get_dc, release = bind(user, "GetDC", HANDLE, HANDLE), bind(user, "ReleaseDC", INT, HANDLE, HANDLE)
    create = bind(gdi, "CreateCompatibleBitmap", HANDLE, HANDLE, INT, INT)
    fill = bind(gdi, "PatBlt", INT, HANDLE, *(INT,) * 4, wintypes.DWORD)
    copy = bind(gdi, "BitBlt", INT, HANDLE, *(INT,) * 4, HANDLE, *(INT,) * 2, wintypes.DWORD)
    screen = check(get_dc(None), "GetDC")
    try:
        bitmap = check(create(screen, WIDTH, HEIGHT), "CreateCompatibleBitmap")
    finally:
        release(None, screen)
    with memory_dc(gdi) as dc, selected(gdi, dc, bitmap), dib_dc(gdi) as (other, pixels):
        check(fill(dc, 0, 0, WIDTH, HEIGHT, 0xFF0062), "PatBlt")  # WHITENESS
        draw_on_dc(gdiplus, metafile, dc)
        check(copy(other, 0, 0, WIDTH, HEIGHT, dc, 0, 0, 0xCC0020), "BitBlt")  # SRCCOPY
        return pixels()


def on_bitmap(gdiplus, metafile, **target):
    def draw(graphics):
        gdiplus("GdipDrawImageRectI", graphics, metafile, 0, 0, WIDTH, HEIGHT)

    return native.gdiplus_render(gdiplus, WIDTH, HEIGHT, draw, **target)


def on_rgb(gdiplus, metafile):
    return on_bitmap(gdiplus, metafile, pixel_format=native.PIXEL_FORMAT_32BPP_RGB)


TARGETS = {"bitmap": on_bitmap, "rgb": on_rgb, "dib": on_dib, "unbatched": unbatched, "compatible": on_compatible}


def pictures():
    for name, source in emfplus_dc_target_cases.cases():
        yield name, source, None
    for source in sorted(FIXTURES.glob("emfplus-*.emf")):
        if playback_of(source) == "gdi+":
            yield source.stem, source.read_bytes(), FIXTURES / "128x128" / f"{source.stem}.png"


def differences(first, second):
    """(Pixels that differ, the largest difference of a channel, the box around them), and where they are.

    A picture with opacity is compared by its colours, as the targets without it have no other.
    """
    channels = ImageChops.difference(first.convert("RGB"), second.convert("RGB")).split()
    largest = ImageChops.lighter(ImageChops.lighter(channels[0], channels[1]), channels[2])
    mask = largest.point(lambda value: 255 if value else 0)
    return mask.histogram()[255], largest.getextrema()[1], mask.getbbox(), mask


def check_fonts():
    """Whether GDI selects the very files for their families."""
    for path in FONTS:
        family, data = emfplus_fonts.font_family(path), path.read_bytes()
        with native.reference_surface(1, 1) as (gdi, dc, _bits):
            create = bind(gdi, "CreateFontW", HANDLE, *(INT,) * 5, *(wintypes.DWORD,) * 8, ctypes.c_wchar_p)
            read = bind(gdi, "GetFontData", wintypes.DWORD, HANDLE, *(wintypes.DWORD,) * 2, HANDLE, wintypes.DWORD)
            font = check(create(-16, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 0, 0, family), "CreateFontW")
            with selected(gdi, dc, font):
                buffer = ctypes.create_string_buffer(len(data))
                size = read(dc, 0, 0, buffer, len(data))
        print(f"font {family!r} selected={size == len(data) and buffer.raw == data}")


def system():
    """What the pictures depend on beside the files."""
    gdi, user = ctypes.WinDLL("gdi32", use_last_error=True), ctypes.WinDLL("user32", use_last_error=True)
    capability = bind(gdi, "GetDeviceCaps", INT, HANDLE, INT)
    get_dc, release = bind(user, "GetDC", HANDLE, HANDLE), bind(user, "ReleaseDC", INT, HANDLE, HANDLE)
    screen = check(get_dc(None), "GetDC")
    try:
        found = {name: capability(screen, index) for name, index in (("bits", 12), ("dpi", 88), ("technology", 2))}
    finally:
        release(None, screen)
    for name, action in (("smoothing", 0x4A), ("type", 0x200A), ("contrast", 0x200C)):
        value = UINT()
        user.SystemParametersInfoW(action, 0, ctypes.byref(value), 0)
        found[name] = value.value
    found["remote"] = user.GetSystemMetrics(0x1000)
    print(f"system {found}", flush=True)


def draw_all(output):
    failed = 0
    # GDI needs the fonts in this process from the start. GDI+ finds them only in the user's list.
    with native.private_fonts(FONTS), emfplus_fonts.installed_fonts(FONTS) as available:
        check_fonts()
        for name, source, reference in pictures():
            (output / f"{name}.emf").write_bytes(source)
            emfplus_fonts.required_families(source, available)
            drawn = {}
            with native.gdiplus_session(1, API) as gdiplus, native.gdiplus_metafile(gdiplus, source) as metafile:
                for target, draw in TARGETS.items():
                    try:
                        drawn[target] = draw(gdiplus, metafile)
                    except OSError as error:
                        print(f"picture {name} {target} failed: {error}")
                        failed += 1
                        continue
                    drawn[target].save(output / f"{name}-{target}.png")
            if (bitmap := drawn.pop("bitmap", None)) is None:
                continue
            if reference is not None:
                with Image.open(reference) as committed:
                    same = committed.mode == bitmap.mode and committed.tobytes() == bitmap.tobytes()
                print(f"picture {name} reference={'same' if same else 'differs'}")
            for target, picture in drawn.items():
                count, largest, box, mask = differences(bitmap, picture)
                print(f"picture {name} {target} pixels={count} largest={largest} box={box}")
                if count:
                    mask.save(output / f"{name}-{target}-differs.png")
    return failed


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("emfplus-dc-target"))
    output = parser.parse_args(argv).output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    print(f"versions {native.module_versions()}", flush=True)
    try:
        system()
        failed = draw_all(output)
    except Exception:
        traceback.print_exc(file=sys.stdout)
        return 1
    print(f"failed pictures: {failed or 'none'}")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
