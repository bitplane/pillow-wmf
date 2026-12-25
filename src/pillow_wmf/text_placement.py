"""Placing a run of text: its glyphs, opaque cell, rules, extents and the current position it leaves.

GDI places a run in one of several ways, each with roundings of its own, and
each is a class here:

- ``_Run``: the pen's sums, rounded and projected to the device one by one;
- ``_DriverRun``: a vector run that a transform turns, by the font driver's sums;
- ``_ExplicitRun``: such a run, or a sheared one, with explicit advances, by their logical sums;
- ``_SlantedRun``: a vector run with a slanted escapement on a page that at
  most scales; ``_ScaledSlantedRun`` where a transform scales it;
- ``_TurnedRun``: a vector run whose escapement turns it by right angles.

``layout_text`` chooses among them.
"""

from dataclasses import dataclass
from fractions import Fraction
from functools import cached_property
from itertools import accumulate, pairwise
from math import ceil, floor

from .bitmap_font import BitmapRaster
from .complex_text import ends_of_hangul, itemize_letters
from .constants import TA_BASELINE, TA_BOTTOM, TA_CENTER, TA_RIGHT
from .hangul import is_syllable
from .mapping import fixed, rounded
from .numeric import float32, unscaled
from .text_layout import TextAlignment, TextLayout
from .text_math import glyph_spaces, text_rotation
from .vector_font import VectorStrike, similarity


def layout_text(font, characters, x, y, alignment, advances, *, glyph_indices=None, vertical_advances=(), **settings):
    """Place independently realized glyphs, of characters or else of glyph indices; explicit advances replace metrics.

    ``settings`` are those of ``_Run``.
    """
    kind = _kind(font, settings.get("escapement", 0), advances, vertical_advances)
    return kind(font, characters, glyph_indices, x, y, alignment, advances, vertical_advances, **settings).layout()


def run_glyphs(font, characters, glyph_indices, max_pixels, *, raw):
    """The glyphs of a run, of characters or else of glyph indices; ``raw`` characters bypass the language pack."""
    if glyph_indices is not None:
        return tuple(font.glyph_index(index, max_pixels) for index in glyph_indices)
    return font.shape(characters, max_pixels, raw=raw)


def break_places(font, characters, glyph_indices):
    """Whether justification widens each glyph of a run, of characters or else of glyph indices."""
    if glyph_indices is not None:
        return [font.is_break(index) for index in glyph_indices]
    return [ord(character) == font.break_character for character in characters]


def _kind(font, escapement, advances, vertical_advances):
    """The way GDI places a run."""
    if _vector(font) is None:
        return _Run
    placement, slanted = font.placement, bool(escapement % 900)
    if placement is None:
        if slanted:
            return _SlantedRun
        return _TurnedRun if escapement % 1800 or advances and escapement % 3600 else _Run
    turned = placement[1] or placement[0] < 0
    # A page that leans the letters turns their run too, though its baseline stays level.
    summed = not advances and not vertical_advances and (turned or _turns(font.transform))
    if slanted and _only_scales(font.transform):
        return _ScaledSlantedRun if summed else _SlantedRun
    if vertical_advances and turned and similarity(font.transform):
        return _SlantedRun
    if not turned and not _turns(font.transform):
        return _Run
    if summed:
        return _DriverRun
    return _ExplicitRun if advances and not vertical_advances else _Run


def _vector(font):
    """A font's vector strike whose glyphs turn with the run, else None."""
    strike = font.primary
    return strike if isinstance(strike, VectorStrike) and strike.oriented is None else None


def _turns(transform):
    """Whether a linear transform turns or shears."""
    return bool(transform[1] or transform[2])


def _only_scales(transform):
    """Whether a linear transform only scales, both axes alike and without reflecting them."""
    return not _turns(transform) and transform[0] == transform[3] > 0


@dataclass(frozen=True)
class _Pens:
    """The pen before each glyph and after the last, from the run's start and in layout units."""

    # The run's advance: in logical units if advances are explicit, else in 65536ths of a pixel.
    total: int
    exact: list
    # Without explicit advances: the sums of the device advances and the extra after each, and
    # for an outline font those in whole pixels.
    spaced: list | None = None
    device: list | None = None


