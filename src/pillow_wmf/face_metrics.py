"""What a font's tables say of its glyphs beyond GDI's own metrics."""

from dataclasses import dataclass

from .font_tables import NumberedFont, post_header
from .gdi import UnsupportedOperation


def character_glyph(face, character, missing_glyph) -> int:
    """The glyph that a face's cmap gives a character, 0 where it has none; a symbol face's characters may lie in
    the 0xF000 page and its glyphs outside."""
    codepoint = ord(character)
    index = face.cmap.get(codepoint, 0)
    if not index and face.symbol and 0xF000 <= codepoint <= 0xF0FF:
        index = face.cmap.get(codepoint - 0xF000, 0)
    if not index and missing_glyph == "error":
        raise UnsupportedOperation(f"Missing glyph for U+{codepoint:04X}")
    return index


def implied_codepages(cmap):
    """OS/2 code page bits for a face whose table predates them: as in Windows, the letters it maps imply them."""
    implied = {
        1: (0x148, 0x10C),
        2: (0x451, 0x42F),
        3: (0x3CB, 0x3A9),
        4: (0x130,),
        5: (0x5D0,),
        7: (0x173,),
        30: (0x2592,),
    }
    return 1 | sum(1 << bit for bit, letters in implied.items() if any(cmap.get(letter) for letter in letters))


@dataclass(frozen=True)
class ScaledWidths:
    """What a font says about whole pixels: those of its em, and those of its advances without its instructions."""

    # Whether the em is always to be rounded, by the flags of ``head``.
    whole_pixels: bool

    # Whether instructions may change advances, by the same flags.
    instructed: bool
    # ``LTSH``: the pixels per em from which a glyph's advance is the scaled one all the same.
    linear_from: dict[int, int]
    # ``hdmx``: the pixels per em, and the pixels of each glyph there.
    device: dict[int, dict[int, int]]

    @classmethod
    def read(cls, font: NumberedFont) -> "ScaledWidths":
        linear = dict(font["LTSH"].yPels) if "LTSH" in font else {}
        device = {}
        if "hdmx" in font:
            device = {pixels: dict(widths.items()) for pixels, widths in font["hdmx"].hdmx.items()}
        flags = font["head"].flags
        return cls(bool(flags & 8), bool(flags & 0x14), linear, device)


@dataclass(frozen=True)
class DesignMetrics:
    """The metrics of a face as DirectWrite reports them, in font units."""

    ascent: int
    descent: int
    line_gap: int
    # Positions are those above the baseline.
    underline: tuple[int, int]
    strikeout: tuple[int, int]
    monospaced: bool

    @classmethod
    def read(cls, font: NumberedFont) -> "DesignMetrics":
        os2, hhea = font["OS/2"], font["hhea"]
        (position, thickness), pitch = post_header(font)
        ascent, descent, gap = hhea.ascent, abs(hhea.descent), max(hhea.lineGap, 0)
        if os2.fsSelection & 0x80:  # USE_TYPO_METRICS
            ascent, descent, gap = max(os2.sTypoAscender, 0), max(-os2.sTypoDescender, 0), os2.sTypoLineGap
        elif os2.usWinAscent or os2.usWinDescent:
            spacing, ascent, descent = ascent + descent + gap, os2.usWinAscent, abs(os2.usWinDescent)
            gap = max(spacing - ascent - descent, 0)
        thickness = thickness or (font["head"].unitsPerEm + 7) // 14
        panose = os2.panose
        fixed = {0: 9, 2: 9, 4: 9, 3: 3, 5: 3}.get(panose.bFamilyType) == panose.bProportion
        return cls(
            ascent,
            descent,
            gap,
            (position, thickness),
            (os2.yStrikeoutPosition, os2.yStrikeoutSize if os2.yStrikeoutSize > 0 else thickness),
            fixed or bool(pitch),
        )


@dataclass(frozen=True)
class UprightMetrics:
    """What DirectWrite knows of the glyphs that stay upright in vertical text, in font units."""

    # Above and below the baseline, for a font without vertical metrics of its own.
    ascent: int
    descent: int
    # Heights of cells and what is free above the ink in them.
    cells: dict[int, tuple[int, int]]
    # The glyphs of other forms for vertical text.
    variants: dict[int, int]

    def cell(self, index: int, ink_top: int) -> tuple[int, int]:
        """The height of a glyph's cell, and how far its top is above the baseline."""
        if index not in self.cells:
            return self.ascent + self.descent, self.ascent
        height, free = self.cells[index]
        return height, free + ink_top

    @classmethod
    def read(cls, font: NumberedFont) -> "UprightMetrics":
        os2, cells = font["OS/2"], {}
        ascent, descent = os2.sTypoAscender, os2.sTypoDescender
        if ascent < 0:
            ascent, descent = os2.usWinAscent, os2.usWinDescent
        if "vmtx" in font and "vhea" in font:
            metrics = font["vmtx"].metrics
            cells = {at: tuple(metrics[name]) for at, name in enumerate(font.getGlyphOrder()) if name in metrics}
        return cls(ascent, abs(descent), cells, cls._variants(font))

    @staticmethod
    def _variants(font: NumberedFont) -> dict[int, int]:
        """Those that single substitutions of ``vert`` give, in the default language if the font has one."""
        table = font["GSUB"].table if "GSUB" in font else None
        if table is None or not (table.ScriptList and table.FeatureList and table.LookupList):
            return {}
        features = range(len(table.FeatureList.FeatureRecord))
        for record in table.ScriptList.ScriptRecord:
            if record.ScriptTag == "DFLT" and record.Script.DefaultLangSys is not None:
                features = sorted(record.Script.DefaultLangSys.FeatureIndex)
                break
        result, seen = {}, set()
        for index in features:
            feature = table.FeatureList.FeatureRecord[index]
            if feature.FeatureTag != "vert":
                continue
            for number in feature.Feature.LookupListIndex:
                if number in seen:
                    continue
                seen.add(number)
                for subtable in table.LookupList.Lookup[number].SubTable:
                    subtable = getattr(subtable, "ExtSubTable", subtable)
                    if subtable.LookupType == 1:
                        pairs = subtable.mapping.items()
                        result.update((old, new) for old, new in pairs if new < font.getGlyphCount())
        return result
