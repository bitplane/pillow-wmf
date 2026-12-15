"""Which faces place a scaled run without advances by device advances, and which through logical units.

Windows drew the 8 of a real file's "18", in Times New Roman at a height of
-384 in a 448 window shown at 128 pixels, at pen 60: the precise reference
point 4.5625 plus the device advance 55. A controlled face of the same em and
advances lands at 59, as the advance converted to 192 logical units and back
gives. This probe draws the same run in several faces and reports which pen
each run's 8 equals: it draws the 8 alone at both candidate pens, in images of
their own, and compares Windows' pixels with its own. It also reports what GDI
says about each face.

The faces: the system Times New Roman, unmodified; Liberation Serif, fetched
at run time from its pinned release; a renamed copy of it without shaping
tables or hinting ("Bare"), as its licence allows; the controlled digit face;
and Bare and the digit face with cmaps that map chosen character sets, built
on the runner. Only text is uploaded.
"""

import argparse
import ctypes
import hashlib
import os
import platform
import shutil
import struct
import tarfile
import tempfile
import urllib.request
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.ttLib.tables.ttProgram import Program
from windows_wmf_render import bind, check, reference_surface, render_wmf

from pillow_wmf import Recorder
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[1]
LIBERATION = "https://github.com/liberationfonts/liberation-fonts/files/7261482/liberation-fonts-ttf-2.1.5.tar.gz"
LIBERATION_SHA256 = "7191c669bf38899f73a2094ed00f7b800553364f90e2637010a69c0e268f25d0"
LIBERATION_SERIF = "liberation-fonts-ttf-2.1.5/LiberationSerif-Regular.ttf"
SIZE = (128, 128)
X, Y, HEIGHT = 16, 352, -384  # Device reference point (4.5625, 100.5625) at 2/7.
WHOLE = 60  # The pen whole device advances give; precise placement gives 59.
SHAPING = ("kern", "GSUB", "GPOS", "GDEF", "JSTF", "BASE", "morx", "DSIG")
HINTING = ("fpgm", "prep", "cvt ", "hdmx", "LTSH", "VDMX", "gasp")
FR_PRIVATE = 0x10
USER_FONTS = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"


class TextMetrics(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "ascent", "descent", "internal", "external")]
    _fields_ += [(name, wintypes.LONG) for name in ("average", "maximum", "weight", "overhang", "aspect_x", "aspect_y")]
    _fields_ += [(name, ctypes.c_wchar) for name in ("first", "last", "default", "break_char")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "struck", "pitch_family", "charset")]


class GlyphMetrics(ctypes.Structure):
    _fields_ = [
        ("width", wintypes.UINT),
        ("height", wintypes.UINT),
        ("origin", wintypes.POINT),
        ("advance_x", ctypes.c_short),
        ("advance_y", ctypes.c_short),
    ]


class LogFont(ctypes.Structure):
    _fields_ = [(name, wintypes.LONG) for name in ("height", "width", "escapement", "orientation", "weight")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("italic", "underline", "strikeout", "charset")]
    _fields_ += [(name, ctypes.c_ubyte) for name in ("out_precision", "clip_precision", "quality", "pitch")]
    _fields_ += [("face", ctypes.c_wchar * 32)]


GDI = ctypes.WinDLL("gdi32", use_last_error=True) if os.name == "nt" else None


def fetch_liberation_serif(directory):
    archive = directory / "liberation.tar.gz"
    with urllib.request.urlopen(LIBERATION, timeout=300) as response:  # noqa: S310 -- a fixed https URL
        archive.write_bytes(response.read())
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != LIBERATION_SHA256:
        raise RuntimeError(f"Unexpected Liberation archive: {digest}")
    target = directory / "LiberationSerif-Regular.ttf"
    with tarfile.open(archive) as bundle:
        target.write_bytes(bundle.extractfile(bundle.getmember(LIBERATION_SERIF)).read())
    archive.unlink()
    return target


