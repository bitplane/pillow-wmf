"""Opt-in host font discovery, separate from controlled-font rendering."""

import os
import struct
import subprocess
import sys
from array import array
from bisect import bisect_right
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from pathlib import Path

from fontTools.ttLib import TTCollection, TTFont, TTLibError

from .binary import FormatError
from .bitmap_font import BitmapFontFace
from .font import FontFace
from .gdi import UnsupportedOperation
from .objects import FontRequest
from .text import DEFAULT_FONT, FF_SWISS, RASTER_PRECISION_SUBSTITUTES, FontCollection, FontRun
from .text_encoding import SINGLE_BYTE_CHARSETS, TEXT_CHARSETS, decode_codepage, decode_single_byte

# Windows raster font modules and bare raster fonts.
RASTER_SUFFIXES = {".fon", ".fnt"}


def font_paths():
    """Use Fontconfig's configured inventory, or conventional system directories."""
    try:
        result = subprocess.run(["fc-list", "--format=%{file}\\n"], capture_output=True, check=True, timeout=10)
        # File names are bytes; decode as the OS does, never as UTF-8 text.
        paths = {Path(os.fsdecode(line)) for line in result.stdout.splitlines() if line}
        if paths:
            return sorted(paths)
    except (OSError, subprocess.SubprocessError):
        pass
    home = Path.home()
    if sys.platform == "win32":
        roots = [Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"]
        if local := os.environ.get("LOCALAPPDATA"):
            roots.append(Path(local) / "Microsoft/Windows/Fonts")
    elif sys.platform == "darwin":
        roots = [Path("/System/Library/Fonts"), Path("/Library/Fonts"), home / "Library/Fonts"]
    else:
        roots = [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), home / ".fonts"]
        roots.append(Path(os.environ.get("XDG_DATA_HOME", home / ".local/share")) / "fonts")
    return sorted(
        {p for root in roots for p in root.rglob("*") if p.suffix.lower() in {".ttf", ".ttc", ".otf", *RASTER_SUFFIXES}}
    )


@dataclass(frozen=True)
class FontSubstitution:
    requested: str
    selected: str
    reason: str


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

    def __contains__(self, codepoint):
        return bisect_right(self._bounds, codepoint) % 2 == 1

    def __iter__(self):
        for start, end in zip(self._bounds[::2], self._bounds[1::2], strict=True):
            yield from range(start, end)

    def __len__(self):
        return sum(self._bounds[1::2]) - sum(self._bounds[::2])

    def __eq__(self, other):
        return isinstance(other, Coverage) and self._bounds == other._bounds

    def __hash__(self):
        if self._hash is None:
            self._hash = hash(self._bounds.tobytes())
        return self._hash

    def intersects(self, codepoints):
        return any(codepoint in self for codepoint in codepoints)


def _fixed_pitch(font):
    """Read post.isFixedPitch without decoding the table's glyph names."""
    data = font.reader["post"]
    if len(data) < 32:
        return font["post"].isFixedPitch  # Let fontTools report the short table.
    return struct.unpack_from(">I", data, 12)[0]


@dataclass(frozen=True)
class InstalledFace:
    path: Path
    index: int
    family: str
    weight: int
    italic: bool
    symbol: bool
    category: str
    coverage: Coverage
    raster: bool = False


def _raster_faces(path):
    """Installed entries for each face of a raster font module."""
    for index, face in enumerate(BitmapFontFace.from_path(path)):
        strike = face.strikes[0]
        category = "sans"
        if not strike.pitch_and_family & 1:
            category = "mono"
        elif face.family_bits == 0x10:
            category = "serif"
        # Coverage only ranks fallbacks; OEM faces count with code page 437.
        codepage = SINGLE_BYTE_CHARSETS.get(face.charset, (437,))[0]
        codes = range(strike.first_char, strike.last_char + 1)
        if face.symbol:
            coverage = Coverage(0xF000 | code for code in codes)
        else:
            coverage = Coverage(ord(decode_single_byte(bytes((code,)), codepage)) for code in codes)
        yield InstalledFace(path, index, face.family, face.weight, face.italic, face.symbol, category, coverage, True)


