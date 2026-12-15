"""Draw and record many Arabic text calls natively, and find the face Uniscribe falls back to.

For each call of ``arabic_layout_cases.py``, on a fresh 128x128 surface:

    case N result=R position=X,Y extent=CX,CY extents=E,E,... surface=DATA

with the logical current position after the call, GetTextExtentExPointW's
size and partial extents, and the surface: one byte a pixel (0 background,
1 opaque cell, 2 text), compressed with zlib and written in base 64. Then the
EMR_EXTTEXTOUTW records the same call leaves in a metafile:

    record N payload=HEX

Both go to cases.txt in the output directory. Then, for runs a face cannot shape, the size of the Microsoft Sans Serif
Uniscribe draws them with: every height at which that face, selected itself,
draws the run's surface pixel for pixel. Each line gives both faces' text
metrics (height, ascent, descent, internal leading) at the requested height:

    fallback FACE height=H weight=W width=W page=P align=A codes=C own=... other=... equal=H,H ink=...

Last, the ink of runs holding control characters and joiners in places the
other cases avoid, in the marker face:

    control codes=C options=O extent=E ink ...

With ``--unrealized`` it draws only runs in a face without Arabic whose glyph
base a world transform of x scale S makes short. The font driver realizes no
glyph base under about 3.8 16.16 pixels per notional unit, so between S of
about 0.0025 and 0.005 the face, of a 1000 unit em, is realized and a face of a
2048 unit em is not. First the selected face of each request at an identity
transform, with its em, font box and text metrics:

    face REQUEST charset=C selected=NAME em=E box=L,T,R,B metrics=H,A,D,L

Then, for each run and scale, ExtTextOutW within an opaque rectangle (the
pixels of the opaque colour and the ink), then from the current position,
and GetTextExtentExPointW, each with its result:

    unrealized scale=S face=F charset=C codes=C options=O drawn=R opaque=N ink ... moved=R position=X,Y
    measured=R extent=CX,CY extents=E,...
"""

import argparse
import base64
import ctypes
import struct
import zlib
from ctypes import wintypes
from pathlib import Path

from arabic_layout_cases import FACE, SIZE, cases
from windows_wmf_render import bind, check, module_versions, private_fonts, reference_surface

PTR, INTEGER, BOOLEAN = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL
FONTS = sorted((Path(__file__).resolve().parents[1] / "test/fonts").glob("*.ttf"))
FALLBACK = "Microsoft Sans Serif"
ARABIC_CHARSET = 178
BACKGROUND = 0xFFCC99
BEH, ONE, TWO = "ب", "١", "٢"