def variants(source, directory):
    """Renamed copies of an OFL face: as it is, then without shaping tables, hinting, or both."""
    made = []
    for family, drop_shaping, drop_hinting in (
        ("Probe Face Copy", False, False),
        ("Probe Face Unshaped", True, False),
        ("Probe Face Unhinted", False, True),
        ("Probe Face Bare", True, True),
    ):
        with TTFont(source) as font:
            renamed(font, family)
            for tag in (SHAPING if drop_shaping else ()) + (HINTING if drop_hinting else ()):
                if tag in font:
                    del font[tag]
            if drop_hinting:
                for name in font.getGlyphOrder():
                    glyph = font["glyf"][name]
                    if hasattr(glyph, "program"):
                        glyph.program = Program()
                        glyph.program.fromBytecode(b"")
                font["head"].flags &= ~0x1C
            path = directory / f"{family.replace(' ', '-').lower()}.ttf"
            font.save(path)
        made.append((family, path))
    return made


def renamed(font, family):
    for record in font["name"].names:
        if record.nameID in (1, 3, 4, 16, 17, 21, 22):
            record.string = family
        elif record.nameID == 6:
            record.string = family.replace(" ", "")


# The characters Windows-1252 maps from its printable bytes.
CP1252 = {
    ord(bytes([byte]).decode("cp1252"))
    for byte in range(0x20, 0x100)
    if byte != 0x7F and byte not in (0x81, 0x8D, 0x8F, 0x90, 0x9D)
}
LATIN1 = set(range(0x20, 0x7F)) | set(range(0xA0, 0x100))
ASCII = set(range(0x20, 0x7F))


def mapped(font, characters, glyph):
    """Replace the font's cmap by Unicode subtables that map ``characters`` through ``glyph``."""
    from fontTools.ttLib import newTable  # noqa: PLC0415
    from fontTools.ttLib.tables._c_m_a_p import cmap_format_4  # noqa: PLC0415

    mapping = {code: glyph(code) for code in sorted(characters)}
    tables = []
    for platform_id, encoding in ((0, 3), (3, 1)):
        table = cmap_format_4(4)
        table.platformID, table.platEncID, table.language = platform_id, encoding, 0
        table.cmap = dict(mapping)
        tables.append(table)
    font["cmap"] = newTable("cmap")
    font["cmap"].tableVersion = 0
    font["cmap"].tables = tables


def crossings(digits, bare, directory):
    """Bare Liberation Serif and the digit face with cmaps that map chosen sets of characters.

    Bare maps space to r without one group of characters, or without one
    character other than the run's own, to find which characters a face must
    map to take whole advances. The digit face maps 1252's printable characters, every one
    but space and the 1 to its 8.
    """
    made = []

    def save(font, family):
        renamed(font, family)
        path = directory / f"{family.replace(' ', '-').lower()}.ttf"
        font.save(path)
        made.append((family, path))

    base = set(range(0x20, 0x73))  # Space to r: whole.
    groups = {
        "21-2F": range(0x21, 0x30),
        "3A-40": range(0x3A, 0x41),
        "41-5A": range(0x41, 0x5B),
        "5B-60": range(0x5B, 0x61),
        "Digits": set(range(0x30, 0x3A)) - {ord("1"), ord("8")},
    }
    faces = [(f"Probe R Without {name}", base - set(codes), None) for name, codes in groups.items()]
    # Each character below r on its own, but the run's 1 and 8.
    faces += [
        (f"Probe R Without {code:02X}", base - {code}, None) for code in sorted(base - {ord("1"), ord("8"), 0x72})
    ]
    for family, characters, shared in faces:
        if len(family) > 31:
            raise ValueError(f"Face name longer than a LOGFONT holds: {family}")
        with TTFont(bare) as font:
            best = font.getBestCmap()
            names = {code: "eight" if shared and code in shared else best[code] for code in characters if code in best}
            mapped(font, names, names.__getitem__)
            save(font, family)
    with TTFont(digits) as font:
        glyphs = {ord(" "): "space", ord("1"): "one"}
        mapped(font, CP1252, lambda code: glyphs.get(code, "eight"))
        save(font, "Probe Digits Map 1252")
    return made


