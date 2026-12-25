"""What GDI makes of the characters of a string that GDI+ has made glyphs of."""

from collections.abc import Sequence
from dataclasses import replace
from math import cos, radians, sin

from ..bidi import reorders
from ..complex_text import has_complex
from ..constants import ETO_RTLREADING, TA_BASELINE
from ..font import FontFace
from ..objects import FontRequest, UnicodeText
from ..raster import RasterContext
from ..text import FontCollection

SPACES = " \t\u3000"
NO_CHARACTER = "\uffff"
HIGHEST = 256  # The tallest font that words are laid out in here.


def _whole(face: FontFace, index: int) -> bool:
    """Whether most of a glyph is between the ascent and the descent. GDI draws nothing of it beyond them."""
    bottom, top = face.ink_heights[index]
    return min(top, face.ascent) - max(bottom, -face.descent) >= 0.75 * (top - bottom)


class Shaper:
    """Tells whether GDI draws the characters of a word as GDI+ does, which has rules of its own for many scripts."""

    def __init__(self, fonts: FontCollection):
        self.fonts = fonts
        self.context: RasterContext | None = None
        self.request: FontRequest | None = None

    def draws(
        self,
        request: FontRequest,
        face: FontFace,
        text: str,
        start: tuple[int, int],
        steps: Sequence[int],
        glyphs: Sequence[tuple[int, float, float]],
        *,
        backward: bool,
    ) -> bool:
        """Whether text at a place, with a width for each character, has these glyphs at about these places."""
        if NO_CHARACTER in text:
            return False
        glyphs = [glyph for glyph in glyphs if glyph[0] in face.ink_spans]
        # GDI turns to other fonts for what a face lacks, and has ways of its own with controls and symbols.
        indices = [face.cmap.get(ord(character), 0) for character in text]
        controls = any(character < " " or "\x7f" <= character <= "\x9f" for character in text)
        special = controls or self.fonts.symbolic(face) or reorders(text, False) or has_complex(text, face, True)
        if all(indices) and not (backward or special):
            return sorted(index for index in indices if index in face.ink_spans) == sorted(
                index for index, *_ in glyphs
            )
        angle, scale = radians(request.escapement / 10), min(1, HIGHEST / max(1, abs(request.height)))
        across, down = cos(angle) * scale, -sin(angle) * scale
        own = sorted(
            (index, (x - start[0]) * across + (y - start[1]) * down, (y - start[1]) * across - (x - start[0]) * down)
            for index, x, y in glyphs
        )
        request = replace(request, height=round(request.height * scale), escapement=0, orientation=0)
        drawn = self._drawn(request, face, text, [round(step * scale) for step in steps], backward)
        near = max(1.5, abs(request.height) / 20)
        return len(own) == len(drawn) and all(
            index == other and abs(x - left) <= near and abs(y - top) <= near
            for (index, x, y), (other, left, top) in zip(own, drawn, strict=True)
        )

    def _drawn(self, request: FontRequest, face: FontFace, text: str, steps, backward: bool) -> list:
        """The glyphs with ink that GDI draws, with a number that no glyph has for those of other fonts or cut off."""
        if self.context is None:
            self.context = RasterContext(1, 1, trace_calls=False, fonts=self.fonts)
            self.context.set_text_alignment(TA_BASELINE)
        if self.request != request:
            font, self.request = self.context.create_font(request), request
            self.context.select_object(font)
        options = ETO_RTLREADING if backward else 0
        layout, _ = self.context.prepare_text(
            {"text": UnicodeText(text), "x": 0, "y": 0, "options": options, "advances": tuple(steps)}
        )
        drawn = []
        for x, y, glyph in layout.glyphs:
            own = getattr(glyph.path_source, "data", face.data) == face.data
            if not own or glyph.index in face.ink_spans:
                whole = own and _whole(face, glyph.index)
                drawn.append((glyph.index if whole else -1, x, y))
        return sorted(drawn)