class LogFont(ctypes.Structure):
    _fields_ = (
        [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
        + [
            (name, ctypes.c_ubyte)
            for name in ("italic", "underline", "strikeout", "charset", "out", "clip", "quality", "pitch")
        ]
        + [("face", ctypes.c_wchar * 32)]
    )


class TextMetric(ctypes.Structure):
    _fields_ = (
        [
            (name, wintypes.LONG)
            for name in (
                "height",
                "ascent",
                "descent",
                "leading",
                "external",
                "average",
                "maximum",
                "weight",
                "overhang",
                "aspect_x",
                "aspect_y",
            )
        ]
        + [(name, ctypes.c_wchar) for name in ("first", "last", "default", "break_")]
        + [(name, ctypes.c_ubyte) for name in ("italic", "underlined", "struck", "pitch", "charset")]
    )


class Gdi:
    """The GDI functions the probe calls, bound once."""

    def __init__(self):
        library = ctypes.WinDLL("gdi32", use_last_error=True)
        for name, result, *args in (
            ("CreateFontIndirectW", PTR, PTR),
            ("SelectObject", PTR, PTR, PTR),
            ("DeleteObject", BOOLEAN, PTR),
            ("SetTextAlign", wintypes.UINT, PTR, wintypes.UINT),
            ("SetBkMode", INTEGER, PTR, INTEGER),
            ("SetBkColor", wintypes.DWORD, PTR, wintypes.DWORD),
            ("SetLayout", wintypes.DWORD, PTR, wintypes.DWORD),
            ("SetMapMode", INTEGER, PTR, INTEGER),
            ("SetWindowExtEx", BOOLEAN, PTR, INTEGER, INTEGER, PTR),
            ("SetViewportExtEx", BOOLEAN, PTR, INTEGER, INTEGER, PTR),
            ("SetGraphicsMode", INTEGER, PTR, INTEGER),
            ("SetWorldTransform", BOOLEAN, PTR, PTR),
            ("SetTextJustification", BOOLEAN, PTR, INTEGER, INTEGER),
            ("SetTextCharacterExtra", INTEGER, PTR, INTEGER),
            ("MoveToEx", BOOLEAN, PTR, INTEGER, INTEGER, PTR),
            ("GetCurrentPositionEx", BOOLEAN, PTR, PTR),
            ("GetTextMetricsW", BOOLEAN, PTR, PTR),
            ("GetTextFaceW", INTEGER, PTR, INTEGER, ctypes.c_wchar_p),
            ("GetOutlineTextMetricsW", wintypes.UINT, PTR, wintypes.UINT, PTR),
            ("GdiFlush", BOOLEAN),
            ("CreateEnhMetaFileW", PTR, PTR, ctypes.c_wchar_p, PTR, ctypes.c_wchar_p),
            ("CloseEnhMetaFile", PTR, PTR),
            ("GetEnhMetaFileBits", wintypes.UINT, PTR, wintypes.UINT, PTR),
            ("DeleteEnhMetaFile", BOOLEAN, PTR),
            (
                "GetTextExtentExPointW",
                BOOLEAN,
                PTR,
                ctypes.c_wchar_p,
                INTEGER,
                INTEGER,
                PTR,
                PTR,
                PTR,
            ),
            (
                "ExtTextOutW",
                BOOLEAN,
                PTR,
                INTEGER,
                INTEGER,
                wintypes.UINT,
                PTR,
                ctypes.c_wchar_p,
                wintypes.UINT,
                PTR,
            ),
        ):
            setattr(self, name, bind(library, name, result, *args))

    def font(self, face, height, *, width=0, weight=400, escapement=0, underline=0, charset=1):
        request = LogFont(
            height=height,
            width=width,
            escapement=escapement,
            orientation=escapement,
            weight=weight,
            underline=underline,
            charset=charset,
            quality=3,
            face=face,
        )
        return check(self.CreateFontIndirectW(ctypes.byref(request)), "font")

    def prepare(self, dc, case):
        """Put the DC in the case's state; returns the font to delete."""
        if case.layout:
            self.SetLayout(dc, case.layout)
        if case.page is not None:
            window, viewport = case.page
            self.SetMapMode(dc, 8)
            self.SetWindowExtEx(dc, *window, None)
            self.SetViewportExtEx(dc, *viewport, None)
        if case.world is not None:
            self.SetGraphicsMode(dc, 2)
            self.SetWorldTransform(dc, ctypes.byref((ctypes.c_float * 6)(*case.world)))
        font = self.font(
            case.face,
            case.height,
            width=case.width,
            weight=case.weight,
            escapement=case.escapement,
            underline=case.underline,
        )
        self.SelectObject(dc, font)
        self.SetTextAlign(dc, case.alignment)
        self.SetBkMode(dc, 2 if case.opaque else 1)
        self.SetBkColor(dc, BACKGROUND)
        self.SetTextJustification(dc, *case.justification)
        self.SetTextCharacterExtra(dc, case.extra)
        self.MoveToEx(dc, case.x, case.y, None)
        return font

    def draw(self, dc, case):
        advances = (INTEGER * len(case.text))(*case.advances) if case.advances else None
        return self.ExtTextOutW(dc, case.x, case.y, case.options, None, case.text, len(case.text), advances)

    def extents(self, dc, text):
        partial, size = (INTEGER * len(text))(), wintypes.SIZE()
        self.GetTextExtentExPointW(dc, text, len(text), 0, None, ctypes.byref(partial), ctypes.byref(size))
        return size, list(partial)

    def metrics(self, dc):
        metric = TextMetric()
        self.GetTextMetricsW(dc, ctypes.byref(metric))
        return tuple(getattr(metric, name) for name in ("height", "ascent", "descent", "leading"))


def surface(bits):
    data = ctypes.string_at(bits, SIZE * SIZE * 4)
    codes = {b"\xff\xff\xff": 0, b"\xff\xcc\x99": 1}
    return bytes(codes.get(data[4 * index : 4 * index + 3], 2) for index in range(SIZE * SIZE))


def ink(pixels):
    """Column runs of drawn pixels, each with its vertical extent."""
    runs = []
    for x in range(SIZE):
        rows = [y for y in range(SIZE) if pixels[y * SIZE + x] == 2]
        span = (min(rows), max(rows)) if rows else None
        if span and runs and runs[-1][1] == x - 1 and runs[-1][2] == span:
            runs[-1][1] = x
        elif span:
            runs.append([x, x, span])
    return " ".join(f"{a}-{b}:{span[0]}-{span[1]}" for a, b, span in runs)


def text_records(data):
    position = 0
    while position < len(data):
        kind, size = struct.unpack_from("<II", data, position)
        if kind == 84:
            yield data[position + 8 : position + size]
        position += size


def draw_cases(gdi, log):
    for number, case in enumerate(cases()):
        with reference_surface(SIZE, SIZE) as (_, dc, bits):
            ctypes.memset(bits, 255, SIZE * SIZE * 4)
            font = gdi.prepare(dc, case)
            size, partial = gdi.extents(dc, case.text)
            result = gdi.draw(dc, case)
            gdi.GdiFlush()
            point = wintypes.POINT()
            gdi.GetCurrentPositionEx(dc, ctypes.byref(point))
            data = base64.b64encode(zlib.compress(surface(bits), 9)).decode()
            print(
                f"case {number} result={result} position={point.x},{point.y} extent={size.cx},{size.cy}"
                f" extents={','.join(map(str, partial))} surface={data}",
                file=log,
            )
            recording = check(gdi.CreateEnhMetaFileW(dc, None, None, None), "metafile")
            recorded = gdi.prepare(recording, case)
            gdi.draw(recording, case)
            metafile = gdi.CloseEnhMetaFile(recording)
            length = gdi.GetEnhMetaFileBits(metafile, 0, None)
            buffer = ctypes.create_string_buffer(length)
            gdi.GetEnhMetaFileBits(metafile, length, buffer)
            gdi.DeleteEnhMetaFile(metafile)
            for payload in text_records(buffer.raw):
                print(f"record {number} payload={payload.hex()}", file=log, flush=True)
            gdi.DeleteObject(recorded)
        gdi.DeleteObject(font)


def fallback_surface(gdi, face, height, text, *, charset=1, weight=400, width=0, page=None, alignment=24):
    with reference_surface(SIZE, SIZE) as (_, dc, bits):
        ctypes.memset(bits, 255, SIZE * SIZE * 4)
        if page is not None:
            gdi.SetMapMode(dc, 8)
            gdi.SetWindowExtEx(dc, *page[0], None)
            gdi.SetViewportExtEx(dc, *page[1], None)
        font = gdi.font(face, height, width=width, weight=weight, charset=charset)
        gdi.SelectObject(dc, font)
        gdi.SetTextAlign(dc, alignment)
        gdi.SetBkMode(dc, 1)
        metrics = gdi.metrics(dc)
        selected = ctypes.create_unicode_buffer(64)
        gdi.GetTextFaceW(dc, 64, selected)
        gdi.ExtTextOutW(dc, 10, 80, 0, None, text, len(text), None)
        gdi.GdiFlush()
        pixels = surface(bits)
    gdi.DeleteObject(font)
    return pixels, metrics, selected.value


def draw_fallbacks(gdi):
    page = ((160, 160), (128, 128))
    settings = (
        {"height": -24},
        {"height": -31},
        {"height": -11},
        {"height": 24},
        {"height": 40},
        {"height": -24, "weight": 700},
        {"height": -24, "width": 14},
        {"height": -30, "page": page},
        {"height": -24, "alignment": 0},
        {"height": -24, "alignment": 8},
    )
    runs = (
        ("Pillow WMF Test", BEH * 2),
        ("Pillow WMF Test", "A" + BEH),
        ("Pillow WMF Reading", BEH * 2),
        ("Pillow WMF Reading", BEH + "1 A"),
        ("Pillow WMF UTF8", BEH * 2),
        (FACE, BEH + ONE + TWO),
        (FACE, BEH + "\xe9" + BEH),
        ("Tahoma", BEH * 2),
        ("Segoe UI Symbol", BEH * 2),
    )
    for face, text in runs:
        for setting in settings:
            options = {key: value for key, value in setting.items() if key != "height"}
            height = setting["height"]
            pixels, own, selected = fallback_surface(gdi, face, height, text, **options)
            _, other, _ = fallback_surface(gdi, FALLBACK, height, text, charset=ARABIC_CHARSET, **options)
            equal = []
            if set(text) == {BEH}:
                size = abs(height)
                for candidate in range(size // 2, 2 * size + 1):
                    signed = candidate if height > 0 else -candidate
                    drawn, _, _ = fallback_surface(gdi, FALLBACK, signed, text, charset=ARABIC_CHARSET, **options)
                    if drawn == pixels:
                        equal.append(signed)
            codes = ",".join(f"{ord(character):04X}" for character in text)
            print(
                f"fallback {face!r} selected={selected!r} {setting} codes={codes} own={own} other={other}"
                f" equal={equal} ink {ink(pixels)}",
                flush=True,
            )


def draw_controls(gdi):
    zwj, zwnj = "‍", "‌"
    for text in (
        zwj + BEH,
        BEH + " " + zwj + BEH,
        zwnj + BEH,
        BEH + "\t" + BEH,
        BEH + "\r\n" + BEH,
        BEH + "\x01" + BEH,
        BEH + "\x7f" + BEH,
        BEH + "\x85" + BEH,
        "َ" + BEH,
        "َ",
        BEH + "Aَ",
        BEH + "́",
        "،",
        BEH + "ﺑ" + BEH,
        BEH + "‏" + BEH,
        BEH + "\xad" + BEH,
    ):
        for options in (0, 0x80):
            for advances in ((), tuple(14 + index for index in range(len(text)))):
                with reference_surface(SIZE, SIZE) as (_, dc, bits):
                    ctypes.memset(bits, 255, SIZE * SIZE * 4)
                    font = gdi.font(FACE, -24)
                    gdi.SelectObject(dc, font)
                    gdi.SetTextAlign(dc, 24)
                    gdi.SetBkMode(dc, 1)
                    size, partial = gdi.extents(dc, text)
                    steps = (INTEGER * len(text))(*advances) if advances else None
                    gdi.ExtTextOutW(dc, 10, 64, options, None, text, len(text), steps)
                    gdi.GdiFlush()
                    codes = ",".join(f"{ord(character):04X}" for character in text)
                    print(
                        f"control codes={codes} options={options:#x} dx={bool(advances)} extent={size.cx}"
                        f" extents={partial} ink {ink(surface(bits))}",
                        flush=True,
                    )
                gdi.DeleteObject(font)


class OutlineTextMetric(ctypes.Structure):
    _fields_ = (
        ("size", wintypes.UINT),
        ("metric", TextMetric),
        ("filler", ctypes.c_ubyte),
        ("panose", ctypes.c_ubyte * 10),
        ("selection", wintypes.UINT),
        ("type", wintypes.UINT),
        ("rise", INTEGER),
        ("run", INTEGER),
        ("angle", INTEGER),
        ("em", wintypes.UINT),
        ("ascent", INTEGER),
        ("descent", INTEGER),
        ("gap", wintypes.UINT),
        ("cap", wintypes.UINT),
        ("x", wintypes.UINT),
        ("box", wintypes.RECT),
    )


# A face without Arabic, of a 1000 unit em, and the face Uniscribe falls back to.
UNREALIZED_FACE = "Pillow WMF Test"
UNREALIZED_SCALES = (0.002, 0.0025, 0.003, 0.0035, 0.004, 0.0045, 0.005, 0.0055, 0.006, 0.008, 0.01, 0.02)
UNREALIZED_RUNS = (
    (UNREALIZED_FACE, 1, "A", 0),
    (UNREALIZED_FACE, 1, BEH * 2, 0),
    (UNREALIZED_FACE, 1, "A" + BEH * 2, 0),
    (UNREALIZED_FACE, 1, BEH * 2 + "A", 0),
    # ETO_IGNORELANGUAGE: GDI draws the characters itself, in the face's own glyphs.
    (UNREALIZED_FACE, 1, "A" + BEH * 2, 0x1000),
    (FALLBACK, ARABIC_CHARSET, BEH * 2, 0),
)


def outline_metrics(gdi, dc):
    """The em and font box of the selected outline face; the structure's leading fields are read from the whole."""
    length = gdi.GetOutlineTextMetricsW(dc, 0, None)
    buffer = ctypes.create_string_buffer(max(length, ctypes.sizeof(OutlineTextMetric)))
    if not length or not gdi.GetOutlineTextMetricsW(dc, length, buffer):
        return None, None
    metric = OutlineTextMetric.from_buffer(buffer)
    box = metric.box
    return metric.em, (box.left, box.top, box.right, box.bottom)


def draw_unrealized(gdi):
    """Runs whose face is realized under a world transform where the face Uniscribe falls back to is not."""
    for face, charset in ((UNREALIZED_FACE, 1), (FALLBACK, ARABIC_CHARSET)):
        with reference_surface(SIZE, SIZE) as (_, dc, _):
            font = gdi.font(face, -24, charset=charset)
            gdi.SelectObject(dc, font)
            selected = ctypes.create_unicode_buffer(64)
            gdi.GetTextFaceW(dc, 64, selected)
            em, box = outline_metrics(gdi, dc)
            metrics = gdi.metrics(dc)
            print(f"face {face!r} charset={charset} selected={selected.value!r} em={em} box={box} metrics={metrics}")
        gdi.DeleteObject(font)
    for scale in UNREALIZED_SCALES:
        # Logical x = 0 lies at device x = 10; the opaque rectangle spans device x 10 to 110, y 20 to 60.
        world = (ctypes.c_float * 6)(scale, 0.0, 0.0, 1.0, 10.0, 0.0)
        rectangle = wintypes.RECT(0, 20, round(100 / scale), 60)
        for face, charset, text, options in UNREALIZED_RUNS:
            fields = []
            for update in (False, True):
                with reference_surface(SIZE, SIZE) as (_, dc, bits):
                    ctypes.memset(bits, 255, SIZE * SIZE * 4)
                    gdi.SetGraphicsMode(dc, 2)
                    check(gdi.SetWorldTransform(dc, ctypes.byref(world)), "SetWorldTransform")
                    font = gdi.font(face, -24, charset=charset)
                    gdi.SelectObject(dc, font)
                    gdi.SetTextAlign(dc, 24 | (1 if update else 0))
                    gdi.SetBkMode(dc, 1)
                    gdi.SetBkColor(dc, BACKGROUND)
                    gdi.MoveToEx(dc, 0, 50, None)
                    if update:
                        result = gdi.ExtTextOutW(dc, 0, 0, options, None, text, len(text), None)
                        point = wintypes.POINT()
                        gdi.GetCurrentPositionEx(dc, ctypes.byref(point))
                        fields.append(f"moved={result} position={point.x},{point.y}")
                        partial, size = (INTEGER * len(text))(), wintypes.SIZE()
                        measured = gdi.GetTextExtentExPointW(
                            dc, text, len(text), 0, None, ctypes.byref(partial), ctypes.byref(size)
                        )
                        fields.append(f"measured={measured} extent={size.cx},{size.cy} extents={list(partial)}")
                    else:
                        opaque = options | 2  # ETO_OPAQUE
                        result = gdi.ExtTextOutW(dc, 0, 50, opaque, ctypes.byref(rectangle), text, len(text), None)
                        gdi.GdiFlush()
                        pixels = surface(bits)
                        fields.append(f"drawn={result} opaque={pixels.count(1)} ink {ink(pixels)}")
                gdi.DeleteObject(font)
            codes = ",".join(f"{ord(character):04X}" for character in text)
            print(
                f"unrealized scale={scale} face={face!r} charset={charset} codes={codes} options={options:#x} "
                + " ".join(fields),
                flush=True,
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--unrealized", action="store_true")
    arguments = parser.parse_args()
    output = arguments.output
    output.mkdir(parents=True, exist_ok=True)
    print(f"Module versions: {module_versions(('gdi32full.dll', 'TextShaping.dll'))}", flush=True)
    gdi = Gdi()
    if arguments.unrealized:
        with private_fonts(FONTS):
            draw_unrealized(gdi)
        return
    with private_fonts(FONTS):
        # The surfaces are too long for the job log.
        with open(output / "cases.txt", "w", encoding="ascii", newline="\n") as log:
            draw_cases(gdi, log)
        draw_fallbacks(gdi)
        draw_controls(gdi)


if __name__ == "__main__":
    main()
