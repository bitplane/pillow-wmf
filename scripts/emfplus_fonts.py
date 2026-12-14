"""Fonts for GDI+, which takes the fonts in a metafile from DirectWrite's system collection alone.

DirectWrite fills that collection from the font lists in the registry, the
machine's and the user's. ``AddFontResourceEx``, which serves GDI here, does not
reach it, and neither does a private collection of GDI+. ``installed_fonts``
therefore adds the fonts to the user's list, as values that name the files
where they are. It copies nothing, needs no rights, and GDI does not notice, as
it reads the list only at logon. The values are gone afterwards.

GDI+ replaces a family that it does not find without a word. ``installed_fonts``
compares the file behind each family with the one intended, and
``metafile_families`` tells which families a metafile needs.
"""

import ctypes
import os
from contextlib import contextmanager
from ctypes import wintypes
from pathlib import Path
from uuid import UUID

from pillow_wmf import emf
from pillow_wmf.binary import FormatError
from pillow_wmf.emfplus import ObjectAssembler, payloads
from pillow_wmf.emfplus.objects import Font
from pillow_wmf.emfplus.system import Object

KEY = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
PREFIX = "Pillow WMF reference: "
IID_FACTORY = "b859ee5a-d838-4b5b-a2e8-1adc7d93db48"
IID_LOCAL_LOADER = "b2d9f3ec-c9fe-4a11-a2ec-d86208f7c0a2"
REGULAR, NORMAL_WIDTH, UPRIGHT = 400, 5, 0


def metafile_families(source: bytes) -> set[str]:
    """The families of all EMF+ font objects in an EMF. A file that is none has no families."""
    families, assembler = set(), ObjectAssembler()
    try:
        metafile = emf.Metafile.from_bytes(source)
    except FormatError:
        return families
    for _, payload in payloads(metafile):
        for part in payload.records:
            record = assembler.add(part)
            if isinstance(record, Object) and isinstance(font := record.decode(), Font):
                families.add(font.family)
    return families


def font_family(path: Path) -> str:
    """The family that a font file names, which is its name for GDI+."""
    from fontTools.ttLib import TTFont

    with TTFont(path, lazy=True) as font:
        return font["name"].getDebugName(1)


def fonts_for(sources, paths) -> list[Path]:
    """Those of the font files, rasters left out, whose families some EMF of ``sources`` names."""
    needed = set().union(*map(metafile_families, sources))
    return [path for path in paths if path.suffix.lower() != ".fon" and font_family(path) in needed]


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

    def font_file(self, family: str) -> Path | None:
        """The file of a family's regular face, or None for a family that is not installed."""
        with self.collection() as collection:
            index, exists = wintypes.UINT(), wintypes.BOOL()
            types = ctypes.c_wchar_p, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.BOOL)
            collection.call(5, family, ctypes.byref(index), ctypes.byref(exists), types=types)  # FindFamilyName
            if not exists:
                return None
            with (
                collection.get(4, index, types=(wintypes.UINT,)) as found,  # GetFontFamily
                found.get(7, REGULAR, NORMAL_WIDTH, UPRIGHT, types=(ctypes.c_int,) * 3) as font,  # GetFirstMatchingFont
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


def wrong_files(families: dict[str, Path], write) -> dict[str, Path | None]:
    """The families that DirectWrite does not take from the file intended, with what it takes instead."""
    found = {family: write.font_file(family) for family in families}
    return {
        family: path
        for family, path in found.items()
        if path is None or path.read_bytes() != families[family].read_bytes()
    }


@contextmanager
def installed_fonts(paths):
    """Let GDI+ find fonts by name in this process, and give the families it finds in the files intended.

    It must be entered before the first use of GDI+, which reads the collection
    once. Any family that is missing or comes from another file is an error.
    """
    if os.name != "nt":
        raise RuntimeError("Fonts for GDI+ need Windows")
    import winreg

    families = {font_family(path): path.resolve() for path in paths}
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_ALL_ACCESS) as key:
        _forget(key)
        try:
            for family, path in families.items():
                winreg.SetValueEx(key, f"{PREFIX}{family} (TrueType)", 0, winreg.REG_SZ, str(path))
            # While this factory lives, GDI+ gets the same one with the same collection.
            with DirectWrite() as write:
                if wrong := wrong_files(families, write):
                    raise RuntimeError(f"DirectWrite does not find these fonts where they are: {wrong}")
                yield frozenset(families)
        finally:
            _forget(key)


def required_families(source: bytes, available) -> list[str]:
    """The families of a metafile, or an error if one is not installed for it, as GDI+ would substitute it."""
    families = metafile_families(source)
    if missing := families - set(available):
        raise RuntimeError(f"GDI+ would draw text in other fonts than {sorted(missing)}")
    return sorted(families)
