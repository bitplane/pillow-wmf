"""Opt-in host font discovery, separate from controlled-font rendering."""

import ntpath
import os
import re
import subprocess
import sys
import unicodedata
from array import array
from bisect import bisect_right
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import suppress
from copy import copy
from dataclasses import dataclass, field, replace
from functools import cached_property, lru_cache
from io import BytesIO
from itertools import takewhile
from math import inf
from pathlib import Path
from weakref import WeakValueDictionary

from fontTools.ttLib.sfnt import readTTCHeader

from .binary import FormatError
from .bitmap_font import BitmapFontFace, font_characters, font_codepage
from .dbcs import DecodedText
from .font import FontFace, StyledFace
from .font_family import SEPARATOR, FontNames, Member, family_name, pitch_and_family
from .font_requests import OUTLINE_PRECISIONS
from .font_tables import (
    ListedFont,
    NumberedFont,
    character_ranges,
    font_number,
    has_symbol_map,
    post_header,
    reading_font,
)
from .font_variations import NamedStyle, named_styles
from .font_weight import (
    font_bold_from,
    mapper_slant_cost,
    mapper_weight_cost,
    simulates_bold,
    usual_place,
    weight_cost,
)
from .gdi import UnsupportedOperation
from .numeric import Linear, Number, Scale
from .objects import FontRequest, FormatFont
from .text import (
    FontCollection,
    FontRun,
    Relations,
    TextFace,
    class_cost,
    found_by,
    goes_by,
    hinted_category,
    hints,
    keeps_family,
    of_family,
    other_names,
    symbol_substitute,
)
from .text_encoding import decode_codepage, private_use

# Windows raster font modules and bare raster fonts.
RASTER_SUFFIXES = {".fon", ".fnt"}
FONT_SUFFIXES = {".ttf", ".ttc", ".otf", ".otc", *RASTER_SUFFIXES}


def _in_order(paths: Iterable[Path]) -> list[Path]:
    """The paths as they sort themselves, but each is split only once."""
    return sorted(paths, key=lambda path: os.path.normcase(path).split(os.sep))


def _squeezed(name: str) -> str:
    """A name as Fontconfig compares it. Of a font's names that differ in blanks alone it gives only one."""
    return "".join(name.split()).casefold()


class FontFiles:
    """Files of fonts, with the families in them where Fontconfig says so, which leaves most of them unread."""

    def __init__(self, files: Iterable[Path | str]):
        self._files = tuple(files)
        self._said = False
        # By the full names of fonts too.
        self._families: dict[str, list[str]] = {}
        self._beginnings: dict[str, set[str]] = {}
        self._unsaid: set[str] = set()

    @classmethod
    def listed(cls, listing: bytes) -> "FontFiles":
        """The files that ``fc-list`` gives in ``LISTING``, with a row for each font or style."""
        rows = [row.split(b"\x1f") for row in listing.split(b"\x1e") if row]
        # File names are bytes; decode as the OS does, never as UTF-8 text.
        files = cls(dict.fromkeys(os.fsdecode(name) for name, *_ in rows if name))
        for name, variable, *families in rows:
            path = os.fsdecode(name)
            # LOGFONT has room for 31 characters of a name.
            whole = [family.decode(errors="replace") for family in families]
            families = [*filter(None, dict.fromkeys(_squeezed(name) for each in whole for name in (each, each[:31])))]
            if not families or os.path.splitext(path)[1].lower() in RASTER_SUFFIXES:
                files._unsaid.add(path)
            for family in families:
                files._families.setdefault(family, []).append(path)
                if variable != b"False":
                    files._beginnings.setdefault(family, set()).add(path)
        files._said = True
        return files

    @cached_property
    def paths(self) -> tuple[Path, ...]:
        return tuple(_in_order({Path(path) for path in self._files}))

    def named(self, family: str) -> tuple[Path, ...] | None:
        """The files that can have a family or a font of a name, or None if any can. The named styles of a variable font
        add to its name."""
        if not self._tells(family):
            return None
        name = _squeezed(family)
        found = self._unsaid.union(self._families.get(name, ()))
        found.update(*(paths for beginning, paths in self._beginnings.items() if name.startswith(beginning)))
        return tuple(_in_order(map(Path, found)))

    def beginning(self, word: str) -> tuple[Path, ...] | None:
        """The files that can have families whose names begin with a word, or None if any can."""
        if not self._tells(word):
            return None
        word = _squeezed(word)
        found = self._unsaid.union(*(paths for family, paths in self._families.items() if family.startswith(word)))
        return tuple(_in_order(map(Path, found)))

    def _tells(self, name: str) -> bool:
        # Fontconfig may read other letters differently, by the encodings that it knows.
        return self._said and name.isascii()


# With the elements named, Fontconfig leaves out the rest of each font, which takes it longer than these.
NAMED = "%{[]family{\x1f%{family}}}%{[]fullname{\x1f%{fullname}}}"
LISTING = "fc-list", f"--format=%{{file}}\x1f%{{variable}}{NAMED}\x1e", ":", "file", "family", "fullname", "variable"

REGISTERED_FONTS = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\Fonts"
# Windows's kinds of drives for removable and fixed disks, CDs and RAM disks, without unknown ones and servers.
LOCAL_DRIVES = {2, 3, 5, 6}