@dataclass(frozen=True)
class _Run:
    """A run whose glyphs GDI places by the pen's sums, each projected to the device and rounded to a pixel."""

    font: object
    characters: str | None
    glyph_indices: tuple | None
    # The reference point.
    x: int
    y: int
    alignment: TextAlignment
    advances: tuple
    vertical_advances: tuple
    opaque: bool
    max_pixels: int
    # Device pixels to a logical unit, across and down.
    scale: int | Fraction = 1
    vertical_scale: int | Fraction = 1
    extra: int = 0
    justification: tuple[int, int] = (0, 0)
    escapement: int = 0
    # Whether the language pack may shape the run.
    language_pack: bool = True
    mirrored_layout: bool = False
    # Whether a centred run of odd width puts its extra pixel after the reference point.
    extra_pixel_after: bool = False
    # The reference point before it is rounded to a pixel.
    precise_origin: tuple | None = None
    # A transformed run's reference point, which keeps its 28.4 device position.
    reference: tuple | None = None
    # Whether a non-uniform GM_ADVANCED scale draws the run.
    device_run: bool = False
    # Whether a recording DC measures the run.
    measured: bool = False
    # Whether the page and the world only scale, and reflect neither axis.
    grows: bool = False
    # Whether the page or the transform reflects an axis.
    reflected: bool = False
    # Whether the font's own transform turns its cell upside down, and with it the way to the baseline.
    upended: bool = False
    # Whether the run is of glyph indices, or the ANSI code page holds all of its characters.
    ansi_run: bool = False
    # Whether the ANSI code page holds some of its characters, but not all.
    mixed_run: bool = False
    # Whether the paper of the run begins where its ink does if that is before the run.
    covers_ink: bool = False
    # Whether the run is a part of one that holds Arabic, see ``TextPreparation.plain_text``.
    part: bool = False
    # Whether the face's advances are whole pixels (``FontFace.whole_advances``).
    whole_advances: bool = False
    # Whether the text is of a WMF, in bytes of a code page. That of an EMF counts as Unicode text.
    coded: bool = False

    def layout(self):
        glyphs = tuple(
            (x + glyph.bearing[0], y + glyph.bearing[1], glyph)
            for glyph, (x, y) in zip(self.glyphs, self.origins, strict=True)
        )
        return TextLayout(glyphs, self.background, self.position, self.rules, extents=self.extents)

    # The font.

    @cached_property
    def strike(self):
        return _vector(self.font)

    @property
    def device_layout(self):
        """Whether a vector run through a transform is laid out in device pixels, see ``axis_scales``."""
        return self.strike is not None and self.strike.device_layout

    @property
    def turned_outline(self):
        """Whether the run is an outline font's, turned by right angles about a point between pixels."""
        return bool(self.quarters) and self.precise_origin is not None and self.strike is None and not self.raster

    @property
    def raster(self):
        """Whether the font is a raster or vector one: they advance by whole device pixels, not rounded through
        logical units, and pad an opaque run by a fixed overhang."""
        return self.font.background_overhang is not None

    @property
    def outline(self):
        """Whether the font is an outline one."""
        return not self.raster and not self.font.fractional_advances

    @cached_property
    def glyphs(self):
        return run_glyphs(self.font, self.characters, self.glyph_indices, self.max_pixels, raw=self.raw)

    @property
    def keeps_pixels(self):
        """Whether a level run goes by its letters' whole pixels, not by the logical units they round to."""
        level = not self.escapement % 3600 and self.strike is None and self.placement is None
        return level and self.whole_advances and self.outline and not self.advances

    @property
    def raw(self):
        return bool(self.vertical_advances) or not self.language_pack

    @cached_property
    def breaks(self):
        """Whether each glyph is a break character."""
        return break_places(self.font, self.characters, self.glyph_indices)

    @cached_property
    def widths(self):
        """A vector run's design widths."""
        return self.strike.design_widths(self.characters, self.glyph_indices, raw=self.raw)

    # The run along its baseline, in layout units.

    @property
    def on_axis(self):
        """Whether a transform leaves the baseline along a device axis."""
        return self.placement is not None and not (self.placement[0] and self.placement[1])

    @property
    def quarters(self):
        """How many right angles the run turns by; 0 off the device axes too."""
        return 0 if self.escapement % 900 else self.escapement // 900 % 4

    @cached_property
    def pens(self):
        if self.advances:
            total, *totals = accumulate((advance + self.extra for advance in self.advances), initial=0)
            return _Pens(totals[-1], [total, *(total * self.scale for total in totals)])
        scale, total, exact, spaced, device = self.scale, 0, [0], [0], [0]
        ends, begun, measured = self.item_ends, 0, 0
        # A recording DC has the exact pens of a turned outline run, not their whole pixels.
        turned = self.measured and not self.raster and self.quarters
        for number, (glyph, space) in enumerate(zip(self.glyphs, self.rounded_spaces, strict=True), 1):
            total += glyph.advance * 65536 + space * 4096
            if number in ends:
                # The next item starts on the whole pixel this one ends in, but its measure is the nearest one.
                measured += rounded(Fraction(total - begun, 65536)) * 65536
                begun = total = total // 65536 * 65536
            if self.font.fractional_advances:
                # A turned vector run places glyphs at their 28.4 pen positions.
                exact.append(Fraction(total, 65536))
            elif self.raster:
                spaced.append(Fraction(total, 65536))
                exact.append(rounded(spaced[-1]))
            else:
                # The pen rounds to a pixel before it converts to logical units, whose rounding is distinct.
                spaced.append(Fraction(total, 65536))
                device.append(rounded(spaced[-1]))
                # Halves round up on the page: down along a run that goes back over it.
                pen = spaced[-1] if turned else device[-1]
                exact.append(self._logical(pen, down=self.quarters == 2) * scale)
        if len(device) > 1 and not self.part and not turned:
            # The extent of a whole run counts whole pixels alone.
            device[-1] = total // 65536
            exact[-1] = self._logical(device[-1], down=self.quarters == 2) * scale
        spaced = None if self.font.fractional_advances else spaced
        return _Pens(measured if ends else total, exact, spaced, device if self.outline else None)

    @cached_property
    def item_ends(self):
        """How many glyphs come before the end of each item of one script, where a run is placed item by item.

        The language pack does so with characters that the ANSI code page doesn't hold, and takes no run with
        character extra. Only break extra can tell.
        """
        if self.ansi_run or self.part or self.extra or not self.outline or not any(self.rounded_spaces):
            return ()
        return {indices[-1] + 1 for _, indices in itemize_letters(self.characters, range(len(self.characters)))}

    @property
    def box_pens(self):
        """Where the opaque cell takes each glyph to be: of characters, by logical units however they are drawn,
        unless spaced or by whole pixels."""
        if self.spaced:
            return self.pens.spaced
        whole = self.glyph_indices is not None or self.keeps_pixels
        return self.pens.device if whole and self.pens.device is not None and not self.quarters else self.pens.exact

    @cached_property
    def inverse_scale(self):
        """Logical units per device pixel along the run, in the float32 steps whose error decides a half.

        Level text on a page stretched one way inverts the page's whole matrix, other text its own scale.
        """
        along, across = float32(float(self.scale)), float32(float(self.vertical_scale))
        if along == across or self.escapement % 3600:
            return float32(1 / along)
        return float32(across / float32(along * across))

    def _logical(self, pen, *, down=False):
        """A device length in whole logical units; a half rounds up, or ``down``."""
        length = float32(pen * self.inverse_scale)
        return -rounded(-length) if down else rounded(length)

    @property
    def spaced(self):
        """Whether character extra has an outline run placed and measured by pens between pixels."""
        return bool(self.extra) and self.pens.spaced is not None

    @cached_property
    def rises(self):
        """How far paired advances lower the baseline before each glyph and after the last."""
        steps = self.vertical_advances or (0,) * len(self.glyphs)
        return list(accumulate((-step * self.vertical_scale for step in steps), initial=0))

    @cached_property
    def width(self):
        """The run's length along its baseline."""
        total, scale = self.pens.total, self.scale
        if self.advances:
            return total * scale
        if self.device_run and self.alignment.horizontal == TA_CENTER:
            # A non-uniform GM_ADVANCED scale centres by the device advance,
            # without logical rounding.
            return Fraction(total // 65536)
        if self.device_layout and self.font.fractional_advances:
            # The driver's sum, before it rounds each advance.
            scale = self.strike.advance_scale
            lost = sum(w * scale - glyph.advance for w, glyph in zip(self.widths, self.glyphs, strict=True))
            return Fraction(rounded((Fraction(total, 65536) + lost) * 16), 16)
        if self.placement is not None and not self.device_layout and _turns(self.transform):
            return Fraction(rounded(Fraction(total, 4096)), 16)
        if self.raster:
            return -(-total // 65536)
        if self.keeps_pixels:
            return Fraction(total // 65536)
        # The logical extent: the device advance through the float32 inverse scale, rounded.
        return self._logical(total // 65536) * scale

    @cached_property
    def aligned_x(self):
        """Where the alignment starts the run, from the reference point's pixel.

        A run whose precise reference point is known starts where ``rounded_pens`` puts it instead.
        """
        width, horizontal = self.width, self.alignment.horizontal
        if horizontal == TA_RIGHT:
            if self.device_layout or self.placement is not None and _turns(self.transform):
                return self.x - width  # The device point rounds, not the width.
            return self.x - rounded(width)
        if horizontal == TA_CENTER:
            if self.mirrored_layout or self.extra_pixel_after:
                return self.x - rounded(width) // 2
            # Monochrome GDI places cached glyphs at integer origins. Centering an
            # odd-width run puts the extra pixel before the reference point, not a
            # fractional mask phase.
            return self.x - floor(width / 2 + Fraction(1, 2))
        return self.x

    @cached_property
    def turned_origin(self):
        """The precise reference point along and across a run turned by right angles, from the reference point's
        pixel. Where the run goes back along a device axis, half a pixel rounds down."""
        if self.precise_origin is None or not self.quarters:
            return self.precise_origin
        dx, dy = (
            Fraction(floor(value * 16), 16) - pixel
            for value, pixel in zip(self.precise_origin, (self.x, self.y), strict=True)
        )
        back = Fraction(1, 16)
        along, across = ((-dy - back, dx), (-dx - back, -dy - back), (dy, -dx - back))[self.quarters - 1]
        return self.x + along, self.y + across

    @cached_property
    def rounded_pens(self):
        """The run's start, and each pen's offset from it across and down, as GDI rounds them to layout units."""
        exact, rises, precise = self.pens.exact, self.rises, self.turned_origin
        if self.placement is not None:
            offsets = exact
        elif self.advances and not self.vertical_advances and self.glyph_indices is None:
            offsets = _horizontal_script_offsets(self.characters, self.glyphs, exact)
        else:
            offsets = exact if self.font.fractional_advances else [rounded(offset) for offset in exact]
        if precise is None:
            return self.aligned_x, offsets, rises
        turned = self.quarters
        if not self.advances:
            # Without advances the glyphs go by their device advances and the extra between them if they have
            # glyph indices or character extra, in a raster font, or in a face that GDI finds maps a few test
            # characters (``FontFace.whole_advances``), otherwise by the logical units that they round to.
            spaced = self.raster or self.extra or self.whole_advances or self.glyph_indices is not None
            if turned:
                exact = self.turned_pens
            elif spaced and self.pens.spaced is not None:
                exact = self.pens.spaced
            offsets = [rounded(pen) for pen in exact]
        # Each glyph's pixel comes of the precise reference point and its 28.4 offset. Alignment moves the run back
        # before the pixel is taken of a turned run or through a transform that reflects an axis, otherwise in whole
        # pixels.
        steps, falls = _fixed_steps(exact), _fixed_steps(rises)
        back, up = self.alignment.back((steps[-1], falls[-1]))
        start, top = (floor(value * 16) + 8 for value in precise)
        if self.reflected or turned:
            start, back = start - back, 0
        kept = [offset - rounded(pen) for offset, pen in zip(offsets, exact, strict=True)]
        offsets = [((start + step) >> 4) - (start >> 4) + extra for step, extra in zip(steps, kept, strict=True)]
        if self.vertical_advances:
            # Each rise likewise comes of the precise reference point, which a turned run moves back by them too.
            first = top - up if turned else top
            rises = [((first + step) >> 4) - (top >> 4) for step in falls]
        return (start >> 4) - ((back + 8) >> 4), offsets, rises

    @cached_property
    def turned_pens(self):
        """The pens that place an outline run turned by right angles."""
        if self.spaced or self.glyph_indices is not None and self.pens.spaced is not None:
            return self.pens.spaced
        return self.pens.device if self.whole_advances and not self.advances else self.pens.exact

    @property
    def turned_end(self):
        """The length of such a run, and of an upright one with character extra, in whole 28.4 units."""
        return Fraction(_fixed_steps(self.turned_pens[-1:])[0], 16)

    @cached_property
    def rounded_spaces(self):
        """The character and break extra after each glyph, in whole 28.4 units."""
        return self._spaces(self.scale * self.device_scale)

    def _spaces(self, scale, stretch=1):
        """That extra, at a scale along the baseline that stretches the glyphs' own advances."""
        count, justified = self.justification
        extra, justified = _fixed_steps((self.extra * scale, justified * scale))
        advances = [glyph.advance * 16 * stretch for glyph in self.glyphs]
        return glyph_spaces(advances, self.breaks, extra, count, justified)

    @property
    def start_x(self):
        return self.rounded_pens[0]

    @cached_property
    def baseline(self):
        ascent, descent = self.font.alignment_cell or (self.font.ascent, self.font.descent)
        offset = {0: ascent, TA_BOTTOM: -descent, TA_BASELINE: 0}[self.alignment.vertical]
        baseline = self.y + (-offset if self.upended else offset)
        if self.mirrored_layout and self.alignment.horizontal:
            # Mirroring the run's reference edge translates both components of
            # paired spacing, while glyph order and individual offsets stay LTR.
            height = rounded(self.rises[-1])
            baseline -= height if self.alignment.horizontal == TA_RIGHT else height // 2
        return baseline

    # From layout units to the device.

    @property
    def placement(self):
        """The matrix from logical layout offsets to the device, for a vector run under a transform."""
        return self.font.placement

    @property
    def transform(self):
        return self.font.transform

    @property
    def device_reference(self):
        return self.reference or (self.x, self.y)

    def _transformed(self, px, py, start=None):
        """A point through ``placement``, about the reference point.

        ``start`` gives a run's start and the device move back to it from the
        reference point; the point then lies from there.
        """
        m11, m12, m21, m22 = self.placement
        dx, dy = float(px - (self.x if start is None else start[0])), float(py - self.y)
        if self.escapement % 900:
            # Turned in logical units and truncated to 28.4, then transformed.
            sine, cosine = text_rotation(self.escapement)
            dx, dy = (
                int(float32(float32(dx * cosine) + float32(dy * sine)) * 16) / 16,
                int(float32(float32(dy * cosine) - float32(dx * sine)) * 16) / 16,
            )
            m11, m12, m21, m22 = self.transform
        dx, dy = dx * m11 + dy * m21, dx * m12 + dy * m22
        if start is not None:
            dx, dy = dx + start[1][0], dy + start[1][1]
        rx, ry = self.device_reference
        return rx + dx, ry + dy

    @cached_property
    def _centred_start(self):
        """The start of a centred run turned under a transform.

        It moves back along its device baseline by half the mapped run
        length, truncated to 28.4.
        """
        if self.placement is None or not self.escapement % 900 or self.alignment.horizontal != TA_CENTER:
            return None
        rx, ry = self.device_reference
        x, y = self._transformed(self.aligned_x, self.y)
        return self.aligned_x, (int((x - rx) * 16) / 16, int((y - ry) * 16) / 16)

    def _project(self, px, py, *, snap=True):
        """A point of the layout on the device, rounded to a pixel if it is to ``snap``."""
        if self.placement is not None:
            px, py = self._transformed(px, py, self._centred_start)
            return (rounded(px), rounded(py)) if snap else (px, py)
        if not self.escapement % 3600:
            return px, py
        sine, cosine = text_rotation(self.escapement)
        dx, dy = float32(px - self.x), float32(py - self.y)
        dx, dy = (
            float32(float32(dx * cosine) + float32(dy * sine)),
            float32(float32(dy * cosine) - float32(dx * sine)),
        )
        return (self.x + rounded(dx), self.y + rounded(dy)) if snap else (self.x + dx, self.y + dy)

    # What the run draws and leaves.

    @cached_property
    def origins(self):
        """Each glyph's origin on the baseline, in device pixels."""
        start, offsets, rises = self.rounded_pens
        return [
            self._project(start + offset, self.baseline + rounded(rise))
            for offset, rise in zip(offsets[:-1], rises[:-1], strict=True)
        ]

    @property
    def position(self):
        """The current position that TA_UPDATECP leaves; a centred run leaves it as it was."""
        if not self.alignment.moves:
            return None
        if (end := self.advance_vector) is not None:
            steps = self.alignment.onward(end)
            return tuple(x + Fraction(step, 16) for x, step in zip(self.device_reference, steps, strict=True))
        width, height = self.travel, self.rises[-1]
        if self.turned_outline:
            height = Fraction(_fixed_steps((height,))[0], 16)
        width, rise = self.alignment.onward((width, height))
        if self.mirrored_layout or self.turned_outline:
            height = rise
        return self._project(self.x + width, self.y + height, snap=False)

    @property
    def travel(self):
        """How far the run takes the current position, and the rules of a turned outline font.

        An outline run of a WMF's text placed by its own advances sums its words, each with the space after it and
        rounded to logical units alone, or with character extra takes its exact length. Its opaque cell and its
        alignment go by the whole run, as does all text in an EMF.
        """
        own = not self.advances and self.pens.device is not None and self.strike is None and self.placement is None
        if own and self.spaced:
            return self.turned_end
        if not own or self.whole_advances:
            return self.turned_end if self.turned_outline else self.width
        pens = self.pens.device
        words = {end for end, character in enumerate(self.characters or "", 1) if character == " " and self.coded}
        steps = pairwise(sorted({0, *words, len(pens) - 1}))
        length = self.scale * sum(
            self._logical(pens[end] - pens[start], down=self.quarters == 2) for start, end in steps
        )
        return Fraction(_fixed_steps((length,))[0], 16) if self.turned_outline else length

    @property
    def advance_vector(self):
        """The run's advance on the device in 28.4, where GDI places the glyphs by such vectors; else None."""
        return None

    @property
    def extents(self):
        """The logical partial extents, where the glyphs' own advances place them."""
        if self.advances:
            return ()
        bitmaps = isinstance(self.font.primary, BitmapRaster) or (
            self.raster and self._stretched_out and self.pens.spaced is not None
        )
        if self.measured and not self.part and bitmaps:
            return self._bitmap_extents()
        if self.strike is not None and self.placement is not None and not self.vertical_advances:
            transform = self.transform
            if _turns(transform) or self.escapement % 900 and not _only_scales(transform):
                # Under a turning or shearing transform the driver's sums
                # convert by a logical unit's length along the device baseline.
                spacing = [length for length, _ in self.driver_spacing]
                unit = self.strike.baseline_unit(transform) * float(self.scale)
                return self.strike.driver_extents(self.widths, self.escapement, spacing=spacing, unit=unit)
        return tuple(rounded(offset / self.scale) for offset in self.pens.exact[1:])

    @property
    def _stretched_out(self):
        return bool(self.extra or any(self.justification))

    def _bitmap_extents(self):
        """What GDI measures of text in a bitmap font, for a recording.

        A fixed-pitch font counts its one rounded width for every letter, so
        these can add up to less or more than the run's length.
        """
        if self.grows and not self._stretched_out and not self.escapement and self.font.primary.cell_width:
            return tuple(accumulate(rounded(glyph.advance / self.scale) for glyph in self.glyphs))
        ends = self.pens.spaced[1:]
        if self.grows and ends:
            # The end of a whole run counts whole pixels alone, as an outline font's.
            ends = [*map(rounded, ends[:-1]), floor(ends[-1])]
        if self._stretched_out:
            return tuple(map(self._logical, ends))
        return tuple(rounded(end / self.scale) for end in ends)

    @cached_property
    def driver_spacing(self):
        """The extra after each glyph under a transform; see ``VectorStrike.driver_spacing``."""
        # A run laid out in device pixels has only the signs left in its transform.
        transform = tuple(value * self.scale for value in self.transform)
        return self.strike.driver_spacing(self.widths, self.breaks, self.extra, self.justification, transform)

    # The opaque background.

    @property
    def background(self):
        if not self.opaque:
            return None
        if self.vertical_advances and self.escapement % 3600:
            start, _, rises = self.rounded_pens
            return paired_background(
                [self._reach(glyph) for glyph in self.glyphs],
                self.pens.exact[:-1],
                self.rises[:-1],
                start,
                self.baseline + rounded(rises[0]),
                self.font.background_cell,
                self.x,
                self.y,
                self.escapement,
                filtered=self.filtered,
            )
        return self._past_far_edge(self.box)

    def _past_far_edge(self, box):
        """The box of an outline run turned by right angles, or a vector run reflected too, which also covers its far
        edge along the run: its bottom, or its right edge reading leftward."""
        upright = self.raster or self.placement is not None
        axis = None if self.font.opaque_cell is None and upright else _vector_run_axis(self.escapement, self.placement)
        if axis is None:
            return box
        xs, ys = zip(*box, strict=True)
        # A recording DC counts another pixel beside the start of PostScript outlines.
        further = 1 + (self.measured and self.quarters in (1, 2) and getattr(self.font.primary, "postscript", False))
        left, top, right, bottom = min(xs), min(ys), max(xs) + further * (axis == 0), max(ys) + further * (axis == 1)
        return (left, top), (right, top), (right, bottom), (left, bottom)

    @property
    def box(self):
        """The corners of the run's cell on the device."""
        left, top, right, bottom = self.cell
        corners = (left, top), (right, top), (right, bottom), (left, bottom)
        if self.font.opaque_cell is None or not (self.escapement % 900 or self.placement is not None):
            return tuple(self._project(px, py) for px, py in corners)
        # A turned or transformed vector run's opaque box keeps 28.4 corners.
        x, y, escapement = self.x, self.y, self.escapement
        if escapement % 900:
            return tuple(
                _escaped_corner(px, py, x, y, self.baseline, escapement, self.transform, self.device_reference)
                for px, py in corners
            )
        corners = [_fixed_corner(px, py, x, y, self.placement, self.device_reference) for px, py in corners]
        if not self.device_layout:
            return tuple(corners)
        # It reaches whole pixels from the one that the run starts on.
        sx, sy = self._project(self.start_x, self.baseline, snap=False)
        return tuple((px + rounded(sx) - sx, py + rounded(sy) - sy) for px, py in corners)

    @property
    def cell(self):
        """The run's opaque cell in layout units: left, top, right and bottom."""
        font, baseline = self.font, self.baseline
        start, offsets, rises = self.rounded_pens
        above, below = font.opaque_cell or font.alignment_cell or (font.ascent, font.descent)
        left, top, right, bottom = self._cell_left(), baseline - above, self._cell_right(), baseline + below
        if self.filtered and not self.escapement % 1800:
            left, right = left - 1, right + 1
        elif self.filtered and not self.escapement % 900:
            top, bottom = top - 1, bottom + 1
        if self.vertical_advances:
            # PDY uses the positioned glyph bounds rather than one horizontal
            # cell strip. Horizontal bounds include the run origin and final
            # advance, plus protruding ink; GDI includes the rightmost column.
            inks = [start + dx + glyph.bearing[0] for glyph, dx in zip(self.glyphs, offsets[:-1], strict=True)]
            left = min([left, *inks])
            # A raster run's cells already hold bold's pixel.
            right += 1 - (font.background_overhang[1] if self.raster else 0)
            highest, lowest = rounded, rounded
            if self.raster and self.placement is None:
                # A raster run's cell covers every pixel that its rises reach into.
                highest, lowest, rises = floor, ceil, self.rises
            top += highest(min(rises[:-1], default=0))
            bottom += lowest(max(rises[:-1], default=0))
        elif not self.raster and font.opaque_cell is None and self.reflected and not self.escapement % 3600:
            # Through a transform that reflects an axis the opaque cell covers its far edge.
            right += 1
        return left, top, right, bottom

    @cached_property
    def filtered(self):
        """Whether ClearType widens the cell.

        Its filter adds a column on either side of a glyph, which does not
        count here. Instead the whole cell is a pixel wider on the device, on
        both sides and whichever way the run goes.
        """
        return not self.measured and any(glyph.channels == 3 for glyph in self.glyphs)

    @property
    def background_width(self):
        total, scale = self.pens.total, self.scale
        if self.advances:
            return ceil(Fraction(rounded(total * scale * 16), 16))
        if self.spaced:
            return ceil(self.pens.spaced[-1])
        if self.raster:
            # Spacing a raster run in 16.16 fixed point leaves a fraction that the
            # opaque cell rounds up.
            return -(-total // 65536)
        if self.whole_advances:
            # A face that goes by whole pixels keeps the letters' own length.
            return -(-total // 65536)
        if self.measured and not self.device_run:
            # A recording DC bounds the run by its rounded logical extent, in 28.4.
            extent = self._logical(Fraction(total, 65536), down=self.quarters == 2)
            return ceil(Fraction(rounded(extent * scale * 16), 16))
        if self.device_run or not self.mixed_run:
            # The cell takes the rounded logical extent, in 28.4.
            return ceil(Fraction(rounded(rounded(unscaled(Fraction(total // 65536), scale)) * scale * 16), 16))
        # A run of characters of the ANSI code page and of others floors it, unless a non-uniform GM_ADVANCED scale
        # draws the run.
        return ceil((Fraction(total, 65536) // scale) * scale)

    def _reach(self, glyph):
        """Where a glyph with paired advances starts and ends along the baseline, from its origin.

        A turned run without them starts, and with ClearType ends, by the same places.
        """
        source = glyph.source
        if not self.outline or not glyph.covered or source is None:
            return glyph.background_ink_span
        if source.turned_samples() and glyph.size[0]:
            # Upside down, the filter's column past the end counts, though not the one before the start.
            start, end = self._ink(glyph)
            return (source.sampled_start(glyph.index) if self.quarters == 2 else start), end
        return tuple(Fraction(edge, 16) for edge in glyph.source.ink_reach(glyph.index))

    def _ink(self, glyph):
        """Where a glyph's bitmap starts and ends along the baseline, from its origin."""
        axis = self.quarters % 2
        start, end = glyph.bearing[axis], glyph.bearing[axis] + glyph.size[axis]
        return (-end, -start) if self.quarters in (1, 2) else (start, end)

    @property
    def _ignores_ink(self):
        """Whether a recording DC takes the advances alone for the box, as it does unless the font has all of
        ``WHOLE_ADVANCE_CHARACTERS``. Where the text goes back, up or down, or by an extra, it looks at the ink."""
        plain = min(self.advances, default=0) >= 0 and not self.extra and not any(self.vertical_advances)
        return plain and self.measured and self.outline and not self.whole_advances

    def _cell_right(self):
        """The cell's right edge, which also covers protruding ink, even with negative spacing or a final explicit
        advance smaller than the black box. A raster font's run instead reaches past its end, and past each advance
        cell, by the font's fixed overhangs."""
        start, end = self.start_x, self.start_x + self.background_width
        if self.advances and self._ignores_ink:
            return max(end, start + 1)
        # A recording DC goes by the advances alone, of text without a width by a pixel. Where the driver measures whole
        # pixels, it has the glyphs' ink too.
        plain = self.measured and not self.advances and not self.spaced
        slant = self.font.background_overhang[0] if self.raster else 0
        reaches = [end + slant, start + 1] if plain else [end]
        if plain and self.whole_advances:
            reaches += [
                ceil(start + pen) + glyph.reach for glyph, pen in zip(self.glyphs, self.box_pens[:-1], strict=True)
            ]
        for glyph, pen in () if plain else zip(self.glyphs, self.box_pens[:-1], strict=True):
            if not glyph.covered:
                continue
            if self.raster:
                ink = (glyph.background_ink_span or (0, 0))[1]
                reaches.append(ceil(start + pen + max(glyph.advance, ink)) + self.font.background_overhang[0])
            elif not glyph.size[0]:
                # A blank glyph's bitmap is a pixel wide.
                reaches.append(ceil(start + pen) + 1)
            elif self.filtered and self.quarters:
                reaches.append(ceil(start + pen + self._reach(glyph)[1]))
            elif self.filtered:
                # ClearType ink counts from the glyph's logical offset in 28.4.
                reaches.append(ceil(start + Fraction(rounded(pen * 16), 16) + glyph.last_column))
            else:
                reaches.append(ceil(start + pen + max(self._ink(glyph)[1], glyph.reach)))
        right = max(reaches) + (self.font.background_overhang[1] if self.raster else 0)
        if not self.font.bold_overflow:
            return right
        # A simulated bold vector run reaches past its end by as much as any
        # of its glyphs reaches past that glyph's advance.
        overflows = [
            glyph.bearing[0] + glyph.size[0] - glyph.advance if glyph.overflow is None else glyph.overflow
            for glyph in self.glyphs
            if glyph.size[0]
        ]
        return max(right, end + max(overflows, default=0))

    def _cell_left(self):
        """The cell's left edge, which widens over protruding ink to the glyph bitmap's first column.

        A recording DC bounds only a run with explicit advances or character
        extra so, and a run whose extent is floored is not.
        """
        start = self.start_x
        widened = (
            self.advances or self.spaced or not self.measured and (self.device_run or self.ansi_run or self.covers_ink)
        )
        if self.raster or not widened or self._ignores_ink:
            return start
        inks = [
            start + rounded(pen) + (self._reach(glyph)[0] if self.quarters else glyph.first_column)
            for glyph, pen in zip(self.glyphs, self.box_pens[:-1], strict=True)
            if glyph.size[0] and glyph.covered
        ]
        # A blank glyph is one pixel after the start; where the text goes back over the page, some have it before.
        inks += [
            start + rounded(pen) - 1
            for glyph, pen in zip(self.glyphs, self.box_pens[:-1], strict=True)
            if self.quarters and glyph.source is not None and glyph.source.blank_begins_before(glyph.index)
        ]
        return min([start, *inks])

    # Underline and strikeout.

    @property
    def rules(self):
        strike = self.strike
        if strike is not None and strike.rules and (self.escapement % 900 or self._slants_on_device):
            return self._slanted_rules()
        # A decoration is (offset above the baseline, thickness), optionally
        # followed by a shift right and a trim from the right end of each span.
        rules = []
        for decoration in self.font.decorations:
            offset, thickness, shift, trim = (*decoration, 0, 0)[:4]
            for x, y, width in self._rule_spans():
                left, right, top = x + shift, x + shift + width - trim, y - offset
                corners = (left, top), (right, top), (right, top + thickness), (left, top + thickness)
                rules.append(tuple(self._project(px, py) for px, py in corners))
        return tuple(rules)

    def _rule_spans(self):
        """The left end, baseline and width of each span that has rules: the run, or each glyph with paired advances."""
        start, offsets, rises = self.rounded_pens
        if not self.vertical_advances:
            if self.turned_outline:
                # An edge between pixels rounds up on the page, whichever way the run goes.
                length = ceil(self.travel) if self.quarters == 3 else floor(self.travel)
                return [(start, self.baseline, length)]
            # A turned raster run with explicit advances has its rules end at the pixel where it does.
            whole = self.raster and self.advances and self.reflected and self.precise_origin is not None
            return [(start, self.baseline, offsets[-1] if whole else rounded(self.width))]
        overhang = self.font.background_overhang[0] if self.raster else 0
        inks = [self._reach(glyph) if self.quarters else glyph.ink_span for glyph in self.glyphs]
        return [
            (start + dx + left, self.baseline + rounded(dy), right - left + overhang)
            for (left, right), dx, dy in zip(inks, offsets[:-1], rises[:-1], strict=True)
        ]

    @property
    def _slants_on_device(self):
        """Whether a GM_ADVANCED transform slants the baseline on the device."""
        if self.placement is None or self.vertical_advances:
            return False
        sine, cosine = text_rotation(self.escapement)
        return all(cosine * self.transform[axis] - sine * self.transform[axis + 2] for axis in (0, 1))

    @property
    def device_scale(self):
        """Device pixels to a unit of the strike's layout, under a transform that only scales."""
        transform = self.transform
        return Fraction(transform[0]) if transform is not None and _only_scales(transform) else 1

    @cached_property
    def fixed_steps(self):
        """The 28.4 steps of explicit advances, else the extra after each width; None for either not in play."""
        scale, device = self.scale, self.device_scale
        if self.advances:
            return [float((advance + self.extra) * scale * device * 16) for advance in self.advances], None
        if not self.extra and not any(self.justification):
            return None, None
        return None, [float(space) for space in self.rounded_spaces]

    def _slanted_rules(self):
        """Each rule from the first glyph's pixel origin on the baseline, built in device pixels through the
        logical-to-device matrix."""
        x, y = self._rule_start()
        device, matrix = 1, None
        if self.placement is not None:
            scales = _only_scales(self.transform)
            device, matrix = (self.transform[0], None) if scales else (1, self.transform)
        steps, spacing = self._rule_steps()
        rules = self.strike.slanted_rules(self.widths, self.escapement, device, matrix, spacing=spacing, steps=steps)
        return tuple(parallelogram(x * 16 + sx, y * 16 + sy, along, across) for (sx, sy), along, across in rules)

    def _rule_start(self):
        return self._project(self.start_x, self.baseline)

    def _rule_steps(self):
        return self.fixed_steps if self._slants_on_device else (None, None)


class _DriverRun(_Run):
    """A vector run that a transform turns, without explicit advances.

    GDI places each glyph in 28.4 from the reference point, less the font's
    ascent or descent vector, by the sum of the font driver's 32.32 advance
    vectors rounded half up; alignment moves every glyph back by the rounded
    sum, and each position rounds to a pixel.
    """

    @cached_property
    def steps(self):
        """Each glyph's advance vector with the extra after it."""
        return [
            (dx + sx, dy + sy)
            for (dx, dy), (_, (sx, sy)) in zip(
                map(self.strike.driver_advance, self.widths), self.driver_spacing, strict=True
            )
        ]

    @cached_property
    def total(self):
        return [floor(sum(step[axis] for step in self.steps) + 0.5) for axis in (0, 1)]

    @property
    def advance_vector(self):
        return self.total

    @cached_property
    def start(self):
        reference, back = self.device_reference, self.alignment.back(self.total)
        return [int(x * 16) - drop - moved for x, drop, moved in zip(reference, self._drop(), back, strict=True)]

    def _drop(self):
        return self.strike.driver_drop(self.alignment.vertical)

    @cached_property
    def origins(self):
        (x, y), sum_x, sum_y, origins = self.start, 0.0, 0.0, []
        for dx, dy in self.steps:
            origins.append(((x + floor(sum_x + 0.5) + 8) >> 4, (y + floor(sum_y + 0.5) + 8) >> 4))
            sum_x, sum_y = sum_x + dx, sum_y + dy
        return origins

    @property
    def background(self):
        """A 28.4 parallelogram from the run's start: along the baseline to its rounded length plus the overhang,
        across from the ascent to the descent. Along a device axis it is any run's box, unless the page leans."""
        if not self.opaque:
            return None
        if self.on_axis and not all(self.placement[2:]):
            return super().background
        box = self.strike.driver_box(self.widths, self.total, [length for length, _ in self.driver_spacing])
        return _offset_from(self.start, box)

    @property
    def rules(self):
        """One parallelogram per rule from the run's start rounded to a pixel, offset by the driver's whole-pixel rule
        vector, along the rounded sum of the advances and across its thickness vector."""
        if not self.strike.rules:
            return super().rules
        x, y = ((value + 8) & ~15 for value in self.start)
        return tuple(
            parallelogram(x + ox, y + oy, self.total, across) for (ox, oy), across in self.strike.driver_rules()
        )


class _ExplicitRun(_Run):
    """A vector run that a transform turns or shears, with explicit advances.

    GDI places each glyph by the logical sum of those before it along the
    device baseline: see ``VectorStrike.placed_layout``.
    """

    @cached_property
    def start(self):
        x, y = self.device_reference
        return int(x * 16), int(y * 16)

    @cached_property
    def placed(self):
        """The glyphs' origins and the box's corners, in 28.4 from the reference point, and the run's advance."""
        dx, dy = self.strike.driver_drop(self.alignment.vertical)
        advances = [advance + self.extra for advance in self.advances]
        unit = self.strike.baseline_unit(self.transform) * float(self.scale)
        return self.strike.placed_layout(self.widths, (advances, unit), self.alignment, (-dx, -dy))

    @property
    def advance_vector(self):
        return self.placed[2]

    @cached_property
    def origins(self):
        x, y = self.start
        return [((x + dx + 8) >> 4, (y + dy + 8) >> 4) for dx, dy in self.placed[0]]

    @property
    def box(self):
        _, _, down_x, down_y = self.placement
        if self.on_axis and not (down_x and down_y):
            return super().box
        # A sheared run's box leans, on a level baseline too.
        return _offset_from(self.start, self.placed[1])

    def _rule_spans(self):
        if not self.on_axis:
            return super()._rule_spans()
        # An edge between pixels rounds up on the page, whichever way the run goes, as an outline font's does.
        length = abs(ceil(Fraction(sum(self.advance_vector), 16)))
        return [(self.rounded_pens[0], self.baseline, length if self.width >= 0 else -length)]


class _SlantedRun(_Run):
    """A vector run with a slanted escapement: each glyph lies at its 28.4 origin rounded half up to a whole pixel.

    Under GM_ADVANCED a transform that only scales keeps the same layout, in
    logical units mapped to the device by that scale.
    """

    @cached_property
    def reference_point(self):
        """The reference point's device position, from which the origins and the box are offsets."""
        return self.device_reference if self.placement is not None else self.precise_origin or (self.x, self.y)

    @property
    def least_scale(self):
        """The layout's pixels to a logical unit: the smaller axis's, where the page then stretches the run."""
        slant = self.strike.slant
        return Fraction(self.scale) if slant is None else Fraction(self.scale) / Fraction(slant[0])

    @cached_property
    def rounded_spaces(self):
        """The extra in the layout's units, which rounds on the device: along the baseline as the page stretches it."""
        if self.strike.slant is None:
            return super().rounded_spaces
        stretch = Fraction(self.strike.baseline_stretch(self.escapement))
        return [space / stretch for space in self._spaces(self.least_scale * self.device_scale * stretch, stretch)]

    @cached_property
    def placed(self):
        """The glyphs' origins and the box's corners, in 28.4 from the reference point, and the run's advance."""
        strike, device, (steps, spacing) = self.strike, self.device_scale, self.fixed_steps
        placed = None
        if self.advances:
            # GDI places explicit advances by their logical sums.
            unit = float32(float32(strike.driver_frame(self.escapement).unit * 16) * float(self.least_scale * device))
            placed = [advance + self.extra for advance in self.advances], unit
        return strike.slanted_layout(
            self.widths, self.escapement, self.alignment, device, spacing=spacing, steps=steps, placed=placed
        )

    @cached_property
    def paired(self):
        """The glyphs' origins with paired advances, the run's advance, its start and each glyph's centre.

        GDI places paired advances as it places glyphs turned apart from the
        run, laid out at the smaller axis's scale and mapped through the page
        stretch: the steps are at the scale along the run and the rises at the
        one across it, which are the page's x and y scales at a slant.
        """
        least, fall = self.strike.slant or (1, 1)
        rise = Fraction(self.vertical_scale) * self.device_scale * 16 / Fraction(fall)
        frame = []
        origins, end = self.strike.paired_origins(
            self.widths,
            self.escapement,
            self.alignment,
            steps=[step / float(least) for step in self.fixed_steps[0]],
            rises=[float(value * rise) for value in self.vertical_advances],
            frame=frame,
        )
        return origins, end, *frame[:2]

    @cached_property
    def origins(self):
        x, y = self.reference_point
        origins = self.paired[0] if self.vertical_advances else self.placed[0]
        return [(floor(x + Fraction(dx + 8, 16)), floor(y + Fraction(dy + 8, 16))) for dx, dy in origins]

    @property
    def advance_vector(self):
        return None if self.vertical_advances else self.placed[2]

    @property
    def position(self):
        position = super().position
        if position is None or not self.vertical_advances:
            return position
        # The current position moves by the run's end, or back to its start.
        return tuple(x + Fraction(step, 16) for x, step in zip(self.device_reference, self.paired[1], strict=True))

    @property
    def extents(self):
        """A slanted run reports the driver's summed advances."""
        if self.advances:
            return ()
        least, spacing = self.least_scale * self.device_scale, self.fixed_steps[1]
        if spacing is not None and self.strike.slant is not None:
            # The driver's advances are as long as the page stretches them.
            stretch = self.strike.baseline_stretch(self.escapement)
            spacing = [space * stretch for space in spacing]
        return self.strike.driver_extents(self.widths, self.escapement, least, spacing)

    @property
    def background(self):
        return self.box if self.opaque else None

    @property
    def box(self):
        x, y = self.reference_point
        if not self.vertical_advances:
            return tuple((x + Fraction(dx, 16), y + Fraction(dy, 16)) for dx, dy in self.placed[1])
        # The box bounds the glyphs' cells, each lifted by its rise.
        _, _, (dx, dy), centres = self.paired
        start = floor(x * 16) + dx, floor(y * 16) + dy
        return self.strike.oriented_box(self.widths, centres, start, self.escapement)

    @property
    def rules(self):
        if not self.strike.rules:
            return ()
        if not self.vertical_advances:
            return self._slanted_rules()
        # Paired advances draw each glyph's rules from its pixel origin.
        return tuple(
            parallelogram(x * 16 + ox, y * 16 + oy, along, across)
            for (x, y), rules in zip(self.origins, self.strike.oriented_rules(self.widths), strict=True)
            for (ox, oy), along, across in rules
        )

    def _rule_start(self):
        return self.origins[0] if self.origins else super()._rule_start()

    def _rule_steps(self):
        return self.fixed_steps


class _ScaledSlantedRun(_DriverRun, _SlantedRun):
    """A slanted run without explicit advances under a transform that scales it.

    The driver's sums place it, but it reports extents as any slanted run.
    """


class _TurnedRun(_SlantedRun):
    """A vector run turned by right angles: its glyphs lie as in a slanted run."""

    @property
    def box(self):
        """Whole pixels from the one that the run starts on, outward to cover the run's cell."""
        if self.vertical_advances or not self.origins:
            return super().box
        (x, y), (sx, sy) = self.origins[0], self.placed[0][0]
        xs, ys = zip(*((dx - sx, dy - sy) for dx, dy in self.placed[1]), strict=True)
        left, right, top, bottom = x + (min(xs) >> 4), x - (-max(xs) >> 4), y + (min(ys) >> 4), y - (-max(ys) >> 4)
        return self._past_far_edge(((left, top), (right, top), (right, bottom), (left, bottom)))


def _fixed_steps(offsets):
    """Offsets in 28.4, rounded half away from zero."""
    return [int(abs(offset) * 16 + Fraction(1, 2)) * (-1 if offset < 0 else 1) for offset in offsets]


def _offset_from(start, corners):
    """28.4 corners given from a 28.4 point, in pixels."""
    x, y = start
    return tuple((Fraction(x + dx, 16), Fraction(y + dy, 16)) for dx, dy in corners)


def parallelogram(x, y, along, across):
    """The corners, in pixels, of the 28.4 parallelogram that two vectors span from a point."""
    (ax, ay), (tx, ty) = along, across
    return _offset_from((x, y), ((0, 0), (ax, ay), (ax + tx, ay + ty), (tx, ty)))


def _horizontal_script_offsets(characters, glyphs, offsets):
    """Keep the last glyph of each item of Hangul at its natural width when squeezing.

    ScriptShape marks the last glyph of such an item, which may be a space after
    the syllables, with SCRIPT_JUSTIFY_NONE; those before it use
    SCRIPT_JUSTIFY_CHARACTER.
    ScriptApplyLogicalWidth leaves a non-adjustable glyph's natural width
    intact and applies only positive residual width at the run end. This
    affects subsequent ink placement, not the caller's logical advance sum.
    PDY and direct glyph-index output bypass this horizontal shaping step.
    """
    if not any(map(is_syllable, characters)):
        return list(map(rounded, offsets))
    ends, placed, residual = ends_of_hangul(characters), [], 0
    for i, glyph in enumerate(glyphs):
        placed.append(rounded(offsets[i] + residual))
        if i in ends:
            requested = offsets[i + 1] - offsets[i]
            residual += max(0, glyph.advance - requested)
    placed.append(rounded(offsets[-1] + residual))
    return placed


def _fixed_corner(px, py, x, y, placement, reference=None):
    """A point placed about the reference point through ``placement``, each term rounded to 28.4."""
    m11, m12, m21, m22 = placement
    rx, ry = reference or (x, y)

    def contribution(distance, coefficient):
        return fixed(float32(float32(distance) * coefficient))

    return (
        Fraction(rx * 16 + contribution(px - x, m11) + contribution(py - y, m21), 16),
        Fraction(ry * 16 + contribution(px - x, m12) + contribution(py - y, m22), 16),
    )


def _escaped_corner(px, py, x, y, baseline, escapement, transform=None, reference=None):
    """A corner of a turned vector run's box.

    The baseline's offset from the reference point, the corner's offset
    across the baseline and its offset along it each turn in logical units
    and truncate toward zero in 28.4. A GM_ADVANCED run maps their sum
    through its world-to-device transform and floors it to 28.4.
    """
    sine, cosine = text_rotation(escapement)
    rx, ry = reference or (x, y)
    m11, m12, m21, m22 = transform or (1, 0, 0, 1)

    def turned(dx, dy):
        dx, dy = float(dx), float(dy)
        return int((dx * cosine + dy * sine) * 16), int((dy * cosine - dx * sine) * 16)

    offsets = (turned(0, baseline - y), turned(0, py - baseline), turned(px - x, 0))
    u = sum(dx for dx, _ in offsets)
    v = sum(dy for _, dy in offsets)
    return (
        Fraction(rx * 16 + floor(u * m11 + v * m21), 16),
        Fraction(ry * 16 + floor(u * m12 + v * m22), 16),
    )


def _vector_run_axis(escapement, placement):
    """The device axis (0 for x, 1 for y) a right-angled vector run's box widens along, or None."""
    if placement is None:
        if not escapement % 3600 or escapement % 900:
            return None
        return 1 if escapement % 1800 else 0
    m11, m12, m21, m22 = placement
    if m11 > 0 and not m12 and m22 > 0:
        return None
    if not m12 and not m21:
        return 0
    if not m11 and not m22:
        return 1
    return None


def paired_background(inks, offsets, vertical_offsets, origin_x, baseline, cell, x, y, escapement, *, filtered=False):
    """Bound positioned glyph cells in font space, then realize their corners.

    ``inks`` are where the glyphs start and end from their origins. A box of ``filtered`` ClearType text is a pixel
    wider on both sides.
    """
    left = min(origin_x + dx + ink[0] - Fraction(1, 4) for ink, dx in zip(inks, offsets, strict=True))
    right = max(origin_x + dx + ink[1] + Fraction(1, 4) for ink, dx in zip(inks, offsets, strict=True))
    top = baseline + min(vertical_offsets) - cell[0]
    bottom = baseline + max(vertical_offsets) + cell[1]
    sine, cosine = text_rotation(escapement)

    def contribution(distance, coefficient):
        return fixed(float32(float32(distance) * coefficient))

    corners = tuple(
        (
            Fraction(x * 16 + contribution(px - x, cosine) + contribution(py - y, sine), 16),
            Fraction(y * 16 + contribution(py - y, cosine) - contribution(px - x, sine), 16),
        )
        for px, py in ((left, top), (right, top), (right, bottom), (left, bottom))
    )
    left, top = (min(p[i] for p in corners) // 1 for i in range(2))
    right, bottom = (ceil(max(p[i] for p in corners)) for i in range(2))
    if escapement % 1800:
        bottom += 1
    else:
        right += 1
    if filtered:
        left, right = left - 1, right + 1
    return ((left, top), (right, top), (right, bottom), (left, bottom))
