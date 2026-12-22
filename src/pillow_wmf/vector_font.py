"""Windows vector (stroke) fonts: scaling, stroke placement and simulated styles.

A vector FNT glyph is a list of strokes on the font's design grid, with y
down from the top of the cell and the baseline at the font's ascent. GDI
realizes a vector face as follows:

* **Scale.** A positive height ``h`` scales the design cell (its pixel
  height) to ``h`` device pixels; a negative height scales the character
  height (cell less internal leading) to ``-h``; zero is a 16 pixel
  character height. Under GM_COMPATIBLE the horizontal scale is the vertical
  one times the font's vertical over horizontal resolution, so a font
  digitized for non-square pixels keeps its aspect on a square device. Each
  axis maps the requested height by its own scale, so an anisotropic page
  stretches the glyphs. A requested width scales the font's average width
  to it instead; over an average width of zero the font cannot be realized
  and its text draws nothing. Of several fonts of one name, weight, slant
  and charset GDI takes the one whose pitch and family suit the request
  best, then the first in the module.
* **Metrics.** The cell is ``h`` pixels high and the ascent is the design
  ascent scaled and rounded half up; the descent is the rest.
* **Advances.** Each glyph advances by its scaled width truncated to 28.4
  and rounded half up to whole pixels. GDI derives that horizontal scale
  from the vertical one in single precision, so an exact half on the design
  grid can round down.
* **Strokes.** Each point is placed in 28.4 device units from the glyph's
  cell origin on the baseline: the design offset times the font
  transform's scale times 16, in single precision, truncated toward zero.
  The x scale applies the font's aspect in single precision, and a page
  scale divides out of it and multiplies back in, so it can lie a unit in
  the last place below the exact scale. A point is held within the glyph's cell: no further right than the
  start of its last pixel column, and no lower than one pixel above the
  scaled bottom of the design cell. Strokes are cosmetic lines in the text
  colour; the pen, brush and mix mode do not apply.
* **Bold.** A weight more than 150 above the face's draws every stroke again
  one design unit along the font's x axis: the font transform maps the
  unit to the device in single precision, and the second strike lies at
  that vector, each axis truncated to 28.4. Where the vector's length
  rounds to a pixel or less, the strike lies one whole pixel along its
  direction instead: each axis of the unit vector floored to 28.4 and
  rounded half up, a diagonal keeping only its x. Upright, that is the
  horizontal scale truncated to 28.4, or exactly one pixel right. The
  second strike is rasterized on its own and may reach that far right in
  the cell. TEXTMETRIC's overhang is the offset rounded to whole pixels.
  Advances are unchanged.
* **Italic.** Each point moves right by half its distance in design units
  above the bottom of the cell, rounded down to a whole unit, before
  scaling; such points are not held within the cell horizontally. Advances
  are unchanged.
* **Background.** An opaque run covers the scaled design cell, widened to
  whole pixels above and below the baseline, across the run's advances. It
  reaches further right for italic by half the cell height in design
  units, scaled, truncated, plus one pixel; bold adds its overhang and one
  more pixel to that. Upright bold reaches one pixel further, or one pixel
  past where any glyph's first strike passes its own advance if that is
  more.
* **Decorations.** Underline and strikeout are rules one pixel thick, two
  for bold, across the run's advances. The underline starts two design units
  below the baseline and the strikeout a third of the character height
  above it, each scaled and rounded half up.
* **Turned text.** An escapement equal to the orientation turns the run.
  The placement matrix maps layout offsets (x along the baseline, y down) to
  device offsets: exact at right angles, otherwise through GDI's table sine
  and cosine (single-precision ones under GM_ADVANCED). Away from 0 and 180
  degrees the pen advances by each glyph's scaled width truncated to 28.4,
  not by whole pixels; each glyph origin is the reference point plus the pen
  position turned through the escapement's 16.16 sine and cosine, rounded
  to a whole pixel. Off the right angles a GM_COMPATIBLE run instead works
  in 28.4 from the reference point's exact device position, keeping a
  requested width unrounded. Its ascent and descent are the design lengths times the
  single-precision length of the table-turned scale vector, truncated (as
  TEXTMETRIC reports them on a 1/16 pixel page). The lift to the baseline
  turns through the single sine and cosine, the pen through the table
  ones, each axis rounded half away from zero; each glyph lies at their sum
  rounded half up to a whole pixel. The pen is the exact sum of the
  preceding scaled widths and the 16.16 character and break extra. The run's extent is the pen's end, or the last glyph
  cell's end if further, rounded to a whole 28.4 length; TA_RIGHT and
  TA_CENTER move the run back along the escapement by it or by half of it.
  The opaque box spans the turned ascent and descent across the run and
  the extent along it. On an anisotropic page the run is laid out so at
  the smaller axis's scale, and its pen and strokes stretch through the
  page before rounding. The extent is the length of the stretched pen's
  end; the ascent and descent are the design lengths times the
  single-precision length of the page-stretched turned vertical,
  truncated to 28.4. Each length splits onto the axes through the unit
  vector of the stretched baseline or vertical, rounded half away from
  zero. Its rules' whole-pixel terms round after the stretch. Paired
  (ETO_PDY) advances lay the run out as GDI lays out glyphs turned apart
  from it (below), with the glyph baseline along the escapement: the
  glyph origins and per-glyph rules, the opaque box bounding the glyph
  cells lifted by their rises, alignment and the current position.
  Explicit advances place the run as GDI's text engine places them
  (below). Each stroke coordinate sums its
  matrix terms, each truncated toward zero in 28.4. Only a matrix that keeps
  the axes holds points within the placed cell, as upright text does.
* **Explicit advances.** A run turned with its glyphs off the right
  angles, or under a transform that turns or shears it, is placed by the
  logical sums of its advances: each glyph's pen is the sum of those
  before it times a logical unit's 28.4 device length along the glyph
  baseline, in single precision and rounded half away from zero. That
  length is the layout scale times the baseline's own scale on a page,
  and under a transform the inverse of the baseline's unit vector's
  logical length through the inverse transform. The glyph lies that far
  along the baseline's unit vector from the start, each axis rounded half
  away from zero, then rounds half up to a pixel. The start is the
  reference point less the ascent or descent vector; TA_RIGHT moves it
  back by the run's end vector, TA_CENTER by half of it, each axis
  truncated. The opaque box spans, along the baseline, from the least pen
  to the furthest glyph cell end (pen, advance and the bold and italic
  overhang) or the run's end, and across it from the ascent to the
  descent; each corner sums its two terms along the unit vectors, each
  rounded half away from zero.
* **GM_ADVANCED.** The run is laid out in logical units: the requested
  height over the design height scales both axes, without the font's
  aspect, and advances stay in 28.4. The placement matrix is the escapement's
  turn followed by the world and page transform, about the reference point's
  exact 28.4 device position. Off the right angles a glyph origin's offset
  turns in logical units through the escapement's 16.16 sine and cosine,
  truncates to 28.4, and then maps through the world and page transform.
  A transform that only scales, equally and unreflected, instead keeps the
  GM_COMPATIBLE layout of a slanted run in device units: its strokes turn
  through the table sine and cosine, and the run places its glyphs, box
  and rules as GM_COMPATIBLE does, its logical scale times the
  transform's. Any other transform turns the strokes of a run off the
  right angles through the table sine and cosine composed with it in
  single precision. Its logical ascent and descent are each design length
  times the single-precision length of the turned vertical mapped to the
  device, truncated to 28.4 there and mapped back, rounded half up; they
  place the baseline and bound the opaque box. A GM_COMPATIBLE run under
  a world transform that turns or shears is laid out as under GM_ADVANCED,
  but keeping the font's aspect. Without explicit advances,
  a run whose font transform lies off the axes places its glyphs as GDI's
  text engine does: from the 28.4 reference point less the
  font's ascent (TA_TOP) or descent (TA_BOTTOM) vector, the driver's
  height measured along the transform's image of a design unit up and
  truncated to 28.4, turned by that image's unit vector and rounded half
  away from zero, each glyph lies at the half-up rounded sum of the
  preceding glyphs' advance vectors, each design width times the image of
  a design unit along x in single precision. Character extra, rounded
  half away from zero in 28.4 along the baseline (a logical unit measured
  there through the inverse transform), follows each glyph whose advance
  it leaves positive, and the break extra, rounded so and divided toward
  zero, follows each break, both along the baseline's unit vector.
  TA_RIGHT moves every glyph
  back by the rounded sum of all of them, TA_CENTER by half of it toward
  zero, and each position then rounds half up to a pixel. Its opaque box
  is a 28.4 parallelogram from the aligned start: along the baseline's
  unit vector from zero to the run's rounded length (the rounded sum's
  single-precision length) plus the bold and italic overhang past the last
  advance, and along the vertical's unit vector from the driver's ascent
  to its descent, each term rounded half away from zero. Each rule is one
  parallelogram from the aligned start rounded to a pixel, offset by the
  driver's rule position and spanning its thickness (one design unit, two
  for bold), each mapped through the image of a design unit down and
  rounded half up to whole pixels, along the rounded sum. The driver puts
  the underline at max(-(s // 2) - 1, (s + 1) // 2 - descent) design units
  above the baseline, s the pixel height over 12 (at least 1), and the
  strikeout at (ascent - internal leading + 2) // 3. Otherwise
  TA_CENTER moves the run back by half its length mapped to the device,
  truncated toward zero to 28.4, and each glyph's offset maps from the
  run's start.
* **Reflected pages.** A GM_COMPATIBLE run on a page reflected in one axis
  is drawn unreflected, its escapement and orientation negated; reflected
  in both, it is drawn as on an unreflected page.
* **Reflected font scales.** A metafile record's font scales replace the
  page's in GDI's font transform, which keeps their signs and then maps
  through the world-to-device transform, page reflection included. An
  upright run's strokes reflect per axis by the product of the two signs:
  each point is the upright one negated, since the driver truncates toward
  zero, and is held one pixel inside the reflected cell: no further right
  than one pixel left of the origin where x reflects, no lower than one
  pixel above the ascent where y reflects. Its pens step the other way
  along a reflected axis by the same advances. GDI places such a run
  through its simple box, the cell rounded out to whole pixels, only where
  the world-to-device transform scales without reflecting; the box then
  stays upright and the reflected glyphs show only within it. Otherwise
  the general box takes one pixel more at the run's device end and
  reflects with the run about the reference point.
* **Turned backgrounds.** At right angles the opaque box also covers its
  far edge along the run. At other angles each corner is the reference point
  plus the turned offset to the baseline, the turned offset across it and
  the turned offset along it, each truncated toward zero in 28.4; under
  GM_ADVANCED their sum maps through the world and page transform and
  floors to 28.4. A run whose escapement is a right angle or zero instead
  places each corner through the placement matrix, each term rounded to
  28.4.
* **Orientation apart from the escapement.** Each glyph turns by the
  orientation while the run advances along the escapement. A GM_COMPATIBLE
  height keeps its exact scale rather than whole pixels. Laid out on the
  device, the run follows GDI's engine. The font driver's matrix turns
  the scales through GDI's table sine and cosine. From it come the glyph
  baseline's and vertical's single-precision unit vectors, the ascent and
  descent (their design lengths along the vertical, truncated to 28.4)
  and each glyph's 28.4 advance, whole pixels where the baseline lies
  along the x axis. The escapement's unit vector is split between baseline
  and vertical in single precision. It is the table sine of the device
  angle (3600 less the escapement, in tenths of a degree, taken to single
  precision) and of that angle plus 90 degrees, normalized; the table's
  interpolation is not symmetric, so this can differ in the last bit from
  the escapement's own sine and cosine and move a reported extent by a
  logical unit; along the glyph baseline, or against it, GDI takes the
  baseline's own unit vector instead, wholly along it. A glyph reaches along the escapement to the ellipse inscribed
  in its cell: half its advance along its baseline, and its ascent or
  descent, padded by a sixteenth of the ascent, across it. Each radius is
  computed in single precision and rounded half away from zero to 28.4.
  The pen moves by the radius behind each glyph to its centre, then by the
  radius ahead and any spacing (character extra and break extra, scaled as
  for upright text); explicit advances instead set the pen to their
  rounded running sum. A glyph's cell origin is the run's start plus its
  centre along the escapement, each axis rounded half away from zero, less
  half its advance vector, truncated. Paired (ETO_PDY) advances add the
  rounded running sum of the y advances along the glyph's vertical, each
  axis rounded half away from zero. The start is the reference point less
  the ascent (TA_TOP) or descent (TA_BOTTOM) along the vertical, each axis
  rounded half away from zero; TA_RIGHT and TA_CENTER move it back by the
  run's end vector or half of it, truncated. A requested width scales the
  glyphs across as it does upright text. Each glyph draws at its origin
  rounded to a whole pixel; where it is turned by a right angle each
  stroke point, italic included, is held within its cell. The opaque box
  bounds the glyph cells in the glyphs' own frame: along the baseline from
  each centre's rounded projection less half the advance and 4/16 pixel,
  to the advance plus 4/16 pixel and the italic and (off the right angles)
  bold overhang; across it, from the descent to the ascent past each
  centre's rounded projection and lift. Each corner sums its two terms
  along the unit vectors, each rounded half away from zero. At right
  angles the box instead fills whole pixels about the start's nearest
  pixel corner, outward to cover each extent and one pixel further at the
  far end along the baseline, and glyph ink outside it is not drawn.
  The glyphs stay upright on a reflected page while the run advances
  along the escapement as the page maps it: reflected vertically, the
  escapement and orientation negate; reflected across, the escapement
  reflects across (1800 less it) and the orientation negates; reflected
  both ways, the escapement turns half round. A run half a turn from its
  glyphs goes against them on every page instead. TA_UPDATECP moves the 28.4 current position by the
  run's end vector, and the next run starts there; the logical current
  position is the device pixel it lies in. TA_RIGHT moves it back to the
  run's start instead, and TA_CENTER leaves it. Under a GM_ADVANCED
  transform, or on an anisotropic page (realized at the smaller axis's
  scale), the driver's matrix carries the transform or page stretch too,
  and the layout above runs on the device: the escapement's table vector
  maps through it before it is normalized, and its mapped length turns
  the logical spacing and explicit advances into device 28.4, each rounded
  half away from zero. Paired y advances, and spacing along the glyph
  baseline itself, scale instead by a logical unit's device length along
  the glyph's own vertical or baseline: the scale itself where the page
  scales both axes equally, otherwise the inverse of the unit vector's
  logical length through the inverse transform, in single precision.
  Underline
  and strikeout are a parallelogram per glyph from its pixel origin: the
  driver's rule offset and thickness, whole-pixel vectors as for slanted
  runs, and along the glyph baseline's unit vector its advance plus the
  bold and italic overhang, each axis rounded half away from zero.
* **Turned styles.** Italic shears before turning and is not held within the
  cell horizontally. Under a GM_ADVANCED transform that does more than
  scale, an opaque bold run reaches its whole-pixel offset past its end. A GM_COMPATIBLE turned run's
  background does not extend for bold ink. Rules are drawn as upright ones,
  through the placement, where the baseline runs along a device axis.
  Along a baseline slanted on the device, whether by the escapement or a
  GM_ADVANCED transform, each rule is one parallelogram along the run from
  the first glyph's pixel origin, built in device pixels: the rule's
  height above the baseline, along the downward normal turned through
  GDI's table sine and cosine and mapped by the page stretch or the
  logical-to-device transform, rounds half up to whole pixels, as does its
  thickness (the vertical scale, twice it for bold); its length is the sum
  of the design widths times the scale vector's single-precision length
  through the table sine and cosine (or the explicit advances), plus the
  spacing, turned through the single-precision sine and cosine, mapped
  the same way and rounded half up to 28.4.

A metafile records a turned or slanted run's advances as the differences
of GetTextExtentExPoint's prefix extents: the font driver's 28.4 pen after
each glyph, with any spacing, times the single-precision reciprocal of
sixteen times a logical unit's device length along the escapement,
rounded half away from zero; under a world transform the conversion
uses a logical unit's length along the device baseline, as explicit
advances do. Its bounds are the opaque box's, widened by two pixels as
for any parallelogram; a run under a turning or shearing transform
counts as one even where its box lies square on the device.

GDI sends a run to the language pack unless it carries glyph indices,
ETO_IGNORELANGUAGE or ETO_PDY, or the DC has character extra, and only
when a character needs it: always for complex characters, for ASCII
digits under ETO_NUMERICSLOCAL, and for neutrals (punctuation, spaces,
symbols) when the DC's mirroring differs from the reading order
(ETO_RTLREADING or TA_RTLREADING). ``text_encoding.language_flags``
classifies each character. A run turned apart from its escapement that
the language pack takes is measured as GetTextExtentExPoint does, break
extra included, and drawn with the differences of those prefix extents
as explicit advances (explicit advances given to the call pass
through). The rounding of those whole logical advances moves glyphs and
box edges by fractions of a pixel from where the run's own pen would
put them. Any other run draws as on a left-to-right DC, mirrored.

The language pack lays the run out as one paragraph, right to left where
mirroring and reading order differ (``bidi.visual_runs``):
trailing and enclosed neutrals take the paragraph's direction and the
run is reordered. An upright run in several parts is placed as in any
face: each part from the run's start by MulDiv(offset, end, W). Glyphs read right to left advance by their character
widths, others by the measured advances; explicit advances replace both,
and then a glyph read right to left draws its own width short of its
cell's far end, a lead before a part's first glyph drawn as the font's
blank glyph. A turned run reordered into one part is drawn in one call
under the run's alignment and background mode.

A turned run that splits into several levels is drawn in parts. The
language pack draws a space of the run's width W under the run's
alignment, which paints the background and carries the rules, measures
the run's end vector as the current position that space leaves from the
logical origin, floored, and draws each part transparently from the
start by MulDiv(offset, end, W). W sums the parts' explicit advances,
or else the right-to-left parts' advances and, for each other part, the
width GetTextExtentExPoint reports for it alone: the span of its cells
in the glyphs' frame, without bold, over a logical unit's device length
along the glyph baseline, so that neither a world transform nor a
stretched page changes it. Character widths are GetCharWidth's, in
logical units of the font as GM_ADVANCED realizes it where text lays
out so. Under TA_UPDATECP the run starts at the logical current
position and leaves it where the space, drawn from there, leaves it:
the device pixel its 28.4 position lies in (unmoved for TA_CENTER).

A recording DC on a right-to-left layout reports a run's box as it lies
on the reference device mirrored about that device's width. For a run
turned apart from its escapement that the language pack draws, the
metafile DC accumulates bounds only from the language pack's space of
width W: its cell at the reference point under the alignment the DC
holds, whatever the background mode, laid out as the DC draws it (on a
mirrored DC, with the angles reflected). On a mirrored DC the recorded
advances are the language pack's, glyphs read right to left taking
their character widths. Under TA_UPDATECP the language pack leaves the
current position as when drawing. A lone glyph read right to left draws at the far end of its
cell whether or not the run reorders.

A run in several parts whose advances come to nothing starts every part at
the run's start. Where they come to less, the language pack's space covers
the glyph cells instead: from the pen before the last glyph, where that lies
behind the start, to a unit past the furthest cell end.

Control characters shape as in raster faces (see :mod:`pillow_wmf.bitmap_font`).
Other complex characters are refused in runs turned apart from their
escapement, which GDI shapes or draws with a system fallback face.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
from math import ceil, cos, floor, hypot, radians, sin

from .binary import ResourceLimitError
from .bitmap_font import (
    DEFAULT_HEIGHT,
    BitmapFontFace,
    CodedGlyphs,
    UnrealizedFont,
    font_break_character,
    font_characters,
    font_codepage,
    pitch_family_cost,
)
from .font import Glyph, GlyphCache, StrokedPath, simulates_bold
from .gdi_math import sincos_degrees
from .mapping import rounded
from .numeric import efloat_sqrt, float32
from .stroke import cosmetic_line
from .text_encoding import BLANK_CONTROLS

# The underline's top, in design units below the baseline.
UNDERLINE_DEPTH = 2


def _layout_length(mapping, vector):
    """A logical unit's device length along a device unit vector, under a linear ``mapping``.

    The scale itself on a page that scales both axes equally; otherwise the
    inverse of the vector's logical length, through the inverse mapping in
    single precision.
    """
    m11, m12, m21, m22 = mapping
    if not m12 and not m21 and abs(m11) == abs(m22):
        return float32(abs(m11))
    determinant = m11 * m22 - m12 * m21
    x = float32(float32(float32(m22 / determinant) * vector[0]) + float32(float32(-m21 / determinant) * vector[1]))
    y = float32(float32(float32(-m12 / determinant) * vector[0]) + float32(float32(m11 / determinant) * vector[1]))
    return float32(1 / float32(efloat_sqrt(float32(float32(x * x) + float32(y * y))) * 0.0625)) / 16


class VectorFontFace(BitmapFontFace):
    """The vector fonts of one face; a ``FontCollection`` face like ``BitmapFontFace``."""

    vector = True

    def font_for(self, pitch_and_family=0):
        """The font GDI's mapper takes: they differ to it only by pitch and family, then by module order."""
        return min(self.strikes, key=lambda font: pitch_family_cost(font, pitch_and_family))

    def realize(
        self,
        request,
        scale,
        *,
        missing_glyph="notdef",
        advanced=False,
        aspect=1,
        codepage=None,
        compatible=False,
        reflect=None,
    ):
        """Realize for a device scale; ``codepage`` decodes the font's bytes (its charset's).

        Under GM_ADVANCED, ``advanced`` is the world-to-device linear transform
        ``(m11, m12, m21, m22)``: the strike is laid out in logical units and
        placed through it. ``compatible`` lays a GM_COMPATIBLE run out through
        a turning or shearing transform the same way, keeping the font's aspect.
        ``reflect`` holds the signs ``(x, y)`` an upright GM_COMPATIBLE run's
        font transform takes on the device, where its font scales and the
        page reflect it.
        """
        if missing_glyph not in ("error", "notdef"):
            raise ValueError("Missing-glyph policy must be 'error' or 'notdef'")
        if advanced is True:
            raise ValueError("GM_ADVANCED vector text needs its world-to-device transform")
        font = self.font_for(request.pitch_and_family)
        sx, sy = (Fraction(value) for value in scale) if not advanced else (Fraction(1), Fraction(1))
        stretch = slant = None
        if (
            not advanced
            and sx != sy
            and request.escapement % 900
            and not (request.escapement - request.orientation) % 3600
        ):
            # A slanted run is laid out at the smaller axis's scale, then
            # stretched through the page.
            least = min(sx, sy)
            slant = (sx / least, sy / least)
            sx = sy = least
        if not advanced and sx != sy and (request.escapement - request.orientation) % 3600:
            # Glyphs turned apart from the escapement are laid out at the
            # smaller axis's scale, then stretched through the page.
            least = min(sx, sy)
            stretch = (sx / least, 0, 0, sy / least)
            sx = sy = least
        character = font.pixel_height - font.internal_leading

        def height_scale(axis):
            # The requested height mapped along one device axis.
            if request.height > 0:
                if (request.escapement - request.orientation) % 3600 and request.height * axis >= 1:
                    return Fraction(request.height * axis) / font.pixel_height
                return Fraction(max(1, rounded(request.height * axis)), font.pixel_height)
            if request.height < 0:
                return Fraction(max(1, rounded(-request.height * axis)), character)
            return Fraction(DEFAULT_HEIGHT, character)

        vertical = height_scale(sy)
        if advanced:
            # Logical units, with no correction for the font's aspect.
            vertical = Fraction(
                request.height or DEFAULT_HEIGHT, font.pixel_height if request.height > 0 else character
            )
            vertical = abs(vertical)
        if request.width:
            if font.average_width <= 0:
                raise UnrealizedFont("A requested width over a vector font's zero average width")
            if request.escapement % 900 and (request.escapement - request.orientation) % 3600 == 0:
                # A slanted run keeps the requested width unrounded.
                horizontal = Fraction(abs(request.width) * sx) / font.average_width
            else:
                horizontal = Fraction(rounded(abs(request.width) * sx), font.average_width)
            advance_scale = horizontal
        elif advanced:
            horizontal = advance_scale = vertical
            if compatible:
                # GM_COMPATIBLE keeps the font's aspect through a world transform.
                horizontal = advance_scale = vertical * Fraction(font.vertical_resolution, font.horizontal_resolution)
        stroke_scale = None
        if not request.width and not advanced:
            across = height_scale(sx)
            horizontal = across * Fraction(font.vertical_resolution, font.horizontal_resolution)
            # Single precision, then one double-precision scaling by the aspect.
            single = float32(across) * font.vertical_resolution / font.horizontal_resolution
            advance_scale = Fraction(float32(single))
            # The font transform's x scale: the aspect applied in single precision.
            # A page scale divides out of it and multiplies back in.
            stroke_scale = float32(float32(float32(across) * font.vertical_resolution) / font.horizontal_resolution)
            if sx != 1:
                page = float32(float(sx))
                stroke_scale = float32(float32(stroke_scale / page) * page)
        bold = simulates_bold(self.weight, request.weight, outline=False)
        italic = bool(request.italic) and not self.italic
        decorated = bool(request.underline), bool(request.strikeout)
        escapement = request.escapement % 3600
        orientation = request.orientation % 3600
        oriented = None
        if escapement != orientation:
            oriented = (escapement, orientation, bool(advanced))
            matrix = _orientation_matrix(orientation)
            similar = similarity(advanced) if advanced else None
            if similar is not None:
                # Under a GM_ADVANCED transform that scales equally, perhaps
                # turning too, the run is laid out at the device scale and
                # only turned by the transform.
                k, turn = similar
                vertical, horizontal, advance_scale = vertical * k, horizontal * k, advance_scale * k
                advanced = turn
            if stretch is not None:
                advanced = stretch
            if advanced and tuple(advanced) != (1, 0, 0, 1):
                # Laid out in logical units, then mapped to the device.
                m11, m12, m21, m22 = (float(value) for value in advanced)
                c11, c12, c21, c22 = matrix
                matrix = (
                    c11 * m11 + c12 * m21,
                    c11 * m12 + c12 * m22,
                    c21 * m11 + c22 * m21,
                    c21 * m12 + c22 * m22,
                )
                oriented = (*oriented, tuple(advanced))
            advanced = None
        elif escapement % 900 and not advanced:
            # A run turned off the axes draws its strokes through GDI's table
            # sine and cosine, as glyphs turned apart from it do.
            matrix = _orientation_matrix(escapement)
            if slant is not None:
                c11, c12, c21, c22 = matrix
                matrix = (c11 * float(slant[0]), c12 * float(slant[1]), c21 * float(slant[0]), c22 * float(slant[1]))
        else:
            matrix = _placement(escapement, advanced)
            if escapement % 900 and advanced and _isotropic(advanced):
                # Under a transform that only scales, strokes turn through the
                # table sine and cosine as under GM_COMPATIBLE.
                matrix = tuple(value * float(advanced[0]) for value in _orientation_matrix(escapement))
            elif escapement % 900 and advanced:
                # Otherwise the table turn composes with the transform in
                # single precision.
                c11, c12, c21, c22 = _orientation_matrix(escapement)
                m11, m12, m21, m22 = (float32(value) for value in advanced)
                matrix = (
                    float32(c11 * m11 + c12 * m21),
                    float32(c11 * m12 + c12 * m22),
                    float32(c21 * m11 + c22 * m21),
                    float32(c21 * m12 + c22 * m22),
                )
        if codepage is None:
            codepage = font_codepage(self.charset)
        metrics = None
        if advanced and oriented is None and not _isotropic(advanced):
            metrics = _transformed_metrics(font, vertical, escapement, advanced)
        key = (
            id(font),
            vertical,
            horizontal,
            advance_scale,
            bold,
            italic,
            decorated,
            matrix,
            oriented,
            slant,
            codepage,
            missing_glyph,
            reflect,
            stroke_scale,
            advanced and tuple(advanced),
        )
        realized = self._sizes.get(key)
        if realized is None:
            if len(self._sizes) >= 32:
                self._sizes.pop(next(iter(self._sizes)))
            realized = self._sizes[key] = VectorStrike.build(
                font,
                vertical,
                horizontal,
                advance_scale,
                bold=bold,
                italic=italic,
                underline=decorated[0],
                strikeout=decorated[1],
                codepage=codepage,
                symbol=self.symbol,
                missing_glyph=missing_glyph,
                matrix=matrix,
                stroke_scale=stroke_scale,
                fractional=bool(advanced) or bool(escapement % 1800) or oriented is not None,
                transform=advanced or None,
                oriented=oriented,
                slant=slant,
                metrics=metrics,
                scripted=self.scripted,
                reflection=reflect,
            )
        return realized