def font_files() -> FontFiles:
    """The host's fonts, by Fontconfig or in the folders that its system keeps them in.

    Windows and macOS have font services of their own. A Fontconfig there belongs to some other program and may know
    that program's fonts alone. Windows would also look for ``fc-list`` in the current folder, among a user's files.
    """
    if sys.platform not in ("win32", "darwin"):
        try:
            result = subprocess.run(LISTING, capture_output=True, check=True, timeout=10)
            if result.stdout:
                return FontFiles.listed(result.stdout)
        except (OSError, subprocess.SubprocessError):
            pass
    paths = [path for root in _font_folders() for path in _fonts_below(root)]
    if sys.platform == "win32":
        paths += _registered_fonts()
    return FontFiles(paths)


def _font_folders() -> list[Path]:
    try:
        home = Path.home()
    except RuntimeError:
        home = None  # A service's user may have none.
    if sys.platform == "win32":
        folders = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
        if local := os.environ.get("LOCALAPPDATA"):
            folders.append(Path(local) / "Microsoft/Windows/Fonts")
    elif sys.platform == "darwin":
        folders = [Path("/System/Library/Fonts"), Path("/Library/Fonts")]
        if home:
            folders.append(home / "Library/Fonts")
    else:
        folders = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts")]
        if home:
            folders.append(home / ".fonts")
        if data := os.environ.get("XDG_DATA_HOME") or home and home / ".local/share":
            folders.append(Path(data) / "fonts")
    return folders


def _fonts_below(root: Path) -> Iterator[str]:
    """The font files in a folder and those in it. One that is absent or cannot be read counts as empty."""
    for folder, _, names in os.walk(root):
        yield from (os.path.join(folder, name) for name in names if os.path.splitext(name)[1].lower() in FONT_SUFFIXES)


def _registered_fonts() -> Iterator[str]:
    """The font files that Windows's registry has by their full paths, as fonts can be installed where they are.

    Those on a server are left out, whether it is there by its name or as the letter of a drive: one that is gone would
    hold up the first text. Fonts without a path are in the font folders.
    """
    import winreg
    from ctypes import windll

    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        with suppress(OSError), winreg.OpenKey(hive, REGISTERED_FONTS) as key:
            for index in range(winreg.QueryInfoKey(key)[1]):
                path = winreg.EnumValue(key, index)[1]
                if not isinstance(path, str) or not re.match(r"[A-Za-z]:[\\/]", path):
                    continue
                font = ntpath.splitext(path)[1].lower() in FONT_SUFFIXES
                if font and windll.kernel32.GetDriveTypeW(path[:2] + "\\") in LOCAL_DRIVES:
                    yield path


class Coverage:
    """Immutable set of codepoints, stored as sorted half-open ranges.

    Host inventories can hold millions of mapped codepoints; contiguous
    blocks keep the shared catalogue small. Membership is a bisection.
    """

    __slots__ = ("_bounds", "_hash")

    def __init__(self, codepoints=()):
        bounds = []
        previous = -2
        for codepoint in sorted(set(codepoints)):
            if codepoint != previous + 1:
                bounds += (previous + 1, codepoint)
            previous = codepoint
        # Drop the placeholder end before the first range; close the last.
        self._bounds = array("I", bounds[1:] + [previous + 1] if bounds else ())
        self._hash = None

    @classmethod
    def of_ranges(cls, ranges):
        """The codepoints in half-open ranges, which may overlap and be empty."""
        coverage = cls()
        for start, end in sorted(ranges):
            if start >= end:
                continue
            if coverage._bounds and start <= coverage._bounds[-1]:
                coverage._bounds[-1] = max(coverage._bounds[-1], end)
            else:
                coverage._bounds.extend((start, end))
        return coverage

    def __contains__(self, codepoint):
        return bisect_right(self._bounds, codepoint) % 2 == 1

    def __iter__(self):
        for start, end in zip(self._bounds[::2], self._bounds[1::2], strict=True):
            yield from range(start, end)

    def __len__(self):
        return sum(self._bounds[1::2]) - sum(self._bounds[::2])

    def __bool__(self):
        # Ranges are never empty, so there are characters exactly when there are bounds.
        return bool(self._bounds)

    def __eq__(self, other):
        return isinstance(other, Coverage) and self._bounds == other._bounds

    def __hash__(self):
        if self._hash is None:
            self._hash = hash(self._bounds.tobytes())
        return self._hash

    def intersects(self, codepoints):
        return any(codepoint in self for codepoint in codepoints)