@contextmanager
def loaded(path, mode, family, directory):
    """A face loaded for this process only, for every process, or installed for the user; none for the system face."""
    if mode == "system":
        yield
        return
    add = bind(GDI, "AddFontResourceExW", ctypes.c_int, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    remove = bind(GDI, "RemoveFontResourceExW", wintypes.BOOL, ctypes.c_wchar_p, wintypes.DWORD, ctypes.c_void_p)
    installed = None
    if mode == "user":
        import winreg  # noqa: PLC0415 -- Windows only

        fonts = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts"
        fonts.mkdir(parents=True, exist_ok=True)
        installed = fonts / f"probe-{path.name}"
        shutil.copyfile(path, installed)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, USER_FONTS) as key:
            winreg.SetValueEx(key, f"{family} (TrueType)", 0, winreg.REG_SZ, str(installed))
        path = installed
    flags = FR_PRIVATE if mode == "private" else 0
    check(add(str(path), flags, None), f"AddFontResourceExW({path}, {flags})")
    try:
        yield
    finally:
        check(remove(str(path), flags, None), "RemoveFontResourceExW")
        if installed is not None:
            import winreg  # noqa: PLC0415 -- Windows only

            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, USER_FONTS) as key:
                winreg.DeleteValue(key, f"{family} (TrueType)")
            installed.unlink(missing_ok=True)


def run_wmf(face, text, x, quality):
    recorder = Recorder()
    recorder.set_text_color(0)
    recorder.set_background_mode(1)
    recorder.set_text_alignment(24)
    recorder.set_mapper_flags(1)
    recorder.set_window_origin(0, 0)
    recorder.set_window_extent(448, 448)
    font = Font(
        height=HEIGHT,
        weight=400,
        out_precision=4,
        clip_precision=2,
        quality=quality,
        pitch_and_family=16,
        face_name=face.encode("latin-1").ljust(32, b"\0"),
    )
    recorder.select_object(recorder.create_font(font))
    recorder.ext_text_out(x, Y, text, options=0)
    return recorder.to_bytes()


def describe(face):
    """What GDI reports for the face, selected under the run's mapping."""
    with reference_surface(*SIZE) as (gdi, dc, _):
        ptr, integer = ctypes.c_void_p, ctypes.c_int
        create_font = bind(gdi, "CreateFontIndirectW", ptr, ctypes.POINTER(LogFont))
        select = bind(gdi, "SelectObject", ptr, ptr, ptr)
        delete = bind(gdi, "DeleteObject", wintypes.BOOL, ptr)
        text_face = bind(gdi, "GetTextFaceW", integer, ptr, integer, ctypes.c_wchar_p)
        language = bind(gdi, "GetFontLanguageInfo", wintypes.DWORD, ptr)
        window = bind(gdi, "SetWindowExtEx", wintypes.BOOL, ptr, integer, integer, ptr)
        mapper = bind(gdi, "SetMapperFlags", wintypes.DWORD, ptr, wintypes.DWORD)
        char_width = bind(gdi, "GetCharWidth32W", wintypes.BOOL, ptr, wintypes.UINT, wintypes.UINT, ptr)
        extent_ex = bind(
            gdi, "GetTextExtentExPointW", wintypes.BOOL, ptr, ctypes.c_wchar_p, integer, integer, ptr, ptr, ptr
        )
        glyph_metrics = bind(
            gdi, "GetGlyphOutlineW", wintypes.DWORD, ptr, wintypes.UINT, wintypes.UINT, ptr, wintypes.DWORD, ptr, ptr
        )
        kerning = bind(gdi, "GetKerningPairsW", wintypes.DWORD, ptr, wintypes.DWORD, ptr)
        metrics = bind(gdi, "GetTextMetricsW", wintypes.BOOL, ptr, ctypes.POINTER(TextMetrics))
        charset_info = bind(gdi, "GetTextCharsetInfo", integer, ptr, ptr, wintypes.DWORD)
        identity = ctypes.create_string_buffer(struct.pack("<HhHhHhHh", 0, 1, 0, 0, 0, 0, 0, 1))
        check(window(dc, 448, 448, None), "SetWindowExtEx")
        mapper(dc, 1)
        logfont = LogFont(HEIGHT, 0, 0, 0, 400, 0, 0, 0, 0, 4, 2, 3, 16, face)
        font = check(create_font(ctypes.byref(logfont)), "CreateFontIndirectW")
        previous = select(dc, font)
        try:
            selected = ctypes.create_unicode_buffer(64)
            text_face(dc, len(selected), selected)
            widths = []
            for character in "18":
                width = ctypes.c_int()
                check(char_width(dc, ord(character), ord(character), ctypes.byref(width)), "GetCharWidth32W")
                widths.append(width.value)
            prefixes, total = (ctypes.c_int * 2)(), wintypes.SIZE()
            check(extent_ex(dc, "18", 2, 0x7FFFFFFF, None, prefixes, ctypes.byref(total)), "GetTextExtentExPointW")
            advances, origins = [], []
            for character in "18":
                glyph = GlyphMetrics()
                if glyph_metrics(dc, ord(character), 0, ctypes.byref(glyph), 0, None, identity) == 0xFFFFFFFF:
                    raise OSError("GetGlyphOutlineW failed")
                advances.append(glyph.advance_x)
                origins.append(glyph.origin.x)
            value = TextMetrics()
            check(metrics(dc, ctypes.byref(value)), "GetTextMetricsW")
            signature = (wintypes.DWORD * 6)()
            info_charset = charset_info(dc, signature, 0)
            characters = [f"U+{ord(getattr(value, name)):04X}" for name in ("first", "last", "default", "break_char")]
            return (
                f"selected={selected.value!r} language_info=0x{language(dc):08x} kerning_pairs={kerning(dc, 0, None)} "
                f"first_last_default_break={characters} pitch_family=0x{value.pitch_family:02x} charset={value.charset} "
                f"charset_info={info_charset} signature={[f'{word:08x}' for word in signature]} "
                f"char_widths={widths} logical_prefixes={list(prefixes)} "
                f"device_advances={advances} black_box_origins={origins}"
            )
        finally:
            select(dc, previous)
            delete(font)