@dataclass
class VectorStrike(CodedGlyphs):
    """A realized vector font, placed like ``BitmapRaster``.

    Glyph masks are its strokes rasterized relative to the cell origin on
    the baseline: cosmetic lines are unchanged by whole-pixel translation.
    """

    font: object
    vertical: Fraction
    horizontal: Fraction
    advance_scale: Fraction
    ascent: int
    descent: int
    opaque_cell: tuple[int, int]
    cmap: dict[int, int]
    break_character: int
    symbol: bool = False
    missing_glyph: str = "notdef"
    decorations: tuple[tuple[int, int], ...] = ()
    bold: bool = False
    italic: bool = False
    matrix: tuple | None = None
    fractional: bool = False
    transform: tuple | None = None
    # (escapement, orientation, GM_ADVANCED) of a run whose glyphs turn
    # apart from the direction it advances in, then the transform or page
    # stretch its layout maps through, if any.
    oriented: tuple | None = None
    # Each rule's height above the baseline in pixels, underline first.
    rules: tuple = ()
    # The page stretch ``(x, y)`` a slanted run laid out at the smaller
    # axis's scale maps through, if any.
    slant: tuple | None = None
    # Each rule's position above the baseline in design units, as the font
    # driver reports it, underline first.
    rule_positions: tuple = ()
    # The font transform's single-precision x scale, where it differs from
    # the horizontal scale's.
    stroke_scale: float | None = None
    codepage: int = 1252
    scripted: bool = False
    # The signs (x, y) of the font transform of an upright run its font
    # scales and the page reflect, if any.
    reflection: tuple | None = None
    _glyphs: GlyphCache = field(default_factory=GlyphCache, repr=False)
    _language_pack_codes: dict[str, int] | None = field(default=None, repr=False)

    @classmethod
    def build(
        cls,
        font,
        vertical,
        horizontal,
        advance_scale,
        *,
        bold,
        italic,
        underline,
        strikeout,
        codepage,
        symbol,
        missing_glyph,
        matrix=None,
        fractional=False,
        transform=None,
        oriented=None,
        slant=None,
        metrics=None,
        stroke_scale=None,
        scripted=False,
        reflection=None,
    ):
        cmap = font_characters(font, codepage, symbol)
        break_character = font_break_character(font, codepage, symbol)
        thickness = 1 + int(bold)
        decorations, rules = [], []
        if underline:
            rules.append(-UNDERLINE_DEPTH * vertical)
            decorations.append((-floor(UNDERLINE_DEPTH * vertical + Fraction(1, 2)), thickness))
        if strikeout:
            above = Fraction(font.ascent - font.internal_leading, 3) * vertical
            rules.append(above)
            decorations.append((floor(above + Fraction(1, 2)), thickness))
        height = rounded(font.pixel_height * vertical)
        ascent = floor(font.ascent * vertical + Fraction(1, 2))
        if metrics is not None:
            ascent, descent = metrics
            height = ascent + descent
        above = font.ascent * vertical
        below = (font.pixel_height - font.ascent) * vertical
        return cls(
            font,
            vertical,
            horizontal,
            advance_scale,
            ascent,
            height - ascent,
            (ceil(above), ceil(below)) if metrics is None else metrics,
            cmap,
            break_character,
            symbol,
            missing_glyph,
            tuple(decorations),
            bold,
            italic,
            matrix,
            fractional,
            transform,
            oriented,
            tuple(rules),
            slant,
            _rule_positions(font, underline, strikeout),
            stroke_scale,
            codepage=codepage,
            scripted=scripted,
            reflection=reflection,
        )

    @property
    def background_cell(self):
        return self.opaque_cell

    @property
    def italic_overhang(self):
        """TEXTMETRIC's italic overhang: half the cell height less one."""
        return (self.ascent + self.descent - 1) // 2 if self.italic else 0

    @property
    def bold_shift(self):
        """How far right simulated bold draws its second strike, in 28.4.

        One design unit, scaled and truncated; a whole pixel where that rounds
        to one pixel. Under a GM_ADVANCED transform the unit is measured on
        the device, along its x axis.
        """
        if not self.bold:
            return 0
        unit = int(self.horizontal * self._device_x() * 16)
        return 16 if (unit + 8) >> 4 <= 1 else unit

    @property
    def bold_step(self):
        """The second strike's device offset in 28.4.

        The font transform maps a design unit along x to the device in
        single precision. Where its length rounds to a pixel or less, the
        strike lies a whole pixel along that vector's direction, each axis
        of the unit vector floored to 28.4 and rounded half up, and a
        diagonal step keeps only its x. Otherwise the strike is the mapped
        unit, each axis truncated toward zero.
        """
        if self.matrix is None:
            m11, m12 = float(self._device_x()) * (self.reflection or (1, 1))[0], 0.0
        else:
            m11, m12 = float(self.matrix[0]), float(self.matrix[1])
        unit = float(self.horizontal * 16)
        vx, vy = float32(unit * m11), float32(unit * m12)
        norm = efloat_sqrt(float32(float32(vx * vx) + float32(vy * vy)))
        if (int(norm) + 8) & ~15 >= 24:
            return int(vx), int(vy)
        x = (floor(float32(float32(vx / norm) * 16)) + 8) >> 4
        y = (floor(float32(float32(vy / norm) * 16)) + 8) >> 4
        return 16 * x, 16 * y * (abs(x) != abs(y))

    def driver_advance(self, width):
        """A glyph's advance vector as the font driver reports it, in 28.4.

        The design width times the transform's image of a design unit along
        x, in single precision.
        """
        unit = float(self.horizontal * 16)
        return (
            float32(width * float32(unit * float(self.matrix[0]))),
            float32(width * float32(unit * float(self.matrix[1]))),
        )

    def driver_rules(self):
        """Each rule's offset from the baseline and thickness as whole-pixel 28.4 vectors.

        The driver maps the rule's position, and its thickness of one design
        unit (two for bold), through the image of a design unit down, each
        axis truncated to 28.4 and rounded half up to a pixel.
        """
        unit = float(self.vertical * 16)
        down = float32(unit * float(self.matrix[2])), float32(unit * float(self.matrix[3]))

        def pixels(length):
            return tuple(16 * (((int(float32(length * axis)) >> 3) + 1) >> 1) for axis in down)

        return tuple((pixels(-position), pixels(1 + int(self.bold))) for position in self.rule_positions)

    def _driver_overhang(self):
        """The driver's 28.4 bold and italic overhang past a glyph's advance (GLYPHDATA's fxAB less fxD)."""
        _, _, (base_norm, _) = self._driver_units()
        bold = 0
        if self.bold:
            bold = (int(base_norm) + 8) & ~15
            bold = 16 if bold < 24 else bold
        if not self.italic:
            return bold, 0
        return bold, (8 - int(float32(float32((self.font.pixel_height + 1) * base_norm) * -0.5))) & ~15

    def _driver_units(self):
        """The images of a design unit along x and up, with their single-precision lengths."""
        across, up = float(self.horizontal * 16), float(self.vertical * 16)
        base = float32(across * float(self.matrix[0])), float32(across * float(self.matrix[1]))
        side = float32(-up * float(self.matrix[2])), float32(-up * float(self.matrix[3]))
        lengths = tuple(efloat_sqrt(float32(float32(x * x) + float32(y * y))) for x, y in (base, side))
        return base, side, lengths

    def driver_spacing(self, widths, breaks, extra, justification, transform):
        """Each glyph's character and break extra after it: a 28.4 length and its 32.32 vector.

        GDI measures a logical unit along the baseline in 28.4 through the
        inverse transform in single precision, rounds the character extra
        half away from zero, and adds it after each glyph whose advance it
        leaves positive; the break extra, rounded so, is divided among the
        breaks toward zero. Each lies along the baseline's unit vector.
        """
        break_count, break_extra = justification
        if not extra and not (break_extra and break_count):
            return [(0, (0.0, 0.0))] * len(widths)
        (bx, by), _, (base_norm, _) = self._driver_units()
        unit = float32(bx / base_norm), float32(by / base_norm)
        m11, m12, m21, m22 = (float(value) for value in transform)
        determinant = m11 * m22 - m12 * m21
        lx = float32(float32(m22 / determinant) * unit[0] + float32(-m21 / determinant) * unit[1])
        ly = float32(float32(-m12 / determinant) * unit[0] + float32(m11 / determinant) * unit[1])
        length = float32(efloat_sqrt(float32(float32(lx * lx) + float32(ly * ly))) * 0.0625)
        scale = float32(1 / length)
        quad = tuple(int(axis * 2**32) / 2**32 for axis in unit)
        each = _round_away(float32(extra * scale)) if extra else 0
        per_break = 0
        if break_extra and break_count:
            share = _round_away(float32(break_extra * scale))
            per_break = int(share / break_count)
        spacing = []
        for width, is_break in zip(widths, breaks, strict=True):
            step = each if int(float32(width * base_norm)) + each > 0 else 0
            if is_break:
                step += per_break
            spacing.append((step, (quad[0] * step, quad[1] * step)))
        return spacing

    def driver_box(self, widths, total, spacing=None):
        """The opaque box's corners as 28.4 offsets from the run's start.

        Along the unit baseline from zero to the run's rounded length plus
        the bold and italic overhang past its last advance; across the unit
        vertical from the driver's 28.4 ascent to its descent. Each term
        rounds half away from zero.
        """
        (bx, by), (sx, sy), (base_norm, side_norm) = self._driver_units()
        base_unit = float32(bx / base_norm), float32(by / base_norm)
        side_unit = float32(sx / side_norm), float32(sy / side_norm)
        font = self.font
        bold, italic = self._driver_overhang()
        spacing = spacing or [0] * len(widths)
        steps = [int(float32(width * base_norm)) + space for width, space in zip(widths, spacing, strict=True)]
        pen, low, high = 0, 0, 0
        for step, space in zip(steps, spacing, strict=True):
            low, high = min(low, pen), max(high, pen + step - space + bold + italic)
            pen += step
        low = min(low, pen)
        length = efloat_sqrt(
            float32(float32(float32(total[1] * 0.0625) ** 2) + float32(float32(total[0] * 0.0625) ** 2))
        )
        right = _round_away(float32(length * 16)) + max(high - pen, 0)
        ascent = int(float32(font.ascent * side_norm))
        descent = -int(float32((font.pixel_height - font.ascent) * side_norm))

        def turned(length, unit):
            return _round_away(float32(length * unit[0])), _round_away(float32(length * unit[1]))

        corners = []
        for height, along in ((ascent, low), (ascent, right), (descent, right), (descent, low)):
            (hx, hy), (ax, ay) = turned(height, side_unit), turned(along, base_unit)
            corners.append((hx + ax, hy + ay))
        return tuple(corners)

    def driver_drop(self, vertical):
        """The 28.4 vector GDI subtracts from the reference point for TA_TOP (0) or TA_BOTTOM (8).

        The driver measures the ascent or descent along the transform's
        image of a design unit up, in single precision, truncated to 28.4;
        GDI turns it by that image's unit vector, rounding half away from
        zero.
        """
        if vertical == 24:
            return 0, 0
        unit = float(self.vertical * 16)
        sx, sy = float32(-unit * float(self.matrix[2])), float32(-unit * float(self.matrix[3]))
        norm = efloat_sqrt(float32(float32(sx * sx) + float32(sy * sy)))
        font = self.font
        length = (
            int(float32(font.ascent * norm))
            if vertical == 0
            else -int(float32((font.pixel_height - font.ascent) * norm))
        )
        return tuple(_round_away(float32(length * float32(axis / norm))) for axis in (sx, sy))

    @property
    def bold_offset(self):
        """The second strike's offset in whole pixels, rounded."""
        return (self.bold_shift + 8) >> 4

    @property
    def overhang(self):
        """TEXTMETRIC's overhang: the italic overhang, plus the bold offset."""
        return self.italic_overhang + self.bold_offset

    @property
    def background_overhang(self):
        """How far an opaque run reaches past its advance cells, and past its end."""
        if not self.italic:
            return 0, int(self.bold)
        return 0, int(self.font.pixel_height // 2 * self.advance_scale) + 1 + (self.bold_offset + 1) * int(self.bold)

    @property
    def fractional_advances(self):
        """Whether glyphs advance by their 28.4 widths: a run off the horizontal axis, or under GM_ADVANCED."""
        return self.fractional

    @property
    def placement(self):
        """GM_ADVANCED's ``(m11, m12, m21, m22)`` from logical layout offsets to device offsets, else None."""
        return self.matrix if self.transform is not None else None

    @property
    def bold_overflow(self):
        """Whether an opaque run reaches past its end by its glyphs' overflow.

        Upright bold, and bold under a GM_ADVANCED transform, whose run
        reaches past its end by the bold offset in device pixels.
        """
        return self.bold and (self.matrix is None or self._device_x() != 1)

    def design_widths(self, characters=None, indices=None, *, raw=False):
        """The design widths of a run's glyphs, given by characters or glyph indices."""
        if indices is not None:
            return tuple(self.font.glyph(self.index_code(index)).width for index in indices)
        widths = []
        for character in characters:
            code = self.character_code(character)
            blank = (
                self.scripted
                and not raw
                and (
                    "\x80" <= character <= "\x9f"
                    or character in BLANK_CONTROLS
                    and self.language_pack_code(character) is None
                )
            )
            widths.append(0 if blank else self.font.glyph(self.default_code if code is None else code).width)
        return tuple(widths)

    def _turned(self, design, scale, whole=False):
        """A design length along a glyph turned apart from the escapement, in 28.4.

        The scale through the turned axis's single-precision length (from
        GDI's table sine and cosine), truncated; at 0 and 180 degrees the
        plain scaled length, ``whole`` rounding it to whole pixels.
        """
        orientation = self.oriented[1]
        if not orientation % 1800:
            length = design * scale
            return floor(length + 0.5) * 16 if whole else int(length * 16)
        return int(float32(design * _scale_norm(scale, orientation)) * 16)

    def slanted_metrics(self, escapement, device=1):
        """The ascent and descent of a run turned with its glyphs off the axes, in 28.4.

        Each is the design length times the single-precision length of the
        vertical scale vector through GDI's table sine and cosine, truncated:
        what TEXTMETRIC reports in logical units on a 1/16 pixel page. On an
        anisotropic page the vector is first stretched by the page, so the
        lengths lie along the turned vertical in device space. Under
        GM_ADVANCED the strike's logical scale first scales by ``device``,
        the pixels per logical unit.
        """
        font = self.font
        norm = _scale_norm(float(self.vertical * device), escapement, self._stretch())
        return tuple(int(float32(design * norm) * 16) for design in (font.ascent, font.pixel_height - font.ascent))

    def _device_x(self):
        """Device pixels per logical unit along the logical x axis: 1 without a transform."""
        if self.transform is None or self.oriented is not None:
            return 1
        return Fraction(hypot(float(self.transform[0]), float(self.transform[1])))

    def _stretch(self):
        return tuple(float(value) for value in self.slant) if self.slant is not None else (1.0, 1.0)

    def slanted_layout(self, widths, escapement, alignment, device=1, *, spacing=None, steps=None, placed=None):
        """Glyph origins and the box of a GM_COMPATIBLE run turned off the axes.

        Returns each glyph's cell origin and the box's four corners, as 28.4
        offsets from the reference point under the SetTextAlign ``alignment``.
        The baseline lies the turned ascent below the reference point for
        TA_TOP (the turned descent above it for TA_BOTTOM), through the
        escapement's single sine and cosine, each axis rounded half away from
        zero. On an anisotropic page the run is laid out at the smaller scale,
        the pen stretched by the page before rounding, and the extent, ascent
        and descent measured in device space; each splits onto the axes
        through the unit vector of the page-stretched baseline (single sine
        and cosine) or vertical (table sine and cosine), rounded half away
        from zero. Each origin adds the pen, the exact sum of the preceding scaled
        widths, through the table sine and cosine, rounded the same way. The
        run's extent is the length of the pen's end vector, or of the
        furthest glyph cell's end if further, rounded to a whole 28.4 unit;
        TA_RIGHT moves everything back along the escapement by it, and
        TA_CENTER by half of it, through the single sine and cosine, each
        axis rounded half away from zero. The box runs the extent, plus the
        font driver's 28.4 bold and italic overhang, along the escapement,
        and across it the turned ascent and descent, each rounded on its own.

        ``placed`` instead gives explicit advances as ``(advances, unit)``:
        see ``placed_layout``.
        """
        ascent, descent = self.slanted_metrics(escapement, device)
        sine, cosine = _single_sincos(escapement)
        table_sine, table_cosine = _table_sincos(escapement)
        kx, ky = self._stretch()
        if self.slant is None:
            across_unit, along_unit = (sine, cosine), (cosine, -sine)
        else:
            # Lengths split onto the axes through the unit vectors of the
            # page-stretched vertical and baseline.
            norm = hypot(table_sine * kx, table_cosine * ky)
            across_unit = table_sine * kx / norm, table_cosine * ky / norm
            norm = hypot(cosine * kx, sine * ky)
            along_unit = cosine * kx / norm, -sine * ky / norm

        def across(length):
            return _round_away(length * across_unit[0]), _round_away(length * across_unit[1])

        def along(length):
            return _round_away(length * along_unit[0]), _round_away(length * along_unit[1])

        def turn(pen):
            return _round_away(pen * table_cosine * kx), _round_away(-pen * table_sine * ky)

        up, down = across(ascent), across(descent)
        vertical = 24 if alignment & 24 == 24 else alignment & 8
        lift = {0: up, 8: (-down[0], -down[1]), 24: (0, 0)}[vertical]
        if placed is not None:
            return self.placed_layout(widths, placed, alignment, escapement, lift)
        scale = float(self.horizontal * device) * 16
        pens, pen, reach = [], 0.0, 0.0
        for index, width in enumerate(widths):
            pens.append(turn(pen))
            # The box reaches the end of each glyph's own cell.
            reach = max(reach, pen + width * scale)
            pen += steps[index] if steps is not None else width * scale
            if spacing is not None:
                pen += spacing[index]
        extent = _round_away(hypot(*turn(max(pen, reach))))
        horizontal = 6 if alignment & 6 == 6 else alignment & 2
        back_x, back_y = along(-{0: 0, 2: extent, 6: extent / 2}[horizontal])
        origins = tuple((back_x + lift[0] + dx, back_y + lift[1] + dy) for dx, dy in pens)
        run = along(extent + sum(self._driver_overhang()))
        top = {0: (0, 0), 8: (-up[0] - down[0], -up[1] - down[1]), 24: (-up[0], -up[1])}[vertical]
        top = top[0] + back_x, top[1] + back_y
        height = up[0] + down[0], up[1] + down[1]
        box = (
            top,
            (top[0] + run[0], top[1] + run[1]),
            (top[0] + run[0] + height[0], top[1] + run[1] + height[1]),
            (top[0] + height[0], top[1] + height[1]),
        )
        return origins, box

    def baseline_unit(self, transform):
        """The 28.4 device length of a logical unit along the glyph baseline, under a linear ``transform``."""
        (bx, by), _, (base_norm, _) = self._driver_units()
        base = float32(bx / base_norm), float32(by / base_norm)
        return float32(_layout_length(tuple(float(value) for value in transform), base) * 16)

    def placed_layout(self, widths, placed, alignment, escapement, lift):
        """GDI's layout of a run placed by explicit advances: 28.4 origins and box corners from the reference point.

        ``placed`` holds the logical advances and ``unit``, the 28.4 device
        length of a logical unit along the glyph baseline; ``lift`` is the
        28.4 offset from the reference point to the run's start before
        alignment. Each glyph's pen
        is the logical sum of the advances before it times ``unit`` in single
        precision, rounded half away from zero, and the glyph lies that far
        along the baseline's unit vector, each axis rounded the same way.
        The run's end vector moves the run back by itself for TA_RIGHT, or
        by its half, each axis truncated, for TA_CENTER. Along the baseline
        the box spans the glyphs' cells, each its advance plus the bold and
        italic overhang from its pen, and the run's end; across it, the
        ascent to the descent. Each corner sums its two terms along the
        unit vectors, each rounded half away from zero.
        """
        advances, unit = placed
        base, side, _, _, _, ascent, descent, _, _ = self._driver_frame(escapement)
        bold, italic = self._driver_overhang()
        unit = float32(unit)

        def turned(length, vector):
            return _round_away(float32(length * vector[0])), _round_away(float32(length * vector[1]))

        pens, total = [], 0
        for advance in [0, *advances]:
            total += advance
            pens.append(_round_away(float32(float32(total) * unit)))
        end = turned(pens[-1], base)
        horizontal = 6 if alignment & 6 == 6 else alignment & 2
        shift = {0: (0, 0), 2: end, 6: (int(end[0] / 2), int(end[1] / 2))}[horizontal]
        start = lift[0] - shift[0], lift[1] - shift[1]
        origins = []
        for pen in pens[:-1]:
            x, y = turned(pen, base)
            origins.append((start[0] + x, start[1] + y))
        low = min(pens[:-1])
        high = max(
            pens[-1], *(pen + self._driver_advance(w) + bold + italic for pen, w in zip(pens, widths, strict=False))
        )
        corners = []
        for height, distance in ((ascent, low), (ascent, high), (descent, high), (descent, low)):
            (hx, hy), (ax, ay) = turned(height, side), turned(distance, base)
            corners.append((start[0] + hx + ax, start[1] + hy + ay))
        return tuple(origins), tuple(corners)

    def driver_extents(self, widths, escapement, least=1, spacing=None, unit=None):
        """The logical extent of each prefix of a run turned with its glyphs, as GetTextExtentExPoint reports it.

        GDI sums the font driver's 28.4 advances and any spacing, and
        converts each sum to logical units by a logical unit's device length
        along the glyph baseline (see ``_driver_frame``), in single
        precision, rounded half away from zero. ``least`` is the layout's
        device pixels per logical unit; under a world transform ``unit`` is
        instead that 28.4 length (see ``baseline_unit``).
        """
        if unit is None:
            unit = float32(float32(self._driver_frame(escapement)[7] * 16) * float(least))
        inverse = float32(1 / unit)
        pen, extents = 0, []
        for index, width in enumerate(widths):
            pen += self._driver_advance(width) + (_round_away(spacing[index]) if spacing is not None else 0)
            extents.append(_round_away(float32(pen * inverse)))
        return tuple(extents)

    def paired_origins(self, widths, escapement, alignment, *, steps, rises, frame=None):
        """Glyph origins of a run turned with its glyphs, placed by paired advances, and its advance.

        GDI lays the run out as it lays out glyphs turned apart from it
        (see ``oriented_origins``), with the escapement along the glyph
        baseline's own unit vector; on an anisotropic page both lengths map
        through the page stretch. Origins and advance are 28.4 offsets from
        the reference point; ``frame`` receives what ``oriented_box`` needs.
        """
        return self._driver_oriented(widths, alignment, None, steps, rises, frame, escapement)

    def slanted_rules(self, widths, escapement, device=1, matrix=None, *, spacing=None, steps=None):
        """Underline and strikeout of a run whose baseline is slanted on the device.

        One 28.4 parallelogram per rule as ``(start, along, across)``, its
        start from the first glyph's pixel origin on the baseline: the rule's
        height above the baseline turned through GDI's table sine and cosine
        and rounded half up to whole pixels, as is its thickness (the
        vertical scale, twice it for bold). The rule runs the design widths'
        sum scaled by the scale vector's single-precision length through the
        table sine and cosine, then turned through the single-precision sine
        and cosine, each axis rounded half up to 28.4. Under GM_ADVANCED the
        strike's logical lengths first scale by ``device``, the pixels per
        logical unit, so the rule is built in device pixels as under
        GM_COMPATIBLE. ``matrix`` maps the turned logical offsets to device
        pixels: by default the page's stretch on an anisotropic GM_COMPATIBLE
        page, and under GM_ADVANCED the world-to-device transform.
        """
        sine, cosine = _table_sincos(escapement)
        run_sine, run_cosine = _single_sincos(escapement)
        if matrix is None:
            kx, ky = self._stretch()
            matrix = (kx, 0.0, 0.0, ky)
        m11, m12, m21, m22 = (float(value) for value in matrix)

        def whole(value):
            return floor(value + 0.5) * 16

        def down(length):
            # A length along the baseline's downward normal, in whole device pixels.
            return whole(length * (sine * m11 + cosine * m21)), whole(length * (sine * m12 + cosine * m22))

        thickness = float(self.vertical * device * (1 + int(self.bold)))
        if steps is not None:
            length = sum(steps)
        else:
            length = float(float32(sum(widths) * _scale_norm(float(self.horizontal * device), escapement))) * 16
        if spacing is not None:
            length += sum(spacing)
        along = (
            floor(length * (run_cosine * m11 - run_sine * m21) + 0.5),
            -floor(length * (run_sine * m22 - run_cosine * m12) + 0.5),
        )
        return tuple((down(-float(height * device)), along, down(thickness)) for height in self.rules)

    def oriented_rules(self, widths):
        """Underline and strikeout of a run turned apart from its escapement.

        For each glyph, a 28.4 parallelogram per rule as ``(start, along,
        across)`` from the glyph's pixel origin: the driver's whole-pixel
        rule offset and thickness (see ``driver_rules``), and along the
        glyph baseline's unit vector its advance plus the bold and italic
        overhang, each axis rounded half away from zero.
        """
        (bx, by), _, (base_norm, _) = self._driver_units()
        base = float32(bx / base_norm), float32(by / base_norm)
        bold, italic = self._driver_overhang()
        rules = self.driver_rules()
        placed = []
        for width in widths:
            reach = self._driver_advance(width) + bold + italic
            along = _round_away(float32(reach * base[0])), _round_away(float32(reach * base[1]))
            placed.append(tuple((offset, along, thickness) for offset, thickness in rules))
        return placed

    def oriented_origins(self, widths, alignment=0, *, spacing=None, steps=None, rises=None, frame=None):
        """Lay out a run whose glyphs turn apart from the direction it advances in.

        ``spacing`` adds logical 28.4 lengths along the escapement after each
        glyph; ``steps`` (explicit advances) and ``rises`` (paired y advances)
        are logical 28.4 lengths too. Returns each glyph's cell origin on its
        baseline, in 28.4 device units from the reference point under the
        SetTextAlign ``alignment``, and the run's advance: its end vector;
        under TA_RIGHT, the move back to the run's start, and under
        TA_CENTER none. A ``frame`` list receives the run's 28.4 start from
        the reference point and each glyph's centre (its 28.4 distance along
        the escapement) and lift, for ``oriented_box``.
        """
        return self._driver_oriented(widths, alignment, spacing, steps, rises, frame)

    def _turns(self, escapement=None):
        """The escapement and orientation a run is laid out along, and the transform or stretch that maps them.

        A run turned with its glyphs gives its ``escapement``; its layout
        maps through the page stretch.
        """
        if escapement is None:
            escapement, orientation = self.oriented[:2]
            mapping = self.oriented[3] if len(self.oriented) > 3 else (1, 0, 0, 1)
        else:
            orientation = escapement
            kx, ky = self._stretch()
            mapping = (kx, 0, 0, ky)
        return escapement, orientation, tuple(float(value) for value in mapping)

    def _driver_frame(self, escapement=None):
        """The glyph baseline's and vertical's unit vectors, the escapement's split between them, and the ascent and descent."""
        font = self.font
        _, _, (base_norm, side_norm) = self._driver_units()
        (bx, by), (sx, sy), _ = self._driver_units()
        base = float32(bx / base_norm), float32(by / base_norm)
        side = float32(sx / side_norm), float32(sy / side_norm)
        # The escapement's table sine and cosine, mapped and normalized;
        # its length measures a logical unit along it.
        escapement, orientation, mapping = self._turns(escapement)
        m11, m12, m21, m22 = mapping

        def layout_length(vector):
            return _layout_length(mapping, vector)

        rise_length = layout_length(side)
        if (escapement - orientation) % 1800 == 0:
            # Along the glyph baseline, or against it: GDI takes the
            # baseline's own unit vector and length.
            sign = 1 if escapement == orientation else -1
            escape, self_length = (sign * base[0], sign * base[1]), layout_length(base)
            ascent = int(float32(font.ascent * side_norm))
            descent = -int(float32((font.pixel_height - font.ascent) * side_norm))
            return base, side, escape, float32(sign), 0.0, ascent, descent, self_length, rise_length
        x, y = _escapement_direction(escapement)
        x, y = float32(x * m11 + y * m21), float32(x * m12 + y * m22)
        self_length = efloat_sqrt(float32(float32(x * x) + float32(y * y)))
        escape = float32(x / self_length), float32(y / self_length)

        def cross(u, v):
            return float32(float32(u[0] * v[1]) - float32(u[1] * v[0]))

        determinant = cross(side, base)
        along = float32(cross(side, escape) / determinant)
        across = float32(cross(escape, base) / determinant)
        ascent = int(float32(font.ascent * side_norm))
        descent = -int(float32((font.pixel_height - font.ascent) * side_norm))
        return base, side, escape, along, across, ascent, descent, self_length, rise_length

    def _driver_advance(self, width):
        """A design width's 28.4 advance along the glyph baseline: whole pixels along the x axis."""
        (_, by), (sx, _), (base_norm, _) = self._driver_units()
        advance = int(float32(width * base_norm))
        return (advance + 8) & ~15 if not by and not sx else advance

    def _driver_oriented(self, widths, alignment, spacing, steps, rises, frame, escapement=None):
        """GDI's layout of a run turned apart from its glyphs: see ``oriented_origins``.

        Each glyph's cell spans its advance along its own baseline, and its
        ascent and descent, each padded by a sixteenth of the ascent, across
        it. Along the escapement the glyph reaches out to the ellipse
        inscribed in that cell, behind and ahead of its centre: each radius
        in single precision, rounded half away from zero to 28.4. The pen
        moves by both radii and any spacing; the glyph's cell origin lies
        half its advance vector, truncated, behind its centre. Paired
        advances lift each glyph by the summed rise along its own vertical,
        rounded to 28.4, each axis of that lift rounded half away from zero.
        """
        (bx, by), _, (base_norm, _) = self._driver_units()
        base, side, escape, along, across, ascent, descent, unit, rise_unit = self._driver_frame(escapement)
        unit, rise_unit = float32(unit * 16), float32(rise_unit * 16)

        def logical(length, scale):
            # A 28.4 logical length along the escapement or vertical, in device 28.4.
            return _round_away(float32(float32(length / 16) * scale))

        axis = not by and not base[1] and not side[0]
        pad = int(ascent / 16)

        def radius(half, height):
            if not along:
                return abs(height)
            term = float32(float32(along / half) ** 2)
            norm = efloat_sqrt(float32(float32(float32(across / height) ** 2) + term))
            return _round_away(float32(1 / norm))

        def extent(width):
            # The 28.4 advance, its vector, and the radii behind and ahead.
            advance = self._driver_advance(width)
            if axis:
                vector = (-advance if base[0] < 0 else advance), 0
            else:
                vector = floor(float32(width * bx)), floor(float32(width * by))
            if not advance:
                return vector, 0, 0
            if not across:
                return vector, advance // 2, advance - advance // 2
            low, high = min(descent, 0), max(ascent, 0)
            if across < 0:
                low, high = -high, -low
            high = high + pad or 1
            low = low - pad or -1
            half = float32(advance * 0.5)
            return vector, radius(half, low), radius(half, high)

        def project(length):
            return _round_away(float32(length * escape[0])), _round_away(float32(length * escape[1]))

        vertical = 24 if alignment & 24 == 24 else alignment & 8
        start = (0, 0)
        if vertical != 24:
            drop = ascent if vertical == 0 else descent
            start = -_round_away(float32(drop * side[0])), -_round_away(float32(drop * side[1]))

        def lifted(rise):
            return _round_away(float32(rise * side[0])), _round_away(float32(rise * side[1]))

        pen, total, rise, risen, origins, centres, pens = 0, 0, 0, 0, [], [], []
        for index, width in enumerate(widths):
            (vx, vy), behind, ahead = extent(width)
            pen += behind
            centres.append((pen, rise))
            (px, py), (lx, ly) = project(pen), lifted(rise)
            origins.append((start[0] + px + lx - int(vx / 2), start[1] + py + ly - int(vy / 2)))
            if steps is not None:
                total += steps[index]
                pen = logical(total, unit)
            else:
                pen += ahead + (logical(spacing[index], unit) if spacing is not None else 0)
            if rises is not None:
                risen += rises[index]
                rise = logical(risen, rise_unit)
            pens.append(pen)
        end = project(pen)
        end = end[0] + lifted(rise)[0], end[1] + lifted(rise)[1]
        advance = end
        horizontal = 6 if alignment & 6 == 6 else alignment & 2
        if horizontal:
            back = end if horizontal == 2 else (int(end[0] / 2), int(end[1] / 2))
            origins = [(x - back[0], y - back[1]) for x, y in origins]
            start = start[0] - back[0], start[1] - back[1]
            advance = (-back[0], -back[1]) if horizontal == 2 else (0, 0)
        if frame is not None:
            frame.extend((start, tuple(centres), tuple(pens), unit))
        return tuple(origins), advance

    def oriented_cells(self, widths, centres, escapement=None, *, bold=True):
        """Bound the cells of a run turned apart from its glyphs, in its glyphs' 28.4 frame.

        Returns the least and greatest reach along the glyph baseline and
        the greatest and least height across it. The opaque box spans
        them; GetTextExtentExPoint reports their spans, without the bold
        overhang, as the run's size.
        """
        include_bold = bold
        base, side, _, along, across, ascent, descent, _, _ = self._driver_frame(escapement)
        bold, italic = self._driver_overhang()
        low = high = top = bottom = None
        right_angle = (not base[0] and not side[1]) or (not base[1] and not side[0])
        for width, (centre, rise) in zip(widths, centres, strict=True):
            cell = self._driver_advance(width)
            origin = _round_away(float32(centre * along)) - int(cell / 2)
            lift = _round_away(float32(centre * across)) + rise
            low = origin - 4 if low is None else min(low, origin - 4)
            reach = origin + cell + 4 + italic + (0 if right_angle or not include_bold else bold)
            high = reach if high is None else max(high, reach)
            top = lift if top is None else max(top, lift)
            bottom = lift if bottom is None else min(bottom, lift)
        return low, high, top + ascent, bottom + descent

    def oriented_units(self, escapement=None):
        """A logical unit's device length along the glyph baseline and along its vertical, at the strike's scale."""
        (bx, by), (sx, sy), (base_norm, side_norm) = self._driver_units()
        *_, mapping = self._turns(escapement)
        base = float32(bx / base_norm), float32(by / base_norm)
        side = float32(sx / side_norm), float32(sy / side_norm)
        return _layout_length(mapping, base), _layout_length(mapping, side)

    def oriented_box(self, widths, centres, start, escapement=None):
        """The opaque box of a run turned apart from its glyphs, from its 28.4 start: pixel corners.

        GDI bounds the glyph cells in the glyphs' own frame. Along the
        glyph baseline each cell spans its advance plus the bold and italic
        overhang, centred on the glyph's centre projected onto that
        baseline, and padded by 4/16 pixel each side; across it, the
        ascent to the descent from the centre's projection onto the glyph's
        vertical. The escapement's unit vector is split between the two in
        single precision, and each projection rounds half away from zero.
        Each corner sums its two terms along the glyph's unit vectors,
        each rounded half away from zero. Glyphs turned by right angles
        instead fill whole pixels from the start's nearest pixel corner,
        outward to cover each extent, and one pixel further at the far end
        along the glyph baseline.
        """
        base, side, *_ = self._driver_frame(escapement)
        low, high, top, bottom = self.oriented_cells(widths, centres, escapement)

        if not base[0] and not side[1]:
            # Turned by a right angle: whole pixels about the start's pixel.
            x, y = (start[0] + 8) >> 4, (start[1] + 8) >> 4
            if side[0] < 0:
                left, right = x - ((top + 15) >> 4), x - (bottom >> 4)
            else:
                left, right = x + (bottom >> 4), x + ((top + 15) >> 4)
            if base[1] < 0:
                upper, lower = y - ((high + 15) >> 4), y - (low >> 4) + 1
            else:
                upper, lower = y + (low >> 4), y + ((high + 15) >> 4) + 1
            return (left, upper), (right, upper), (right, lower), (left, lower)
        if not base[1] and not side[0]:
            # Upright or upside down: likewise.
            x, y = (start[0] + 8) >> 4, (start[1] + 8) >> 4
            if base[0] < 0:
                left, right = x - ((high + 15) >> 4), x - (low >> 4) + 1
            else:
                left, right = x + (low >> 4), x + ((high + 15) >> 4) + 1
            if side[1] < 0:
                upper, lower = y - ((top + 15) >> 4), y - (bottom >> 4)
            else:
                upper, lower = y + (bottom >> 4), y + ((top + 15) >> 4)
            return (left, upper), (right, upper), (right, lower), (left, lower)

        def turned(length, unit):
            return _round_away(float32(length * unit[0])), _round_away(float32(length * unit[1]))

        corners = []
        for height, distance in ((top, low), (top, high), (bottom, high), (bottom, low)):
            (hx, hy), (ax, ay) = turned(height, side), turned(distance, base)
            corners.append((Fraction(start[0] + hx + ax, 16), Fraction(start[1] + hy + ay, 16)))
        return tuple(corners)

    def advance(self, width):
        """A design width in device pixels: whole, or in 28.4 off the horizontal axis."""
        scaled = int(width * self.advance_scale * 16)
        return Fraction(scaled, 16) if self.fractional_advances else (scaled + 8) >> 4

    def strokes(self, source):
        """The glyph's strokes in 28.4 device units from its cell origin on the baseline."""
        font = self.font
        if self.matrix is not None:
            return self._turned_strokes(source)
        across, down = self.reflection or (1, 1)
        right = (self.advance(source.width) - 1 + self.bold_offset) * 16 if across > 0 else -16
        below = font.pixel_height - font.ascent if down > 0 else font.ascent
        bottom = int(below * self.vertical * 16) - 16

        def place(x, y):
            # The driver scales in single precision, by the matrix entry
            # times 16, and truncates.
            scale = self.stroke_scale if self.stroke_scale is not None else float32(self.horizontal)
            sx, sy = float32(scale * 16) * across, float32(float32(self.vertical) * 16) * down
            if self.italic:
                horizontal = int(float32((x + (font.pixel_height - y) // 2) * sx))
            else:
                horizontal = min(int(float32(x * sx)), right)
            return horizontal, min(int(float32((y - font.ascent) * sy)), bottom)

        return tuple(tuple(place(x, y) for x, y in stroke) for stroke in source.strokes)

    def _turned_strokes(self, source):
        """Strokes through the placement matrix.

        Each coordinate sums its matrix terms, each truncated toward zero in
        28.4. Only a matrix that keeps the axes (a scale, reflection or
        quarter turn) holds points within the placed cell as upright text
        does: no further right or lower than one pixel inside the box
        bounding the placed cell, whose width is the glyph's advance.
        """
        font = self.font
        m11, m12, m21, m22 = self.matrix
        right = bottom = None
        if not (m12 or m21) or not (m11 or m22):
            width = self.advance(source.width) * 16
            above = int(font.ascent * self.vertical * 16)
            below = int((font.pixel_height - font.ascent) * self.vertical * 16)
            if self.oriented is not None:
                # The driver's cell: its 28.4 advance, ascent and descent.
                width = self._driver_advance(source.width)
                above, below = self._driver_frame()[5:7]
                below = -below
            corners = [(u * m11 + v * m21, u * m12 + v * m22) for u in (0, width) for v in (-above, below)]
            # Bold reaches past the cell along the glyph baseline.
            right = int(max(x for x, _ in corners)) - 16 + 16 * self.bold_offset * (m11 > 0)
            bottom = int(max(y for _, y in corners)) - 16 + 16 * self.bold_offset * (m12 > 0)

        # The driver's single-precision matrix, times 16.
        across = self.stroke_scale if self.stroke_scale is not None else float32(self.horizontal)
        down = float32(self.vertical)
        t11, t12 = (float32(float32(across * float(value)) * 16) for value in (m11, m12))
        t21, t22 = (float32(float32(down * float(value)) * 16) for value in (m21, m22))

        def place(x, y):
            if self.italic:
                x = x + (font.pixel_height - y) // 2
            v = y - font.ascent
            dx = int(float32(x * t11)) + int(float32(v * t21))
            dy = int(float32(x * t12)) + int(float32(v * t22))
            if right is None:
                return dx, dy
            return (dx if self.italic and self.oriented is None else min(dx, right)), min(dy, bottom)

        return tuple(tuple(place(x, y) for x, y in stroke) for stroke in source.strokes)

    def _stroked(self, strokes, advance, offset):
        """A glyph kept as its strokes, to rasterize only where they show; ``offset`` is bold's overhang or None."""
        across, down = self.bold_step if self.bold_shift else (0, 0)
        second = [[(x + across, y + down) for x, y in stroke] for stroke in strokes] if self.bold_shift else []
        xs, ys = zip(*(point for stroke in (*strokes, *second) for point in stroke), strict=True)
        left, top = min(xs) >> 4, min(ys) >> 4
        if offset is None and self.bold_shift:
            offset = (max(x for stroke in strokes for x, _ in stroke) >> 4) + 2 - advance
        return Glyph(
            ((max(xs) >> 4) + 1 - left, (max(ys) >> 4) + 1 - top),
            (left, top),
            b"",
            advance,
            ink_span=(0, advance),
            background_ink_span=(0, advance),
            overflow=offset,
            outline=(*strokes, *second),
            stroked=True,
            path_source=StrokedPath((*strokes, *second)),
        )

    def _render(self, source, max_pixels):
        advance = self.advance(source.width)
        strokes = self.strokes(source)
        length = sum(
            max(abs(end[0] - start[0]), abs(end[1] - start[1]))
            for stroke in strokes
            for start, end in zip(stroke, stroke[1:], strict=False)
        )
        if length > 16 * MAX_STROKE_PIXELS:
            offset = None
            if self._device_x() != 1 and self.bold_shift:
                offset = floor(self.bold_offset / self._device_x() + Fraction(1, 2))
            return self._stroked(strokes, advance, offset)
        pixels = set()
        shift = self.bold_shift
        strikes = (0, shift) if shift else (0,)
        for stroke in self.strokes(source):
            for start, end in zip(stroke, stroke[1:], strict=False):
                pixels.update(_line_pixels(start, end))
        # Bold's background reaches one pixel past its first strike's ink;
        # under a GM_ADVANCED transform, its offset past the advance.
        if self._device_x() != 1 and shift:
            overflow = advance + floor(self.bold_offset / self._device_x() + Fraction(1, 2)) - advance
        else:
            overflow = max(x for x, _ in pixels) + 2 - advance if shift and pixels else None
        for _ in strikes[1:]:
            across, down = self.bold_step
            for stroke in self.strokes(source):
                for start, end in zip(stroke, stroke[1:], strict=False):
                    pixels.update(_line_pixels((start[0] + across, start[1] + down), (end[0] + across, end[1] + down)))
        if not pixels:
            return Glyph((0, 0), (0, 0), b"", advance, ink_span=(0, advance), background_ink_span=(0, advance))
        left = min(x for x, _ in pixels)
        top = min(y for _, y in pixels)
        width = max(x for x, _ in pixels) - left + 1
        height = max(y for _, y in pixels) - top + 1
        if width * height > max_pixels:
            raise ResourceLimitError("Glyph pixel limit exceeded")
        mask = bytearray(width * height)
        for x, y in pixels:
            mask[(y - top) * width + x - left] = 255
        across, down = self.bold_step if shift else (0, 0)
        second = [[(x + across, y + down) for x, y in stroke] for stroke in strokes] if shift else []
        return Glyph(
            (width, height),
            (left, top),
            bytes(mask),
            advance,
            ink_span=(0, advance),
            background_ink_span=(0, advance),
            overflow=overflow,
            path_source=StrokedPath((*strokes, *second)),
        )


# A glyph whose strokes cover more pixels is not drawn into a mask of its own.
MAX_STROKE_PIXELS = 4096


def _placement(escapement, transform):
    """Layout offsets (x right, y down) to device offsets: the escapement's turn, then ``transform``.

    None for upright GM_COMPATIBLE text. Right angles turn exactly; other
    angles use GDI's single-precision sine and cosine.
    """
    quarter, remainder = divmod(escapement, 900)
    if remainder:
        sine, cosine = sincos_degrees(((escapement + 1800) % 3600 - 1800) / 10, accurate=True)
    else:
        sine, cosine = ((0, 1), (1, 0), (0, -1), (-1, 0))[quarter]
    if not transform:
        return None if not escapement else (cosine, -sine, sine, cosine)
    m11, m12, m21, m22 = (float(value) for value in transform)
    return (
        m11 * cosine - m21 * sine,
        m12 * cosine - m22 * sine,
        m11 * sine + m21 * cosine,
        m12 * sine + m22 * cosine,
    )


def _transformed_metrics(font, vertical, escapement, transform):
    """The logical ascent and descent of a run under a GM_ADVANCED transform that does more than scale.

    Each design length scales by the single-precision length of the turned
    vertical mapped to the device (through GDI's table sine and cosine),
    truncates to 28.4 there and maps back to logical units, rounded half up.
    """
    sine, cosine = _table_sincos(escapement)
    m11, m12, m21, m22 = (float32(value) for value in transform)
    x, y = float32(m11 * sine + m21 * cosine), float32(m12 * sine + m22 * cosine)
    norm = efloat_sqrt(float32(float32(x * x) + float32(y * y)))
    return tuple(
        floor(int(float32(float(design * vertical) * norm) * 16) / 16 / norm + 0.5)
        for design in (font.ascent, font.pixel_height - font.ascent)
    )


def similarity(transform):
    """A transform that scales equally, unreflected, perhaps turning: its scale and unit turn, or None."""
    m11, m12, m21, m22 = (float(value) for value in transform)
    if m11 != m22 or m12 != -m21 or not (m11 or m12):
        return None
    if not m12:
        return (Fraction(m11), (1, 0, 0, 1)) if m11 > 0 else None
    scale = hypot(m11, m12)
    return Fraction(scale), (m11 / scale, m12 / scale, m21 / scale, m22 / scale)


def _isotropic(transform):
    """Whether a world-and-page transform only scales, equally and unreflected."""
    m11, m12, m21, m22 = transform
    return not m12 and not m21 and m11 == m22 and m11 > 0


def _rule_positions(font, underline, strikeout):
    """The driver's underline and strikeout positions above the baseline, in design units."""
    size = font.pixel_height // 12 if font.pixel_height > 12 else 1
    descent = font.pixel_height - font.ascent
    positions = []
    if underline:
        positions.append(max(-(size // 2) - 1, (size + 1) // 2 - descent))
    if strikeout:
        positions.append((font.ascent - font.internal_leading + 2) // 3)
    return tuple(positions)


def _round_away(value):
    """Round half away from zero to an integer."""
    return int(floor(abs(value) + 0.5)) * (1 if value >= 0 else -1)


def _scale_norm(scale, escapement, stretch=(1, 1)):
    """The single-precision length of a scale vector through GDI's table sine and cosine.

    ``stretch`` scales the vector's x and y on an anisotropic page.
    """
    sine, cosine = _table_sincos(escapement)
    across, along = float32(scale * cosine * stretch[1]), float32(scale * sine * stretch[0])
    return efloat_sqrt(float32(float32(across * across) + float32(along * along)))


def _single_sincos(turn):
    """Sine and cosine of tenths of a degree, rounded to single precision; exact at right angles."""
    turn %= 3600
    if not turn % 900:
        return ((0, 1), (1, 0), (0, -1), (-1, 0))[turn // 900]
    angle = radians(turn / 10)
    return float32(sin(angle)), float32(cos(angle))


def _escapement_direction(turn):
    """The escapement's unit vector, x right and y down, as GDI's bComputeUnits takes it.

    GDI turns the escapement into the device angle, 3600 less it, takes
    a tenth of that in single precision and looks up the table sine of the
    angle and of the angle plus 90 degrees. The table's interpolation is not
    symmetric, so this can differ in the last bit from the sine and cosine
    of the escapement itself.
    """
    turn = -turn % 3600
    if not turn % 900:
        return ((1, 0), (0, 1), (-1, 0), (0, -1))[turn // 900]
    angle = float32(float32(turn) / 10)
    return sincos_degrees(float32(angle + 90))[0], sincos_degrees(angle)[0]


def _table_sincos(turn):
    """GDI's table sine and cosine of tenths of a degree; exact at right angles."""
    turn %= 3600
    if not turn % 900:
        return ((0, 1), (1, 0), (0, -1), (-1, 0))[turn // 900]
    return sincos_degrees(((turn + 1800) % 3600 - 1800) / 10)


def _orientation_matrix(orientation):
    """Glyph offsets (x right, y down) to device offsets, turned by the orientation's table sine and cosine."""
    sine, cosine = _table_sincos(orientation)
    return cosine, -sine, sine, cosine


def _line_pixels(start, end):
    """The pixels of a cosmetic line between 28.4 points, at any coordinates."""
    # Rasterize in a frame translated by whole pixels so every coordinate is
    # positive; GIQ coverage does not change under such a translation.
    shift_x = -min(start[0], end[0]) // 16 + 1
    shift_y = -min(start[1], end[1]) // 16 + 1
    moved_start = (start[0] + shift_x * 16, start[1] + shift_y * 16)
    moved_end = (end[0] + shift_x * 16, end[1] + shift_y * 16)
    width = max(moved_start[0], moved_end[0]) // 16 + 2
    height = max(moved_start[1], moved_end[1]) // 16 + 2
    for x, y in cosmetic_line(moved_start, moved_end, width, height):
        yield x - shift_x, y - shift_y
