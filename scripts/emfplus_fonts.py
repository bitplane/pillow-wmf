"""Fonts for GDI+, which takes the fonts in a metafile from DirectWrite's system collection alone.

DirectWrite fills that collection from the font lists in the registry, the
machine's and the user's. ``AddFontResourceEx``, which serves GDI here, does not
reach it, and neither does a private collection of GDI+. ``installed_fonts``
therefore adds the fonts to the user's list, as values that name the files
where they are. It copies nothing and needs no rights, and the values are gone
afterwards.

Windows watches that list. GDI too finds the fonts a moment after they are
listed, in every process of the user, and for a moment after they are taken out.
So GDI's own references must not be drawn meanwhile, and the end of
``installed_fonts`` waits until GDI has lost the fonts again.

GDI+ replaces a family that it does not find without a word. ``installed_fonts``
compares the file behind each family with the one intended, and
``metafile_families`` tells which families a metafile needs.
"""

import ctypes
import os
import time
from contextlib import contextmanager, suppress
from ctypes import wintypes
from pathlib import Path
from uuid import UUID

import windows_wmf_render as native

from pillow_wmf import emf
from pillow_wmf.binary import FormatError
from pillow_wmf.emfplus import ObjectAssembler, payloads
from pillow_wmf.emfplus.images import MetafileImage
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.system import Object
from pillow_wmf.font_family import FontNames
from pillow_wmf.font_variations import named_styles

KEY = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
FOLDER = Path(__file__).resolve().parents[1] / "test/fonts"
# Those whose families the EMF+ string fixtures name.
STRING_FONTS = [
    FOLDER / name
    for name in (
        "kerning.ttf",
        "bidi.ttf",
        "hebrew.ttf",
        "arabic.ttf",
        "arabic-marks.ttf",
        "arabic-numbers.ttf",
        "legacy-arabic.ttf",
        "marks.ttf",
        "plain-marks.ttf",
        "upright.ttf",
        "upright-positions.ttf",
        "upright-anchors.ttf",
        "upright-joins.ttf",
        "upright-vert.ttf",
        "upright-vert-gsub.ttf",
        "upright-vert-gdef.ttf",
        "upright-vert-gpos.ttf",
        "upright-vert-kern.ttf",
        "upright-vrt2-gsub.ttf",
        "upright-vrt2.ttf",
        "upright-vert-vrt2.ttf",
        "upright-vert-vrt2-gpos.ttf",
        "upright-vert-kana.ttf",
        "upright-vert-dflt.ttf",
        "upright-vert-first.ttf",
        "upright-vrt2-first.ttf",
        "upright-vert-ccmp-first.ttf",
        "upright-vert-ccmp-last.ttf",
        "upright-vert-unused.ttf",
        "upright-vert-mark-class.ttf",
        "upright-vert-split.ttf",
        "upright-mark-heights.ttf",
        "upright-widths.ttf",
        "dbcs.ttf",
        "fallback.ttf",
        "state.ttf",
        "symbols.ttf",
        "controls.ttf",
        "turned-arabic.ttf",
        "turned-deletion.ttf",
        "turned-alternate.ttf",
        "deletion.ttf",
        "deletions.ttf",
        "specials.ttf",
        "gaps.ttf",
        "spaced-inked.ttf",
        "hangul.ttf",
        "syriac.ttf",
        "syriac-arabic.ttf",
        "nko.ttf",
        "universal.ttf",
        "khmer-myanmar.ttf",
        "conjuncts.ttf",
        "clusters.ttf",
        "whole-clusters.ttf",
        "khmer-without-gdef.ttf",
        "khmer-with-gdef.ttf",
        "syllabics.ttf",
        "thaana.ttf",
        "plain-thaana.ttf",
        "astral.ttf",
        "thai.ttf",
        "plain-thai.ttf",
        "lao.ttf",
        "devanagari.ttf",
        "indic.ttf",
        "indic-more.ttf",
        "plain-scripts.ttf",
        "old-devanagari.ttf",
        "hyphens.ttf",
        "hyphens-large.ttf",
        "hyphens-dash.ttf",
        "hyphens-notdef.ttf",
        "returns.ttf",
        "indic-positions.ttf",
        "indic-alternates.ttf",
        "indic-signs.ttf",
        "indic-widths.ttf",
        "hangul-more.ttf",
        "upright-cff.otf",
        "upright-plain-cff.otf",
        "styles.ttf",
        "styles.otf",
        "bends.ttf",
        "bends.otf",
        "weight-500.ttf",
        "weight-600.otf",
        "weight-700.ttf",
        "weight-flag-os2.ttf",
        "weight-flag-head.ttf",
        "weights.ttf",
        "weights.otf",
        "italics.ttf",
        "group-light.ttf",
        "group-regular.ttf",
        "group-semibold.ttf",
        "group-bold.ttf",
        "pair-light.otf",
        "pair-regular.otf",
        "slope-regular.ttf",
        "slope-oblique.ttf",
        "slope-bold-italic.ttf",
        "words-regular.ttf",
        "words-oblique.ttf",
        "words-black.ttf",
        "near-regular.ttf",
        "near-medium.ttf",
        "width-regular.ttf",
        "width-condensed.ttf",
        "lean-regular.ttf",
        "lean-italic.ttf",
        "both-regular.ttf",
        "both-bold-oblique.ttf",
        "tilt-regular.ttf",
        "tilt-italic.ttf",
        "tilt-semibold-italic.ttf",
        "made-regular.ttf",
        "made-oblique.ttf",
        "made-bold-italic.ttf",
        "fine-regular.ttf",
        "fine-oblique.ttf",
        "fine-bold-italic.ttf",
        "layout-rounded.ttf",
        "bars.otf",
        "cff.otf",
        "cff-stems.otf",
        "cff-halves.otf",
        "direction-curves.otf",
        "letters.otf",
        "hinted.otf",
        "strokes.otf",
        "forced.otf",
        "across.ttf",
        "vertical-large-box.otf",
    )
]
LINK_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\FontLink\SystemLink"
PREFIX = "Pillow WMF reference: "
IID_FACTORY = "b859ee5a-d838-4b5b-a2e8-1adc7d93db48"
IID_LOCAL_LOADER = "b2d9f3ec-c9fe-4a11-a2ec-d86208f7c0a2"
PATIENCE = 10  # Seconds to wait for GDI.
LISTING_PATIENCE = 60  # Seconds to wait for DirectWrite.