def ink_columns(image):
    """The first and last columns with any non-white pixel."""
    columns = [
        x for x in range(image.width) if any(image.getpixel((x, y)) != (255, 255, 255) for y in range(image.height))
    ]
    return (columns[0], columns[-1]) if columns else None


def placement(face, quality, whole=WHOLE):
    """The pen of the run's 8: where Windows' own lone 8, drawn at pen ``whole``, matches the run's pixels exactly.

    Each shift of the lone 8 is tried, and only the columns of its ink are
    compared, so the 1's ink elsewhere does not matter. None if no shift matches.
    """
    run = render_wmf(run_wmf(face, b"18", X, quality), *SIZE).convert("RGB")
    alone = render_wmf(run_wmf(face, b"8", whole * 7 // 2, quality), *SIZE).convert("RGB")
    ink = ink_columns(alone)
    if ink is None:
        return [], None
    first, last = ink
    matches = []
    for shift in range(-8, 9):
        if first + shift < 0 or last + shift >= SIZE[0]:
            continue
        if all(
            run.getpixel((x + shift, y)) == alone.getpixel((x, y))
            for x in range(first, last + 1)
            for y in range(SIZE[1])
        ):
            matches.append(whole + shift)
    return matches, (first, last)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    print(f"Windows: {platform.platform()}", flush=True)
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        serif = fetch_liberation_serif(directory)
        digits = ROOT / "test/fonts/digits.ttf"
        copies = dict(variants(serif, directory))
        # (label, family, path, how it is loaded)
        entries = [
            ("system Times New Roman", "Times New Roman", None, "system"),
            ("Liberation Serif, private", "Liberation Serif", serif, "private"),
            ("Probe Face Bare, private", "Probe Face Bare", copies["Probe Face Bare"], "private"),
            ("Pillow WMF Digits, private", "Pillow WMF Digits", digits, "private"),
        ]
        entries += [
            (f"{family}, private", family, path, "private")
            for family, path in crossings(digits, copies["Probe Face Bare"], directory)
        ]
        for label, family, path, mode in entries:
            # Without its 1 the run starts with the face's .notdef, which advances 85 pixels, and the 8 follows it.
            whole = 90 if family.endswith("No One") else WHOLE
            try:
                with loaded(path, mode, family, directory):
                    print(f"[{label}] {describe(family)}", flush=True)
                    # NONANTIALIASED_QUALITY, and the file's DEFAULT_QUALITY but for the many one-character faces.
                    for quality in (3,) if family.startswith("Probe R Without ") and len(family) == 18 else (3, 0):
                        pens, ink = placement(family, quality, whole)
                        verdict = "precise" if pens == [whole - 1] else "whole" if pens == [whole] else f"pens {pens}"
                        print(
                            f"  quality {quality}: 8 at {verdict} (lone 8 at pen {whole} inks columns {ink})",
                            flush=True,
                        )
            except Exception as error:  # noqa: BLE001 -- one face's failure must not stop the others
                print(f"[{label}] failed: {type(error).__name__}: {error}", flush=True)


if __name__ == "__main__":
    main()