@dataclass(frozen=True)
class InstalledFace:
    path: Path
    index: int
    family: str
    weight: int
    italic: bool
    symbol: bool
    category: str
    raster: bool = False
    # Whether the outlines are PostScript (CFF) ones.
    postscript: bool = False
    # See ``FontFace``.
    bold_from: float = inf
    # What a face maps that has been read already, as raster faces are with their whole module.
    characters: Coverage | None = field(default=None, repr=False, compare=False)
    # What GDI finds a face by besides its family, and what it takes it for; see ``FontFace``.
    full_name: str = ""
    family_alias: str = ""
    pitch_and_family: int = 2
    # The entry of the variable font that a named style belongs to. They all map the same.
    font: "InstalledFace | None" = field(default=None, repr=False, compare=False)

    # What its names say, none if DirectWrite lists the named styles of the font in its place, and which of those it is.
    names: FontNames | None = field(default=None, repr=False, compare=False)
    style: NamedStyle | None = field(default=None, repr=False, compare=False)
    # That of its family for GDI+, if it is another.
    listed_as: str = ""

    @property
    def listed_family(self) -> str:
        return self.listed_as or self.family

    @cached_property
    def member(self) -> Member | None:
        """What the face is in its family for DirectWrite."""
        if self.names is None:
            return None
        return self.names.member() if self.style is None else self.style.member(self.names)

    @cached_property
    def _read_coverage(self) -> Coverage | None:
        if self.characters is not None:
            return self.characters
        if self.font is not None:
            return self.font._read_coverage
        try:
            # fontTools does not close a file that it opened itself and cannot read.
            with (
                reading_font(),
                self.path.open("rb") as file,
                NumberedFont(file, fontNumber=self.index, lazy=True) as font,
            ):
                ranges = character_ranges(font)
                return Coverage(font.getBestCmap() or ()) if ranges is None else Coverage.of_ranges(ranges)
        except FormatError:
            return None

    @property
    def usable(self) -> bool:
        """Whether the character map can be read. Any other face counts as not installed."""
        return self._read_coverage is not None

    @property
    def coverage(self) -> Coverage:
        """The characters of the face, read on first use: most faces of a host are never asked."""
        return self._read_coverage or Coverage()


@lru_cache(maxsize=256)
def _raster_coverage(codes, codepage, symbol):
    """What a raster font maps, the same for the many with a code page and codes in common."""
    return Coverage(font_characters(codes, codepage, symbol))


def _raster_faces(path):
    """Installed entries for each face of a raster font module."""
    for index, face in enumerate(BitmapFontFace.from_path(path)):
        strike = face.strikes[0]
        category = "sans"
        if not strike.pitch_and_family & 1:
            category = "mono"
        elif face.family_bits == 0x10:
            category = "serif"
        yield InstalledFace(
            path,
            index,
            face.family,
            face.weight,
            face.italic,
            face.symbol,
            category,
            raster=True,
            pitch_and_family=face.pitch_and_family,
            characters=_raster_coverage(strike.codes, font_codepage(face.charset), face.symbol),
        )


def _last_resort(family: str) -> bool:
    """Whether a font is macOS's or Unicode's with a box for every character, which would hide those that have it."""
    return _squeezed(family).lstrip(".").startswith("lastresort")


def _outline_faces(path, index, data=None) -> tuple[InstalledFace, ...]:
    """The installed entry of an outline font and those of its named styles, none without outlines or a family name."""
    # Unbuffered, as the few small tables lie far apart and a buffer reads much around each.
    with reading_font(), data or open(path, "rb", buffering=0) as file, ListedFont.read(file, index) as font:
        if not any(tag in font for tag in ("glyf", "CFF ", "CFF2")):
            return ()
        named = named_styles(font)
        family = family_name(font, styled=bool(named))
        if not family or _last_resort(family):
            return ()
        os2 = font["OS/2"]
        category = "sans"
        if post_header(font)[1]:
            category = "mono"
        elif 1 <= os2.sFamilyClass >> 8 <= 7:
            category = "serif"
        names = FontNames.read(font, styled=bool(named))
        face = InstalledFace(
            path,
            index,
            family,
            os2.usWeightClass,
            bool(os2.fsSelection & 1),
            has_symbol_map(font),
            category,
            postscript="glyf" not in font,
            bold_from=font_bold_from(font),
            names=None if named else names,
            full_name=names.full,
            family_alias="" if named else names.alias,
            pitch_and_family=pitch_and_family(font),
        )
        styles = tuple(
            replace(
                face,
                index=index | style.number << 16,
                family=style.family(family),
                weight=style.weight,
                italic=style.italic,
                bold_from=style.bold_from(not face.postscript),
                font=face,
                names=names,
                style=style,
                full_name=f"{family} {style.name}",
                listed_as=style.listed_family(family),
            )
            for style in named
        )
        # Windows lists the styles alone. Here the default design stays if none of them is called what it is.
        own = family, face.weight, face.italic
        return styles if own in ((style.family, style.weight, style.italic) for style in styles) else (face, *styles)


def _file_faces(path: Path) -> Iterator[InstalledFace]:
    """The entries of a file, none for one that cannot be used."""
    if path.suffix.lower() in RASTER_SUFFIXES:
        with suppress(OSError, FormatError, UnsupportedOperation):  # Undrawable modules.
            yield from tuple(_raster_faces(path))
        return
    # A stale inventory entry or unsupported installed face must not
    # prevent use of other fonts, nor a damaged one that of the others in
    # its collection. No WMF-supplied paths are searched.
    count = 1
    if path.suffix.lower() in {".ttc", ".otc"}:
        try:
            with reading_font(), path.open("rb") as file:
                count = readTTCHeader(file).numFonts
        except FormatError:
            return
    for index in range(count):
        try:
            yield from _outline_faces(path, index)
        except FormatError:
            continue


def catalogue(paths):
    for path in _in_order(set(map(Path, paths))):
        yield from _file_faces(path)


@lru_cache(maxsize=4096)
def _file_snapshot(path, stamp):
    return tuple(_file_faces(path))


@lru_cache(maxsize=16)
def _catalogue_snapshot(files):
    return tuple(entry for path, stamp in files for entry in _file_snapshot(path, stamp))


def _stamped(path):
    """A file with its size and modification time, which a replaced one does not share."""
    try:
        status = os.stat(path)
    except OSError:
        return path, None
    return path, (status.st_size, status.st_mtime_ns)


_in_use: WeakValueDictionary[tuple, FontFace] = WeakValueDictionary()