def catalogue(paths):
    for path in sorted(set(map(Path, paths))):
        if path.suffix.lower() in RASTER_SUFFIXES:
            try:
                yield from tuple(_raster_faces(path))
            except (OSError, FormatError, UnsupportedOperation):
                continue  # Undrawable modules.
            continue
        try:
            count = 1
            if path.suffix.lower() == ".ttc":
                with TTCollection(path, lazy=True) as collection:
                    count = len(collection.fonts)
            for index in range(count):
                with TTFont(path, fontNumber=index, lazy=True) as font:
                    if not any(tag in font for tag in ("glyf", "CFF ", "CFF2")):
                        continue
                    family = font["name"].getBestFamilyName()
                    if not family:
                        continue
                    os2 = font["OS/2"]
                    category = "sans"
                    if _fixed_pitch(font):
                        category = "mono"
                    elif 1 <= os2.sFamilyClass >> 8 <= 7:
                        category = "serif"
                    symbol = any(t.platformID == 3 and t.platEncID == 0 for t in font["cmap"].tables)
                    yield InstalledFace(
                        path,
                        index,
                        family,
                        os2.usWeightClass,
                        bool(os2.fsSelection & 1),
                        symbol,
                        category,
                        Coverage((font.getBestCmap() or {}).keys()),
                    )
        except (OSError, TTLibError, KeyError, ValueError):
            # A stale inventory entry or unsupported installed face must not
            # prevent use of other fonts. No WMF-supplied paths are searched.
            continue


@lru_cache(maxsize=16)
def _catalogue_snapshot(paths):
    return tuple(catalogue(paths))


@lru_cache(maxsize=1)
def _host_inventory():
    return _catalogue_snapshot(tuple(font_paths()))


FAMILIES = {
    "arial": ("Liberation Sans", "Arial", "DejaVu Sans"),
    "helvetica": ("Liberation Sans", "Arial", "DejaVu Sans"),
    "times new roman": ("Liberation Serif", "Times New Roman", "DejaVu Serif"),
    "times": ("Liberation Serif", "Times New Roman", "DejaVu Serif"),
    "courier new": ("Liberation Mono", "Courier New", "DejaVu Sans Mono"),
    "courier": ("Liberation Mono", "Courier New", "DejaVu Sans Mono"),
}
GENERICS = {
    "sans": ("Liberation Sans", "Arial", "DejaVu Sans"),
    "serif": ("Liberation Serif", "Times New Roman", "DejaVu Serif"),
    "mono": ("Liberation Mono", "Courier New", "DejaVu Sans Mono"),
}


# The stand-in for the System stock font when no System face is installed.
ARIAL_DEFAULT = FontRequest(height=-16, face_name="Arial")