def metafile_families(source: bytes) -> set[str]:
    """The families of all EMF+ font objects in an EMF and the pictures in it. A file that is none has no families."""
    families, assembler = set(), ObjectAssembler()
    try:
        metafile = emf.Metafile.from_bytes(source)
    except FormatError:
        return families
    for _, payload in payloads(metafile):
        for part in payload.records:
            record = assembler.add(part)
            drawn = record.decode() if isinstance(record, Object) else None
            if isinstance(drawn, Font):
                families.add(drawn.family)
            elif isinstance(drawn, MetafileImage):
                families |= metafile_families(drawn.data)
    return families


def font_family(path: Path) -> str:
    """The family that a font file names, which is its name for GDI+."""
    from fontTools.ttLib import TTFont

    with TTFont(path, lazy=True) as font:
        return font["name"].getDebugName(1)


def font_families(path: Path) -> set[str]:
    """That family and those that its named styles have, if it is a variable font."""
    from fontTools.ttLib import TTFont

    with TTFont(path, lazy=True) as font:
        family = font["name"].getBestFamilyName()
        return {font_family(path), *(style.family(family) for style in named_styles(font))}


def common_family(path: Path) -> str:
    """The family that DirectWrite lists a font file in, which its files say they make."""
    from fontTools.ttLib import TTFont

    with TTFont(path, lazy=True) as font:
        return FontNames.read(font).member().family


def fonts_for(sources, paths) -> list[Path]:
    """Those of the font files, rasters left out, whose families some EMF of ``sources`` names.

    With them come the other files of their families, which count when Windows looks for a bold or italic one.
    """
    needed = set().union(*map(metafile_families, sources))
    paths = [path for path in paths if path.suffix.lower() != ".fon"]
    together = {common_family(path) for path in paths if font_families(path) & needed}
    return [path for path in paths if common_family(path) in together]