@lru_cache(maxsize=32)
def _parsed_face(path, stamp, index, raster):
    """A face as parsed from a file, None if it cannot be; shared, so never realized itself."""
    try:
        if raster:
            return BitmapFontFace.from_path(path)[index]
        # The fonts of a collection have one file, of 20 MB and more for Chinese.
        other = _in_use.get((path, stamp))
        face = FontFace(path.read_bytes() if other is None else other.file, index=index)
        _in_use[path, stamp] = face
        return face
    except (OSError, UnsupportedOperation, FormatError):
        return None


@lru_cache(maxsize=1)
def _host_files():
    return font_files()


# The place of the bundled Liberation Sans in the lists below. Those for serif
# and fixed-pitch text have none: there it is the last resort.
BUNDLED = None
SANS = ("Liberation Sans", "Arial", "Arimo", BUNDLED, "Nimbus Sans", "DejaVu Sans")
# Families that stand where the lists put them only on a host without the ones
# before them. Beside those they would only lend their symbols, ahead of DejaVu's.
CLONES = ("Arimo", "Nimbus Sans", "Nimbus Roman", "Nimbus Mono PS")
FAMILIES = {
    "arial": SANS,
    "helvetica": ("Liberation Sans", "Arial", "Arimo", "Nimbus Sans", BUNDLED, "DejaVu Sans"),
    "times new roman": ("Liberation Serif", "Times New Roman", "Nimbus Roman", "DejaVu Serif"),
    "times": ("Liberation Serif", "Times New Roman", "Nimbus Roman", "DejaVu Serif"),
    "courier new": ("Liberation Mono", "Courier New", "Nimbus Mono PS", "DejaVu Sans Mono"),
    "courier": ("Liberation Mono", "Courier New", "Nimbus Mono PS", "DejaVu Sans Mono"),
    # The stock fonts' faces: Windows' raster ones, and the dialogs' face that Windows maps to Microsoft Sans Serif.
    "system": SANS,
    "ms sans serif": ("Microsoft Sans Serif", *SANS),
    "ms shell dlg": ("Microsoft Sans Serif", *SANS),
    "terminal": ("Liberation Mono", "Courier New", "DejaVu Sans Mono"),
    "fixedsys": ("Liberation Mono", "Courier New", "DejaVu Sans Mono"),
}
GENERICS = {
    "sans": SANS,
    "serif": ("Liberation Serif", "Times New Roman", "DejaVu Serif", "Nimbus Roman"),
    "mono": ("Liberation Mono", "Courier New", "DejaVu Sans Mono"),
}
# A letter for each code page whose letters the bundled Liberation Sans lacks.
UNBUNDLED_LETTERS = {874: 0xE01, 932: 0x3042, 936: 0x4E00, 949: 0xAC00, 950: 0x4E00, 1256: 0x627, 1361: 0xAC00}


class Ranking:
    """Entries of an inventory in the order for a request. A level is sorted when the ones before it did not do."""

    def __init__(self, levels: Iterable[Iterable[InstalledFace]], key: Callable):
        self._levels, self._key, self._sorted = tuple(levels), key, []

    def level(self, place: int) -> list[InstalledFace]:
        for level in self._levels[len(self._sorted) : place + 1]:
            self._sorted.append(sorted(level, key=self._key))
        return self._sorted[place]

    def __iter__(self) -> Iterator[InstalledFace]:
        for place in range(len(self._levels)):
            yield from self.level(place)