class SystemFontCollection(FontCollection):
    """Best-effort installed fonts; construct one collection per rendering job.

    Discovery is lazy. Pass paths to use a bounded application font inventory
    instead of the host. Outline faces and Windows raster and vector modules
    (``.fon``, ``.fnt``) are catalogued; unsupported formats are ignored. A raster face
    is chosen only by its own name and substitutes for no other family; under
    outline-only precisions or transforms it gives way to an outline face, as
    in Windows' mapper; a vector face refuses them. Text before any font is selected uses System when a
    raster System face is installed, else Arial. Missing glyphs use .notdef
    after installed Unicode fallbacks have been exhausted.
    Immutable catalogues are shared across jobs, including host discovery.
    Call clear_cache() after installing, removing or replacing fonts, then
    construct a new collection. Existing jobs retain their inventory snapshot.
    """

    def __init__(self, *, paths=None, ansi_codepage=1252, oem_codepage=437, mac_codepage=None, default_font=None):
        super().__init__(
            ansi_codepage=ansi_codepage,
            oem_codepage=oem_codepage,
            mac_codepage=mac_codepage,
            synthesize_styles=True,
            wingdings_fallback=True,
            symbol_fallback=True,
            missing_glyph="notdef",
        )
        if hasattr(default_font, "to_gdi"):
            default_font = default_font.to_gdi("create_font")
        self._default_font = default_font
        self._paths = None if paths is None else tuple(paths)
        self._loaded = {}
        self._rankings = {}
        self.substitutions: list[FontSubstitution] = []

    @property
    def default_font(self):
        """The configured default; else the System stock font when a System face is installed, else Arial."""
        if self._default_font is not None:
            return self._default_font
        if any(entry.raster and entry.family.casefold() == "system" for entry in self.inventory):
            return DEFAULT_FONT
        return ARIAL_DEFAULT

    @default_font.setter
    def default_font(self, value):
        self._default_font = value

    @cached_property
    def inventory(self):
        if self._paths is None:
            return _host_inventory()
        return _catalogue_snapshot(tuple(sorted({Path(path).resolve() for path in self._paths})))

    @staticmethod
    def clear_cache():
        """Refresh discovery/catalogues for future jobs; live jobs stay unchanged.

        Loaded FreeType faces and substitution reports are never shared.
        Changes to files at existing paths also require this explicit refresh.
        """
        _host_inventory.cache_clear()
        _catalogue_snapshot.cache_clear()

    def _name(self, request):
        return self.face_name(request)

    def _ranked(self, request):
        family = self._name(request).casefold()
        category = "sans"
        if request.pitch_and_family & 3 == 1 or request.pitch_and_family & 0xF0 == 0x30:
            category = "mono"
        elif request.pitch_and_family & 0xF0 == 0x10:
            category = "serif"
        # The inventory is a fixed snapshot, so each ordering is reusable.
        key = family, category, bool(request.italic), request.weight or 400
        if key not in self._rankings:
            self._rankings[key] = self._rank(*key)
        return self._rankings[key]

    def _rank(self, family, category, italic, weight):
        preferred = tuple(n.casefold() for n in FAMILIES.get(family, GENERICS[category]))

        def rank(face):
            name = face.family.casefold()
            preference = -1 if name == family else preferred.index(name) if name in preferred else len(preferred)
            return (
                preference,
                face.category != category,
                face.italic != italic,
                abs(face.weight - weight),
                name,
                str(face.path),
                face.index,
            )

        return tuple(sorted(self.inventory, key=rank))

    def _load(self, entry):
        if entry not in self._loaded:
            try:
                if entry.raster:
                    self._loaded[entry] = BitmapFontFace.from_path(entry.path)[entry.index]
                else:
                    self._loaded[entry] = FontFace.from_path(entry.path, index=entry.index)
            except (OSError, TTLibError, KeyError, ValueError, UnsupportedOperation, FormatError, IndexError):
                self._loaded[entry] = None
        return self._loaded[entry]

    def _report(self, request, face, reason):
        record = FontSubstitution(self._name(request), face.family, reason)
        if record not in self.substitutions:
            self.substitutions.append(record)

    def resolve(self, request, *, outline=False):
        request = request or self.default_font
        effective = self._selection_request(request)
        face = self._resolve(effective)
        if effective != request:
            self._report_charset(request, effective, face)
        if getattr(face, "vector", False) and (outline or request.out_precision in RASTER_PRECISION_SUBSTITUTES):
            raise UnsupportedOperation("Outline-only precision or transform with a vector face")
        if isinstance(face, BitmapFontFace) and (outline or request.out_precision in RASTER_PRECISION_SUBSTITUTES):
            # Outline-only precisions and transforms refuse raster faces, as
            # in Windows' mapper; the substitute is chosen among outline faces.
            substitute = "Arial" if outline else RASTER_PRECISION_SUBSTITUTES[request.out_precision]
            if substitute == "Arial" and face.family_bits != FF_SWISS:
                raise UnsupportedOperation("Outline substitute for a raster face outside the Swiss family")
            replacement = replace(effective, face_name=substitute, out_precision=0)
            face = self._resolve(replacement, raster=substitute != "Arial")
            self._report(request, face, f"raster face; Windows substitutes {substitute!r}")
        return face

    def _report_charset(self, request, effective, face):
        encoding = {2: "Symbol", 255: "OEM"}.get(effective.charset, "ANSI")
        self._report(request, face, f"charset {request.charset} fallback to {encoding}")

    def _selection_request(self, request):
        """Model unsupported-charset font selection before choosing bytes.

        Native GDI discards the requested ordinary family, selecting the default
        from pitch/family hints. An explicitly named symbol face keeps its symbol
        encoding. MAC_CHARSET follows this path unless the caller opts into a
        legacy Macintosh decoding environment. Charset 254 is the UTF-8
        extension, decoded as UTF-8.
        """
        charset = self._charset(request)
        name = self._name(request).casefold()
        unknown = charset not in TEXT_CHARSETS and charset not in (1, 2, 254, 255)
        if charset == 77 and self.mac_codepage is not None:
            unknown = False
        if unknown:
            symbol = name in {"wingdings", "symbol", "webdings"} or any(
                entry.symbol and entry.family.casefold() == name for entry in self.inventory
            )
            return replace(request, charset=2) if symbol else replace(request, face_name=b"", charset=1)
        if charset == 255 and name in {"wingdings", "webdings"}:
            return replace(request, face_name=b"")
        return request

    def _resolve(self, request, raster=True):
        name = self._name(request).casefold()
        charset = self._charset(request)
        for entry in self._ranked(request):
            # A raster face stands in for no other family.
            if entry.raster and (not raster or entry.family.casefold() != name):
                continue
            # Symbol encodings have font-specific byte meanings, not ordinary
            # Unicode coverage. Only an exact family or a bundled fallback works.
            if entry.symbol and charset not in (1, 2):
                continue
            # The Windows Symbol face is a symbol-cmap font. A host face that
            # merely shares its name cannot decode SYMBOL_CHARSET bytes; use
            # the bundled face as when Symbol is not installed.
            if name == "symbol" and not entry.symbol:
                continue
            if (entry.symbol or charset == 2 or name in {"wingdings", "symbol", "webdings"}) and (
                entry.family.casefold() != name
            ):
                continue
            if face := self._load(entry):
                if name and face.family.casefold() != name:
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
        if charset == 2:
            # Native missing-family selection keeps the symbol encoding and
            # uses LOGFONT's pitch/family hints. This is a reported substitute, not an alias
            # asserting that the unavailable font used the same glyphs.
            hint = request.pitch_and_family & 0xF0
            fixed_pitch = request.pitch_and_family & 3 == 1
            if fixed_pitch and hint in (0, 0x10):
                family = b"Webdings"
            else:
                family = b"Symbol" if hint == 0x10 else b"Wingdings"
            if name == family.decode().casefold():
                raise UnsupportedOperation(f"Native symbol fallback {family.decode()!r} is not installed")
            face = self.resolve(replace(request, face_name=family.ljust(32, b"\0")))
            self._report(request, face, "symbol charset fallback")
            return face
        raise UnsupportedOperation(f"No usable installed font for {self._name(request)!r}")

    def decode_run(self, request, face, data):
        effective = self._selection_request(request)
        if effective != request:
            self._report_charset(request, effective, face)
        request = effective
        if face.symbol or face is self._wingdings_face:
            return super().decode_run(request, face, data)
        codepage, _ = self._encoding(request)
        # Decode the requested encoding before testing actual glyph coverage;
        # a substitute's OS/2 charset flags must not reinterpret the input.
        return decode_codepage(data, codepage)

    def layout_font(self, request, face, scale, *, characters=None, advanced=False, aspect=1):
        if isinstance(face, BitmapFontFace):
            # Raster faces neither link to nor stand in for other faces.
            return self.realize(request, face, scale, advanced=advanced, aspect=aspect)
        if characters is None:
            # Glyph indices address whichever face was realized, as natively,
            # even when it substitutes for the requested one.
            return self.realize(request, face, scale, advanced=advanced, aspect=aspect)
        missing = {ord(c) for c in characters if ord(c) >= 32 and not face.cmap.get(ord(c))}
        linked = []
        if not face.symbol:
            for entry in self._ranked(request):
                if not missing:
                    break
                if entry.symbol or entry.raster or not entry.coverage.intersects(missing):
                    continue
                fallback = self._load(entry)
                if fallback is None or fallback is face:
                    continue
                linked.append(
                    fallback.realize(request, scale, missing_glyph=self.missing_glyph, advanced=advanced, aspect=aspect)
                )
                missing.difference_update(c for c, glyph in fallback.cmap.items() if glyph)
                self._report(request, fallback, "glyph coverage")
        if missing:
            self._report(request, face, "missing glyph")
        return FontRun(
            face.realize(request, scale, missing_glyph=self.missing_glyph, advanced=advanced, aspect=aspect),
            tuple(linked),
        )