class Com:
    """An interface pointer whose methods are called by their place in the table, and released at the end."""

    def __init__(self, pointer):
        self.pointer = pointer

    def method(self, index, result, *types):
        table = ctypes.cast(self.pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *types)(table[index])

    def call(self, index, *args, types):
        """A method that returns an HRESULT, of which a failure raises OSError."""
        self.method(index, ctypes.HRESULT, *types)(self.pointer, *args)

    def get(self, index, *args, types=()):
        """The interface that a method returns through its last parameter."""
        result = ctypes.c_void_p()
        self.call(index, *args, ctypes.byref(result), types=(*types, ctypes.POINTER(ctypes.c_void_p)))
        return Com(result)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.method(2, wintypes.ULONG)(self.pointer)  # Release


class DirectWrite(Com):
    """The factory that all of the process shares, GDI+ included, and the system collection it holds."""

    def __init__(self):
        create = ctypes.WinDLL("dwrite").DWriteCreateFactory
        create.restype = ctypes.HRESULT
        create.argtypes = ctypes.c_int, ctypes.c_char_p, ctypes.POINTER(ctypes.c_void_p)
        pointer = ctypes.c_void_p()
        create(0, UUID(IID_FACTORY).bytes_le, ctypes.byref(pointer))
        super().__init__(pointer)

    def collection(self):
        """The system collection, after a look at the registry for changes. GDI+ itself does not look."""
        result = ctypes.c_void_p()
        self.call(3, ctypes.byref(result), True, types=(ctypes.POINTER(ctypes.c_void_p), wintypes.BOOL))
        return Com(result)

    def font_files(self, family: str) -> list[Path]:
        """The files of a family's fonts, of which there are none if it is not installed."""
        with self.collection() as collection:
            index, exists = wintypes.UINT(), wintypes.BOOL()
            types = ctypes.c_wchar_p, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.BOOL)
            collection.call(5, family, ctypes.byref(index), ctypes.byref(exists), types=types)  # FindFamilyName
            if not exists:
                return []
            with collection.get(4, index, types=(wintypes.UINT,)) as found:  # GetFontFamily
                count = found.method(4, wintypes.UINT)(found.pointer)  # GetFontCount
                return list(dict.fromkeys(self._file(found, number) for number in range(count)))

    def _file(self, family, number: int) -> Path:
        with (
            family.get(5, number, types=(wintypes.UINT,)) as font,  # GetFont
            font.get(13) as face,  # CreateFontFace
        ):
            count = wintypes.UINT(1)
            with face.get(4, ctypes.byref(count), types=(ctypes.POINTER(wintypes.UINT),)) as file:  # GetFiles
                return self._path(file)

    @staticmethod
    def _path(file) -> Path:
        key, size = ctypes.c_void_p(), wintypes.UINT()
        file.call(
            3,  # GetReferenceKey
            ctypes.byref(key),
            ctypes.byref(size),
            types=(ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.UINT)),
        )
        with file.get(4) as loader, loader.get(0, UUID(IID_LOCAL_LOADER).bytes_le, types=(ctypes.c_char_p,)) as local:
            text = ctypes.create_unicode_buffer(1024)
            # GetFilePathFromKey
            local.call(
                5, key, size, text, len(text), types=(ctypes.c_void_p, wintypes.UINT, ctypes.c_wchar_p, wintypes.UINT)
            )
        return Path(text.value)


def gdi_fonts(family):
    """How many fonts GDI lists for a family, one for each charset of a face, without any substitute."""

    class LogFont(ctypes.Structure):
        _fields_ = [("numbers", wintypes.LONG * 5), ("bytes", ctypes.c_byte * 8), ("face", ctypes.c_wchar * 32)]

    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    callback = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.POINTER(LogFont), native.HANDLE, wintypes.DWORD, wintypes.LPARAM)
    names = []

    def add(font, _metrics, _kind, _data):
        names.append(font[0].face)
        return 1

    enumerate_fonts = native.bind(
        gdi, "EnumFontFamiliesExW", ctypes.c_int, native.HANDLE, ctypes.POINTER(LogFont), callback, wintypes.LPARAM,
        wintypes.DWORD,
    )  # fmt: skip
    request = LogFont()
    request.bytes[3], request.face = 1, family  # DEFAULT_CHARSET
    with native.reference_surface(1, 1) as (_, dc, _bits):
        enumerate_fonts(dc, ctypes.byref(request), callback(add), 0, 0)
    return names.count(family)


