"""Type 1 fonts whose letters are lines without a width, which PostScript draws a pixel wide at any size.

A font has its outlines once for all sizes, so such a one has others for each size.
"""

from collections.abc import Sequence
from math import hypot
from threading import Lock

from .binary import FormatError, ResourceLimitError
from .budget import charge_bitmap_work
from .font import FontFace
from .postscript_outline import paints_touched
from .smoothing import GRAY_SAMPLES
from .transformed_font import pixels_per_em
from .type1_font import Type1Font

STEPS = 64  # In how many parts of a pixel sizes are told apart.
THINNEST = 1.5  # In font units.
SIZES = 16  # As many as stay in memory.
MAKING = Lock()  # For all fonts, as locks cannot be pickled and faces are.


class _Drawing:
    """Counts the work for what is being drawn, in the same units as a ``WorkClock``."""

    spend = staticmethod(charge_bitmap_work)


class ThinnestLines:
    """The faces of such a font by their sizes."""

    def __init__(self, font: Type1Font):
        self._font = font
        self._faces: dict[tuple[float, ...], FontFace] = {}

    def for_gdi(self, face: FontFace, matrix: Sequence[float], smoothing) -> FontFace:
        """The same as ``at`` for text of GDI, which gives large letters all samples that their outlines touch."""
        samples = GRAY_SAMPLES if smoothing else 1
        em = pixels_per_em(matrix[1], matrix[3], face.units_per_em)
        if paints_touched(em, samples) and not face.fills_outlines(matrix, smoothing):
            found = self.touching(face, matrix, samples)
            # Its lines may make the font's box large enough yet for letters that are filled like any other figure.
            if not found.fills_outlines(matrix, smoothing):
                return found
        return self.at(face, matrix)

    def touching(self, face: FontFace, matrix: Sequence[float], samples: int) -> FontFace:
        """The same as ``at`` for letters that have all samples that their outlines touch, so many a pixel."""
        em = pixels_per_em(matrix[1], matrix[3], face.units_per_em)
        # A line touches one more sample than it is wide. It needs some width yet to be left by whole font units.
        return self.at(face, matrix, max(1 - 1 / samples, THINNEST * em / face.units_per_em))

    def at(self, face: FontFace, matrix: Sequence[float], width: float = 1) -> FontFace:
        """The font for a matrix as ``OutlineFont`` has it, with lines so many pixels wide.

        It has the measures that ``face`` has for all sizes.
        """
        a, b, c, d = (float(value) * face.units_per_em * STEPS for value in matrix)
        across = hypot(a, c)
        lean, up = ((a * b + c * d) / across, abs(a * d - b * c) / across) if across else (0, 0)
        # Letters of less than a pixel have lines of their own size.
        size = max(round(across), STEPS), round(lean), max(round(up), STEPS)
        key = *size, width
        with MAKING:
            scale = [value / STEPS / face.units_per_em for value in size]
            found = self._faces.pop(key, None) or self._made(face, scale, width)
            self._faces[key] = found
            if len(self._faces) > SIZES:
                self._faces.pop(next(iter(self._faces)))
        return found

    def _made(self, face: FontFace, scale: Sequence[float], width: float) -> FontFace:
        try:
            made = FontFace(self._font.as_opentype(_Drawing, scale, width))
        except ResourceLimitError:
            raise
        except FormatError:
            return face  # The lines are so wide for their letters that they lead further than a font goes.
        made.ascent, made.descent, made.average_width = face.ascent, face.descent, face.average_width
        return made