class SystemFontCollection(FontCollection):
    """Best-effort installed fonts; construct one collection per rendering job.

    Discovery is lazy. Pass paths to use a bounded application font inventory
    instead of the host. Outline faces and Windows raster and vector modules
    (``.fon``, ``.fnt``) are catalogued; unsupported formats are ignored. A raster face
    is chosen only by its own name and substitutes for no other family; under
    outline-only precisions or transforms it gives way to an outline face, as
    in Windows' mapper; a vector face gives way only for those precisions. Missing
    glyphs use .notdef after installed Unicode fallbacks have been exhausted. Those of
    characters for private use take no fallback, as each font gives them its own meaning.

    A missing font is never an error. Where no installed face can stand in,
    bundled ones do: Liberation Sans for text, Wingdings and Symbol fallbacks
    for symbols. For sans serif text Liberation Sans also comes before
    installed families that are not made to match Arial. Each distinct
    substitution is recorded in ``substitutions`` and logged once, as a warning
    of the ``pillow_wmf`` logger.

    Immutable catalogues are shared across jobs, including host discovery. They
    read only what the choice of a face needs, and the characters of a face when
    a job first asks for them. Where Fontconfig says which families a host's files
    have, the others are read when those that a job asks for do not do. Parsed faces are shared too; each collection
    realizes its own sizes from them, with its own FreeType handles.
    A new collection notices files whose size or modification time changed. Call
    clear_cache() after installing fonts or giving a file those of another family,
    then construct a new collection. Existing jobs retain what they have read.
    """

    # The characters they cover choose the faces that fill gaps.
    named_links = False

    def __init__(
        self,
        *,
        paths: Iterable[str | os.PathLike[str]] | None = None,
        ansi_codepage: int = 1252,
        oem_codepage: int = 437,
        mac_codepage: int | None = None,
        default_font: FontRequest | FormatFont | None = None,
    ) -> None:
        super().__init__(
            ansi_codepage=ansi_codepage,
            oem_codepage=oem_codepage,
            mac_codepage=mac_codepage,
            synthesize_styles=True,
            wingdings_fallback=True,
            symbol_fallback=True,
            missing_glyph="notdef",
        )
        self.default_font = default_font.to_gdi("create_font") if hasattr(default_font, "to_gdi") else default_font
        self._paths = None if paths is None else tuple(paths)
        self._carried = ()
        self._loaded = {}
        self._rankings = {}
        self._chosen = {}
        self._known = {}
        self._related_to = {}

    @cached_property
    def _files(self) -> FontFiles:
        if self._paths is None:
            return _host_files()
        return FontFiles({Path(path).resolve() for path in self._paths})

    def _entries(self, paths: Iterable[Path]) -> tuple[InstalledFace, ...]:
        entries = _catalogue_snapshot(tuple(map(_stamped, paths)))
        return (*self._carried, *entries) if self._carried else entries

    @cached_property
    def inventory(self) -> tuple[InstalledFace, ...]:
        return self._entries(self._files.paths)

    def _family(self, name: str) -> tuple[InstalledFace, ...]:
        """The entries that go by a casefolded name, those of the family first, in inventory order.

        Few files are read for it if the rest is unread.
        """
        if name not in self._known:
            paths = None if "inventory" in vars(self) else self._files.named(name)
            if paths is None:
                family, others = self._families.get(name, ()), self._entries_named.get(name, ())
            else:
                family, others = [], []
                for entry in self._entries(paths):
                    if goes_by(entry, name):
                        (family if entry.family.casefold() == name else others).append(entry)
            self._known[name] = tuple(found_by(name, family, others))
        return self._known[name]

    @cached_property
    def _families(self):
        """The inventory's entries by casefolded family, in inventory order: the snapshot is fixed."""
        families = {}
        for entry in self.inventory:
            families.setdefault(entry.family.casefold(), []).append(entry)
        return {name: tuple(entries) for name, entries in families.items()}

    @cached_property
    def _entries_named(self):
        """The inventory's entries by ``other_names``."""
        named = {}
        for entry in self.inventory:
            for name in other_names(entry):
                named.setdefault(name, []).append(entry)
        return named

    @staticmethod
    def clear_cache() -> None:
        """Refresh discovery/catalogues for future jobs; live jobs stay unchanged.

        FreeType handles and substitution reports are never shared.
        Files replaced at existing paths need no refresh unless they keep their
        size and modification time.
        """
        _host_files.cache_clear()
        _file_snapshot.cache_clear()
        _catalogue_snapshot.cache_clear()
        _parsed_face.cache_clear()
        _in_use.clear()

    def carrying(self, faces: Iterable[FontFace]) -> "SystemFontCollection":
        carrying = copy(self)
        carrying._loaded, carrying._rankings, carrying._chosen = dict(self._loaded), {}, {}
        carrying._known, carrying._related_to = {}, {}
        entries = []
        # Of two that are otherwise the same, the later one in the file counts.
        for font in reversed(tuple(faces)):
            # No path, which sorts before those of the host's faces of the same style. Those have the missing glyphs.
            own = replace(
                _outline_faces(Path(), font_number(font.index), BytesIO(font.data))[0],
                characters=Coverage(character for character, glyph in font.cmap.items() if glyph),
            )
            for face in font.listed():
                named = isinstance(face, StyledFace)
                entry = replace(
                    own,
                    index=len(entries),
                    family=face.family,
                    weight=face.weight,
                    italic=face.italic,
                    bold_from=face.bold_from,
                    full_name=face.full_name,
                    family_alias=face.family_alias,
                    names=font.names if named or not font.styles else None,
                    style=face.style if named else None,
                    listed_as=face.listed_family,
                )
                entries.append(entry)
                carrying._loaded[entry] = copy(face) if isinstance(face, FontFace) else face
        carrying._carried = (*entries, *self._carried)
        for known in "inventory", "_families", "_entries_named":
            vars(carrying).pop(known, None)
        return carrying

    def _related(self, member):
        # The family for DirectWrite begins as one of the font's names does.
        word = re.split(SEPARATOR, member.family, maxsplit=1)[0]
        if word not in self._related_to:
            paths = None if "inventory" in vars(self) else self._files.beginning(word)
            entries = self.inventory if paths is None else self._entries(paths)
            self._related_to[word] = Relations(entry for entry in entries if entry.member is not None)
        return self._related_to[word]

    def face_alike(self, face: FontFace, kind: tuple[Member, bool], family: str = "") -> FontFace:
        found = self.alike(face, family)[kind]
        return self._load(found) or face if isinstance(found, InstalledFace) else found

    def slanted_alike(self, face: FontFace, request: FontRequest) -> FontFace:
        family, italic = face.family.casefold(), bool(request.italic)
        for entry in () if face.italic == italic else self._nearest(family, request):
            if (
                entry.italic == italic
                and entry.family.casefold() == family
                and not entry.raster
                and (found := self._load(entry))
            ):
                return found
        return face

    def _name(self, request):
        """The family to look for: the requested one, or for the name of vertical faces the one that has them."""
        name = self.face_name(request)
        if not name.startswith("@") or self._family(name.casefold()):
            return name
        level = self._family(name[1:].casefold())
        return name[1:] if any(face and face.vertical_face for face in map(self._load, level)) else name

    def _ranking_key(self, request):
        """All that the order of the inventory for a request depends on."""
        family = self._name(request).casefold()
        category = hinted_category(request.pitch_and_family, self._charset(request))
        return family, category, bool(request.italic), request.weight or 400, hints(request)

    def _ranked(self, request):
        return self._ranking(*self._ranking_key(request))

    def _ranking(self, *key):
        # The inventory is a fixed snapshot, so each ordering is reusable.
        if key not in self._rankings:
            self._rankings[key] = self._rank(*key)
        return self._rankings[key]

    def _nearest(self, family: str, request: FontRequest) -> list[InstalledFace]:
        """The entries of a casefolded family alone, in their order for a request."""
        return self._ranking(family, *self._ranking_key(request)[1:]).level(0)

    def _preferred(self, family, category):
        """The casefolded families to look for in place of a missing one, nearest first, with the place of BUNDLED."""
        names = FAMILIES.get(family, GENERICS[category])
        nearer = takewhile(lambda name: name not in CLONES, names)
        if any(self._family(name.casefold()) for name in nearer):
            names = [name for name in names if name not in CLONES]
        return tuple(name and name.casefold() for name in names)

    def _rank(self, family, category, italic, weight, hinted):
        first = tuple(dict.fromkeys((family, *filter(None, self._preferred(family, category)))))

        def others():
            yield from (entry for name, entries in self._families.items() if name not in first for entry in entries)

        def rank(face):
            named, other = goes_by(face, family), other_names(face).get(family)
            return (
                not named and face.category != category,
                mapper_weight_cost(face.weight, weight, bold_from=face.bold_from)
                + mapper_slant_cost(face.italic, italic)
                + (class_cost(face, hinted) if named else 0)
                + (other or 0),
                other is not None,
                face.italic != italic,
                usual_place(face) if face.style is None else 0,
                weight_cost(face.weight, weight, bold_from=face.bold_from),
                face.family.casefold(),
                (False, 0.0) if face.member is None else face.member.stretched,
                str(face.path),
                face.index,
            )

        return Ranking((*map(self._family, first), others()), rank)

    def _load(self, entry):
        if entry not in self._loaded:
            face = None
            if entry.usable:
                # A replaced file has another stamp, so is parsed again.
                face = _parsed_face(*_stamped(entry.path), entry.index, entry.raster)
            # The copy holds no realized sizes: those keep FreeType handles.
            face = self._loaded[entry] = face and copy(face)
            if face and entry.font is not None:
                face.family, face.listed_family = entry.family, entry.listed_family
        elif isinstance(self._loaded[entry], StyledFace):
            self._loaded[entry] = copy(self._loaded[entry].face)
        return self._loaded[entry]

    def supplied_face(
        self, request: FontRequest | None, *, outline: bool = False, own_names: bool = True
    ) -> TextFace | None:
        """The face ``resolve`` gives: the host's faces and the bundled ones are all supplied.

        Without ``own_names`` it is None for one that has the name asked for as its own, not as its family's.
        """
        if not own_names:
            name = self._name(self._request(request)).casefold()
            entries = self._family(name)
            if entries and not any(of_family(entry, name) for entry in entries):
                return None
        return self.resolve(request, outline=outline)

    def resolve(self, request: FontRequest | None, *, outline: bool = False, scale: Scale | None = None) -> TextFace:
        request = self._request(request)
        effective = self._selection_request(request)
        if effective.charset != 2 and not self.face_name(request):
            # Nothing is missing where the host has the face that Windows gives a font without a name.
            effective = replace(effective, face_name=self._unnamed(request, None if outline else scale))
            request = replace(request, face_name=effective.face_name)
        raster = self._installed_raster_default(effective, scale) if scale is not None and not outline else None
        if raster is not None:
            face = self._resolve(replace(effective, face_name=raster.encode("latin-1").ljust(32, b"\0")))
            self._report(request, face, "family")
        else:
            # Where Windows draws a raster default the host lacks, the family's substitution is reported anyway.
            face = self._resolve(effective)
        if effective != request:
            self._report_charset(request, effective, face)
        if not face.outline and (outline or request.out_precision in OUTLINE_PRECISIONS):
            # Outline-only precisions refuse raster and vector faces, transforms raster ones, as
            # in Windows' mapper; the substitute is chosen among outline faces.
            substitute = self._outline_substitute(effective, outline)
            kind = "vector" if face.vector else "raster"
            replacement = replace(effective, face_name=substitute, out_precision=0)
            face = self._resolve(replacement, raster=substitute == "System")
            self._report(request, face, f"{kind} face; Windows substitutes {substitute!r}")
        return face

    def has_postscript_family(self, request: FontRequest) -> bool:
        name = self._name(request).casefold()
        return any(entry.usable and entry.postscript for entry in self._family(name))

    def _raster_face(self, family, request):
        for entry in self._nearest(family, request):
            if entry.raster and (face := self._load(entry)) is not None:
                return None if face.vector else face
        return None

    def _unnamed(self, request, scale):
        """The name of the face Windows draws a font without a name in, which it chooses as for a missing family."""
        raster = None if scale is None else self.raster_default(request, scale)
        return self._substitute(request) if raster is None else raster[0]

    def _installed_raster_default(self, request, scale):
        """The raster face Windows draws a missing family in, where the host has it; see ``raster_default``."""
        name = self._name(request).casefold()
        if not name or any(entry.usable for entry in self._family(name)):
            return None
        found = self.raster_default(request, scale)
        return found[0] if found is not None and found[1] is not None else None

    def _report_charset(self, request, effective, face):
        encoding = {0: "ANSI", 1: "ANSI", 2: "Symbol", 255: "OEM"}.get(effective.charset)
        if encoding is None:
            encoding = f"code page {self._encoding_for(effective.charset)[0]}"
        self._report(request, face, f"charset {request.charset} fallback to {encoding}")

    def _selection_request(self, request):
        """Model the mapper's response to a charset the family lacks, before choosing bytes.

        Windows' mapper discards a symbol family requested in a text charset,
        and any family requested in a charset Windows does not define, for the
        default its pitch and family hints name. An installed family near
        enough those hints keeps text in an undefined charset, which decodes
        as ANSI. MAC_CHARSET is undefined unless the caller opts into a legacy
        Macintosh decoding environment. Charset 254 is the UTF-8 extension,
        decoded as UTF-8 with any face.
        """
        charset = self._charset(request)
        name = self._name(request).casefold()
        installed = next((entry for entry in self._family(name) if entry.usable), None)
        symbol = name in {"wingdings", "symbol", "webdings"} or installed is not None and installed.symbol
        if self._undefined(charset):
            if name == "symbol" or symbol and keeps_family(request.pitch_and_family, 0x12 if name == "webdings" else 2):
                return replace(request, charset=2)
            if installed is not None and not symbol:
                family = {"mono": 0x31, "serif": 0x12}.get(installed.category, 0x22)
                if keeps_family(request.pitch_and_family, family, first=name == "arial"):
                    return replace(request, charset=1)
            return replace(request, face_name=b"", charset=1)
        if charset not in (1, 2, 254) and name in {"wingdings", "webdings"}:
            return replace(request, face_name=b"")
        return request

    def _installed_choice(self, request, raster):
        """The best ranked installed face for a request, or None for a bundled one; chosen once for equal requests."""
        key = *self._ranking_key(request), self._charset(request), raster
        if key not in self._chosen:
            self._chosen[key] = self._choose_installed(request, raster)
        face = self._chosen[key]
        return face and self._facing(request, face)

    def _outranks_bundled(self, entry, request):
        """Whether an installed face stands in for a request before the bundled Liberation Sans does."""
        name = entry.family.casefold()
        family, category, _, weight, _ = self._ranking_key(request)
        preferred = self._preferred(family, category)
        if goes_by(entry, family) or BUNDLED not in preferred or name in preferred[: preferred.index(BUNDLED)]:
            return True
        if letter := UNBUNDLED_LETTERS.get(self._encoding_for(self._charset(request))[0]):
            return letter in entry.coverage
        # A real bold comes nearer to Arial's widths than the bundled face, a regular one, does with a simulated one.
        thickened = simulates_bold(entry.weight, weight, bold_from=entry.bold_from)
        return name == "nimbus sans" and simulates_bold(400, weight) and not thickened

    def _choose_installed(self, request, raster):
        name = self._name(request).casefold()
        charset = self._charset(request)
        # Symbols have no other family for a stand-in, so none is looked for.
        symbols = charset == 2 or name in {"wingdings", "symbol", "webdings"}
        for entry in self._nearest(name, request) if symbols else self._ranked(request):
            # A raster face stands in for no other family.
            if entry.raster and (not raster or not goes_by(entry, name)):
                continue
            # Symbol encodings have font-specific byte meanings, not ordinary
            # Unicode coverage. Only an exact family or a bundled fallback works.
            if entry.symbol and charset not in (1, 2, 254) and not name.startswith("symbol"):
                continue
            # A face without a symbol cmap cannot decode SYMBOL_CHARSET bytes:
            # the mapper turns to a symbol face. Symbol itself has one, so a
            # host face that merely shares its name counts as not installed.
            if (charset == 2 or name == "symbol") and not entry.symbol:
                continue
            if entry.symbol and not goes_by(entry, name):
                continue
            if not self._outranks_bundled(entry, request):
                continue
            # Nor does an icon or single-script face that has no letters for
            # ordinary text. Asked last, as this reads the face's character map.
            if not goes_by(entry, name) and ord("A") not in entry.coverage:
                continue
            if face := self._load(entry):
                return face
        return None

    def _resolve(self, request, raster=True):
        name = self._name(request).casefold()
        charset = self._charset(request)
        if face := self._installed_choice(request, raster):
            if name and not goes_by(face, self.face_name(request).casefold()):
                self._report(request, face, "family")
            elif (face.weight, face.italic) != (request.weight or 400, bool(request.italic)):
                self._report(request, face, "style")
            return face
        if name in {"wingdings", "symbol"}:
            # Bundled substitutes provide regular outlines. Selection must not
            # reject intermediate/heavy weights; realization still receives
            # the original request and applies the normal style synthesis.
            face = super().resolve(replace(request, weight=400, italic=False))
            self._report(request, face, "bundled symbol font" if name == "symbol" else "symbol mapping")
            return face
        if charset == 2 or name == "webdings":
            # Native missing-family selection keeps the symbol encoding and
            # uses LOGFONT's pitch/family hints. This is a reported substitute, not an alias
            # asserting that the unavailable font used the same glyphs.
            family = symbol_substitute(request.pitch_and_family)
            if name == family.casefold():
                # Only Webdings has no bundled stand-in. Windows' mapper would
                # weigh the symbol faces left, where the Roman Symbol suits a
                # Roman hint; Wingdings takes the other requests.
                family = "Symbol" if request.pitch_and_family & 0x70 == 0x10 else "Wingdings"
            face = self.resolve(replace(request, face_name=family.encode().ljust(32, b"\0")))
            self._report(request, face, "symbol charset fallback")
            return face
        face = self._stand_in("Arial")
        self._report(request, face, "bundled font")
        return face

    def report_missing(self, request: FontRequest, face: TextFace) -> None:
        """Record that a face lacks characters that are drawn with its glyph 0."""
        self._report(request, face, "missing glyph")

    def report_fallback(self, request: FontRequest, face: TextFace) -> None:
        """Record another face that draws characters which the requested one lacks."""
        self._report(request, face, "glyph coverage")

    def installed_face(self, family: str, request: FontRequest) -> FontFace | None:
        """The installed outline face of a family, in the style nearest to a request, or None."""
        for entry in self._nearest(family.casefold(), request):
            if entry.raster or entry.symbol:
                continue
            face = self._load(entry)
            if face and face.outline:
                return face
        return None

    def _stand_in_text(self, request):
        return self._installed_choice(request, False) or self._stand_in("")

    def covering_face(self, request: FontRequest, *codepoints: int, tag: str | None = None) -> FontFace | None:
        """The best ranked installed face with a glyph for each character, as the host may differ from Windows.

        None has it for private use, where a glyph of the same code says nothing of what is meant. With a ``tag`` it is
        one with layout for that script.
        """
        if any(map(private_use, codepoints)):
            return None
        for entry in self._ranked(request):
            if entry.raster or entry.symbol or not all(codepoint in entry.coverage for codepoint in codepoints):
                continue
            face = self._load(entry)
            if face and face.outline and all(map(face.cmap.get, codepoints)) and (not tag or face.script_shaper(tag)):
                return face
        return None

    def arabic_fallback(self, request: FontRequest, characters: str, face: TextFace) -> FontFace | None:
        """Uniscribe's fallback face when installed, else the best ranked one with OpenType Arabic layout.

        Without either, ``face`` draws its nominal glyphs; both are reported.
        """
        family = self._name(request).casefold()
        arabic = [ord(c) for c in characters if unicodedata.bidirectional(c) in ("AL", "AN")]
        for entry in self._ranked(request):
            if entry.raster or entry.symbol or not all(codepoint in entry.coverage for codepoint in arabic):
                continue
            fallback = self._load(entry)
            if fallback is not None and fallback.shaper("arab") is not None:
                if entry.family.casefold() != family:
                    self._report(request, fallback, "Arabic fallback")
                return fallback
        self._report(request, face, "no Arabic fallback face")
        return None

    def decode_run(self, request: FontRequest, face: TextFace, data: bytes) -> DecodedText:
        effective = self._selection_request(request)
        if effective != request:
            self._report_charset(request, effective, face)
        request = effective
        if self.symbolic(face):
            # Whatever the request, a symbol face draws its own codes.
            return super().decode_run(replace(request, charset=254 if self._charset(request) == 254 else 2), face, data)
        if not face.outline:
            return super().decode_run(request, face, data)
        charset = self._charset(request)
        if charset in (1, 2) and goes_by(face, self.face_name(request).casefold()):
            charset = self._realized_charset(replace(request, charset=1), face)
        elif charset == 2:
            charset = 1
        # Decode the requested encoding before testing actual glyph coverage;
        # a substitute's OS/2 charset flags must not reinterpret the input.
        return decode_codepage(data, self._encoding_for(charset)[0])

    def fallback_faces(self, request: FontRequest, face: TextFace, characters: Iterable[str]) -> Sequence[TextFace]:
        """The installed faces that cover ``characters``, which ``face`` lacks, each reported, as are those none has.

        Characters for private use mean something else in each font, so none covers them.
        """
        missing, faces = set(map(ord, characters)), []
        private = set(filter(private_use, missing))
        missing -= private
        if not face.symbol:
            for entry in self._ranked(request):
                if not missing:
                    break
                if entry.symbol or entry.raster or not entry.coverage.intersects(missing):
                    continue
                fallback = self._load(entry)
                if fallback is None:
                    continue
                fallback = self._facing(request, fallback)
                if fallback is face:
                    continue
                faces.append(fallback)
                missing.difference_update(c for c, glyph in fallback.cmap.items() if glyph)
                self.report_fallback(request, fallback)
        if missing or private:
            self._report(request, face, "missing glyph")
        return faces

    def layout_font(
        self,
        request: FontRequest,
        face: TextFace,
        scale: Scale,
        *,
        characters: Iterable[str] | None = None,
        advanced: bool | Linear = False,
        aspect: Number = 1,
        compatible: bool = False,
        reflect: tuple[int, int] | None = None,
    ) -> FontRun:
        if not face.outline:
            # Raster faces neither link to nor stand in for other faces.
            return self.realize(
                request, face, scale, advanced=advanced, aspect=aspect, compatible=compatible, reflect=reflect
            )
        if characters is None:
            # Glyph indices address whichever face was realized, as natively,
            # even when it substitutes for the requested one.
            return self.realize(request, face, scale, advanced=advanced, aspect=aspect, reflect=reflect)
        missing = {c for c in characters if ord(c) >= 32 and not face.cmap.get(ord(c))}
        primary, *linked = (
            each.realize(
                request, scale, missing_glyph=self.missing_glyph, advanced=advanced, aspect=aspect, reflect=reflect
            )
            for each in (face, *self.fallback_faces(request, face, missing))
        )
        return FontRun(primary, tuple(linked), named_links=self.named_links)