def wait_for_gdi(before: dict[str, int]) -> None:
    """Return once GDI lists no more fonts for these families than before, or say so if it keeps them."""
    end = time.monotonic() + PATIENCE
    while left := [family for family, count in before.items() if gdi_fonts(family) > count]:
        if time.monotonic() > end:
            print(f"GDI still lists {left} {PATIENCE} seconds after they were taken out")
            return
        time.sleep(0.1)


def _forget(key):
    """Delete the values of this module, also those that an earlier process left."""
    import winreg

    names = []
    while True:
        try:
            names.append(winreg.EnumValue(key, len(names))[0])
        except OSError:
            break
    for name in names:
        if name.startswith(PREFIX):
            winreg.DeleteValue(key, name)


def wrong_files(paths, write) -> dict[str, list[Path]]:
    """The font files that DirectWrite does not list in their families, with what it has there."""
    listed = {path: write.font_files(common_family(path)) for path in paths}
    return {
        path.name: files
        for path, files in listed.items()
        if path.read_bytes() not in (file.read_bytes() for file in files)
    }


def wait_for_directwrite(paths, write) -> None:
    """Return once DirectWrite lists all font files in their families. It raises RuntimeError if it does not in time."""
    end = time.monotonic() + LISTING_PATIENCE
    while wrong := wrong_files(paths, write):
        if time.monotonic() > end:
            raise RuntimeError(f"DirectWrite does not find these fonts where they are: {wrong}")
        time.sleep(0.5)


@contextmanager
def installed_fonts(paths):
    """Let GDI+ find fonts by name in this process, and give the families it finds in the files intended.

    It must be entered before the first use of GDI+, which reads the collection
    once. Any file that is missing, or has another in its place, is an error.
    """
    if os.name != "nt":
        raise RuntimeError("Fonts for GDI+ need Windows")
    import winreg

    paths = [path.resolve() for path in paths]
    before = {family: gdi_fonts(family) for family in map(font_family, paths)}
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_ALL_ACCESS) as key:
        _forget(key)
        try:
            for number, path in enumerate(paths):
                # The number keeps files of the same name apart, as one value would replace the other.
                winreg.SetValueEx(key, f"{PREFIX}{number} {path.name} (TrueType)", 0, winreg.REG_SZ, str(path))
            # While this factory lives, GDI+ gets the same one with the same collection.
            with DirectWrite() as write:
                wait_for_directwrite(paths, write)
                yield frozenset().union(*map(font_families, paths))
        finally:
            _forget(key)
            wait_for_gdi(before)


@contextmanager
def system_links(links):
    """Link families as Windows' registry key ``FontLink\\SystemLink`` does, while the context lasts.

    ``links`` maps a family to the files and families that it links to, in order.
    GDI+ reads them at its first font fallback in a process, from the machine's
    key, so this needs the rights of an administrator. The linked families must
    be installed too. Nothing is done without links.
    """
    if not links:
        yield
        return
    if os.name != "nt":
        raise RuntimeError("Font links for GDI+ need Windows")
    import winreg

    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, LINK_KEY, 0, winreg.KEY_ALL_ACCESS) as key:
        try:
            for family, targets in links.items():
                value = [f"{name},{target}" for name, target in targets]
                winreg.SetValueEx(key, family, 0, winreg.REG_MULTI_SZ, value)
            yield
        finally:
            for family in links:
                with suppress(FileNotFoundError):
                    winreg.DeleteValue(key, family)


def linked_fonts(paths, needed, links) -> tuple[dict, list[Path]]:
    """The links of the families of some font files, and the files of the families that they link to."""
    families = {font_family(path) for path in needed}
    chosen = {family: targets for family, targets in links.items() if family in families}
    names = {name for targets in chosen.values() for name, _ in targets}
    return chosen, [path for path in paths if path.name in names and path not in needed]


def required_families(source: bytes, available) -> list[str]:
    """The families of a metafile, or an error if one is not installed for it, as GDI+ would substitute it."""
    families = metafile_families(source)
    if missing := families - set(available):
        raise RuntimeError(f"GDI+ would draw text in other fonts than {sorted(missing)}")
    return sorted(families)
