"""Text under general GM_ADVANCED transforms: where a run's glyphs, cells and decorations go.

A run's ``font`` is its face's, a ``TransformedFont``, which gives the baseline,
the cell and the decorations. Its ``letters`` are ``(font, glyph index)`` pairs:
another face's font draws a character that the run's own face lacks, and gives
its width and ink. Glyph origins are placed in 28.4 device units as native
general-transform placement does:

- without explicit advances, each glyph's advance vector is the notional
  advance through the matrix, in 32.32 fixed point; the vectors accumulate
  and each origin takes the accumulator's whole part;
- with explicit advances, the running logical sum is scaled to 28.4 along
  the baseline in single precision and rounded, then multiplied by the
  unit baseline vector and rounded again, both half away from zero.

The vertical alignment moves the origin by the ascent or descent vector, the
horizontal alignment by the whole or half total advance (halved toward zero),
and each origin then rounds to a pixel, ``(p + 8) >> 4``.
"""

from dataclasses import dataclass
from fractions import Fraction
from itertools import accumulate, pairwise
from math import floor, hypot, sqrt
from operator import add

from .constants import TA_BOTTOM
from .freetype_face import UnrealizedFont
from .gdi_math import sincos_degrees
from .numeric import efloat_sqrt, float32, half_away, unscaled
from .transformed_font import TransformedFont, matrix_column, unit_vector


def escapement_unit(escapement, world_to_device):
    """GDI's device unit vector along an escapement, and the 28.4 length of a logical unit along it.

    The escapement's world unit vector, its cosine taken as the sine of
    the angle plus 90 degrees, goes through the world-to-device matrix in
    single precision; GDI's truncated square root gives its length. None
    where the transform collapses it.
    """
    f = float32
    m11, m12, m21, m22 = world_to_device
    angle = -escapement % 3600
    if not (m12 or m21) and not angle % 900:
        quarter = angle // 900
        scale = f(m22 * 16) if quarter & 1 else f(m11 * 16)
        if not scale:
            return None
        scale = -scale if quarter & 2 else scale
        sign = -1.0 if scale < 0 else 1.0
        return ((0.0, sign) if quarter & 1 else (sign, 0.0)) + (abs(scale),)
    degrees = f(f(angle) / 10)
    x, y = sincos_degrees(f(degrees + 90))[0], sincos_degrees(degrees)[0]
    x, y = f(f(y * m21) + f(x * m11)), f(f(y * m22) + f(x * m12))
    length = efloat_sqrt(f(f(x * x) + f(y * y)))
    if not length:
        return None
    return f(x / length), f(y / length), f(length * 16)


@dataclass(frozen=True)
class TransformedRun:
    """Glyph pixel origins, the 28.4 total advance and aligned origin, and
    the glyphs' 28.4 baseline offsets. ``length`` is the 28.4 total along the
    baseline that explicit advances reach, before it is split across x and y;
    ``starts`` are the 28.4 lengths at which the letters of a run by their own device advances start.
    ``bounds`` is the 28.4 cell, along the glyphs' own baseline and across it, of
    a run placed by its glyphs' centres: left, right, top and bottom."""

    glyphs: tuple
    advance: tuple[int, int]
    origin: tuple[int, int] = (0, 0)
    offsets: tuple = ()
    length: int | None = None
    bounds: tuple[int, int, int, int] | None = None
    starts: tuple[int, ...] = ()


def place_run(
    font: TransformedFont,
    letters,
    origin,
    alignment,
    *,
    advances=(),
    vertical_advances=(),
    baseline=None,
    side=None,
    spaces=None,
    start_rounding=None,
    max_pixels,
):
    """Place glyphs by native general-transform placement; ``origin`` is 28.4.

    ``baseline`` gives the unit baseline vector and the logical-to-28.4 scale
    along it; ``side`` the same across it, for paired (ETO_PDY) advances.
    ``spaces`` are the 28.4 spacing along the baseline after each glyph. In a
    run by the letters' own device advances they hold those too, and
    ``start_rounding`` takes the length at which a letter starts to 28.4.
    """
    spaces = spaces or (0,) * len(letters)
    vertical = alignment.vertical
    origin_x, origin_y = origin
    frame = font.frame()
    if vertical == 0:
        up = frame.ascent_vector
        origin_x, origin_y = origin_x - up[0], origin_y - up[1]
    elif vertical == TA_BOTTOM:
        down = frame.descent_vector
        origin_x, origin_y = origin_x - down[0], origin_y - down[1]
    positions, starts = [(0, 0)], [0]
    length = bounds = None
    if font.advance_matrix is not None or vertical_advances:
        # Paired advances, too, place each glyph by its centre.
        rises = (vertical_advances, side) if vertical_advances else None
        positions, bounds = _escapement_positions(font, letters, advances, baseline, spaces, rises)
    elif advances:
        ux, uy, scale = baseline
        total = 0
        for value, spaced in zip(advances, accumulate(spaces), strict=True):
            total += value
            along = half_away(float32(float32(total) * float32(scale))) + spaced
            x = half_away(float32(ux * float32(along)))
            y = half_away(float32(uy * float32(along)))
            positions.append((x, y))
            starts.append(start_rounding(along) if start_rounding else along)
        length = None if start_rounding else along
    else:
        sx = sy = 0
        base = font.frame().base
        unit = tuple(int(value * (1 << 32)) for value in base)
        for (drawn, index), space in zip(letters, spaces, strict=True):
            dx, dy = drawn.advance(index)
            sx, sy = sx + dx + unit[0] * space, sy + dy + unit[1] * space
            positions.append((sx >> 32, sy >> 32))
    total = positions.pop()
    shift = alignment.back(total)
    glyphs = []
    for (drawn, index), (px, py) in zip(letters, positions, strict=True):
        glyph = drawn.glyph(index, max_pixels)
        x = (origin_x + px - shift[0] + 8) >> 4
        y = (origin_y + py - shift[1] + 8) >> 4
        glyphs.append((x + glyph.bearing[0], y + glyph.bearing[1], glyph))
    start = origin_x - shift[0], origin_y - shift[1]
    return TransformedRun(tuple(glyphs), total, start, tuple(positions), length, bounds, tuple(starts[:-1]))


def _gen_widths(alpha, beta, width, top, bottom, height):
    """A glyph's 28.4 extents back and forward along the escapement from its centre.

    The escapement leaves the centre at ``alpha`` along the baseline and
    ``beta`` along the ascender; it meets an ellipse through the half advance
    and the ink top or bottom widened by a sixteenth of the font's ascent.
    """
    if not width:
        return 0, 0
    if not beta:
        back = int(width / 2)
        return back, width - back
    if top == bottom:
        bottom = int(height / -4)
        top = int(height / 2) + bottom
    low, high = min(bottom, 0), max(top, 0)
    if beta < 0:
        low, high = -high, -low
    margin = int(height / 16)
    high += margin
    high = high or 1
    low -= margin
    low = low or -1
    if not alpha:
        return -low, high
    across = float32(float32(alpha) / float32(float32(width) * float32(0.5)))
    across = float32(across * across)

    def extent(limit):
        ratio = float32(float32(beta) / float32(limit))
        return half_away(float32(1 / efloat_sqrt(float32(float32(ratio * ratio) + across))))

    return extent(low), extent(high)


def _escapement_split(font, ux, uy):
    """How far the escapement's unit vector runs along the glyphs' unit base and side: (alpha, beta).

    GDI takes an escapement opposite the orientation as the base reversed.
    Otherwise it crosses the unit vectors in single precision, each product
    rounded before the difference, and draws nothing where the glyphs' base
    and side are parallel.
    """
    if font.reversed_escapement:
        return -1.0, 0.0
    (bx, by), (sx, sy) = unit_vector(*matrix_column(font, 0))[1], font.frame().side
    f = float32
    cross = f(f(sx * by) - f(bx * sy))
    if not cross:
        raise UnrealizedFont("The glyphs' base and side are parallel")
    return f(f(f(sx * uy) - f(ux * sy)) / cross), f(f(f(ux * by) - f(bx * uy)) / cross)


def _escapement_positions(font, letters, advances, baseline, spaces, rises=None):
    """28.4 glyph origins along an escapement that differs from the glyph orientation, and the cell they fill.

    Each glyph's centre (origin plus half its device advance) lies on the
    escapement at the running sum of extents from ``_gen_widths``, or, with
    explicit advances, at the scaled logical sum plus its back extent.
    Paired advances add ``rises``, the logical vertical ones and the vector
    across the baseline, as the sum before the glyph.

    The cell spans, along the glyphs' own baseline, each one's ink from its
    centre less half its advance, and a quarter pixel more at either end; and
    across it the font's cell about each centre.
    """
    ux, uy, scale = baseline
    frame = font.frame()
    alpha, beta = _escapement_split(font, ux, uy) if font.advance_matrix is not None else (1.0, 0.0)
    positions, carry, logical, spaced, risen, up, lift = [], 0, 0, 0, 0, 0, (0, 0)
    lefts, rights, heights = [], [], []
    for number, (drawn, index) in enumerate(letters):
        width, (dx, dy) = drawn.glyph_advance(index)
        top, bottom = drawn.ink_extent(index)
        back, forward = _gen_widths(alpha, beta, width, top, bottom, frame.ascent)
        if advances:
            centre = carry + back
        else:
            # The running sum is kept in whole logical units.
            centre = half_away(float32(float32(half_away(float32(carry / scale))) * float32(scale))) + back
        positions.append(
            (
                half_away(float32(float32(centre) * ux)) - int(dx / 2) + lift[0],
                half_away(float32(float32(centre) * uy)) - int(dy / 2) + lift[1],
            )
        )
        start = half_away(float32(float32(centre) * alpha)) - int(width / 2)
        left, right = drawn.ink_reach(index)
        lefts.append(start + left - 4)
        rights.append(start + right + 4)
        heights.append(half_away(float32(float32(centre) * beta)) + up)
        if rises is not None:
            steps, (vx, vy, side_scale) = rises
            risen += steps[number]
            up = half_away(float32(float32(risen) * float32(side_scale)))
            lift = tuple(half_away(float32(value * float32(up))) for value in (vx, vy))
        if advances:
            logical, spaced = logical + advances[number], spaced + spaces[number]
            carry = half_away(float32(float32(logical) * float32(scale))) + spaced
        else:
            carry = carry + back + forward + spaces[number]
    if not advances:
        carry = half_away(float32(float32(half_away(float32(carry / scale))) * float32(scale)))
    end = (half_away(float32(carry * ux)), half_away(float32(carry * uy)))
    positions.append((end[0] + lift[0], end[1] + lift[1]))
    if not heights:
        return positions, None
    return positions, (min(lefts), max(rights), max(heights) + frame.ascent, min(heights) - frame.descent)


def run_length(font, letters, spacing):
    """The 28.4 length GetTextExtentPoint takes for a turned or sheared run.

    It is that of the run's whole advance vector, summed without rounding
    each glyph's, so it can exceed the last partial extent. ``spacing`` is
    the 28.4 space after each glyph.
    """
    _, (ux, uy) = unit_vector(*matrix_column(font, 0))
    x = y = Fraction(1, 2)
    for (drawn, index), extra in zip(letters, spacing, strict=True):
        a, _, c, d = drawn._device_matrix()
        units = drawn.design_advances.get(index, 0)
        extra += 16 if drawn.widened and units else 0
        if a or d:
            dx, dy = (Fraction(float32(units * float32(16 * value))) for value in (a, c))
        else:
            # A quarter turn keeps whole pixels.
            dx, dy = (drawn.glyph_advance(index, bold=False)[0] * Fraction(value) for value in (ux, uy))
        x, y = x + dx + extra * Fraction(ux), y + dy + extra * Fraction(uy)
    x, y = (float32(floor(value) * 0.0625) for value in (x, y))
    return half_away(16 * float32(sqrt(float32(float32(x * x) + float32(y * y)))))


def escapement_extents(font, letters, baseline, spacing):
    """Each character's 28.4 reach along an escapement apart from the glyph orientation, and the run's length.

    The length is the glyphs' ink along their own baseline rather than the
    escapement, each glyph's rounded out to whole pixels and widened by a
    quarter of one. An empty glyph's ink is one pixel, as the driver has it.
    """
    ux, uy, _ = baseline
    frame = font.frame()
    alpha, beta = _escapement_split(font, ux, uy)
    reach, extents, starts, ends = 0, [], [], []
    for (drawn, index), extra in zip(letters, spacing, strict=True):
        width, _ = drawn.glyph_advance(index)
        back, forward = _gen_widths(alpha, beta, width, *drawn.ink_extent(index), frame.ascent)
        start = half_away(float32(float32(reach + back) * alpha)) - int(width / 2)
        left, right = drawn.ink_reach(index)
        starts.append(start + left - 4)
        ends.append(start + right + 4)
        reach += back + forward + extra
        extents.append(reach)
    return extents, max(ends) - min(starts)


def _round_product(value, factor) -> int:
    return half_away(float32(float32(value) * factor))


def _reach(font, run, letters, *, explicit, drawn, recorded_scale, spacing):
    """Where along its baseline the cell of a run that keeps to it starts and ends, in 28.4; see ``opaque_area``."""
    frame = font.frame()
    position = left = right = 0
    for own, index in letters:
        slanted = own.slanted_ink(index) if drawn else None
        start, end = slanted or own.ink(index)
        base_length = own.frame().base_length
        if drawn and not slanted and own.bounds is not None and not (own.turned is not None and own.postscript):
            # Ink that the font-wide bitmap leaves out does not widen the cell. PostScript outlines on their side
            # lie across these bounds.
            low, high = (half_away(float32(units * base_length)) for units in own.bounds[::2])
            start, end = max(start, low), min(end, high)
            if start >= end:
                start = end = 0
        left, right = min(left, position + start), max(right, position + end)
        position += half_away(float32(own.design_advances.get(index, 0) * base_length))

    def along(vector):
        x, y = vector
        length = float32(
            sqrt(
                float32(
                    float32(float32(x * 0.0625) * float32(x * 0.0625))
                    + float32(float32(y * 0.0625) * float32(y * 0.0625))
                )
            )
        )
        return half_away(float32(length * 16))

    def ahead(vector):
        """The length from the run's start to a glyph, negative where the glyph lies behind it."""
        return along(vector) if vector[0] * frame.base[0] + vector[1] * frame.base[1] >= 0 else -along(vector)

    # Explicit advances reach a length along the baseline, which GDI keeps.
    length = along(run.advance) if run.length is None else run.length
    if recorded_scale:
        # A recorded run without explicit advances spans its whole logical
        # length: the run's notional width through the matrix's x column,
        # each component rounded to 28.4, measured, and rounded to logical
        # units of ``recorded_scale`` (28.4 per logical unit), plus the
        # run's ``spacing`` and the pixel that simulated bold adds to a letter.
        vector = tuple(
            half_away(
                sum(own.design_advances.get(i, 0) * Fraction(float32(16 * own.matrix[column])) for own, i in letters)
            )
            for column in (0, 2)
        )
        spacing += 16 * sum(own.widened and own.design_advances.get(i, 0) != 0 for own, i in letters)
        logical = half_away(Fraction(along(vector) + spacing) / Fraction(recorded_scale))
        length = half_away(float32(logical * recorded_scale))
    sampled = drawn and bool(run.offsets) and font.turned_samples()
    if drawn and run.offsets:
        offsets, lengths = run.offsets, run.starts
        bx, by = frame.base
        if not by and bx > 0 and font.smoothing != "cleartype":
            # Rightward, glyphs without ClearType lie at whole pixels: their
            # ink ends from there, not from their exact origins.
            ox = run.origin[0]
            offsets, lengths = [((((ox + x + 8) >> 4) - ((ox + 8) >> 4)) * 16, y) for x, y in offsets], ()
        lengths = lengths or [ahead(offset) for offset in offsets]
        if sampled:
            ends = [16 * max(1, own.sampled_end(i)) for own, i in letters]
            starts = [16 * own.sampled_start(i) for own, i in letters]
            left = min(0, *map(add, lengths, starts))
        elif not by and bx < 0 or not bx and font.smoothing != "cleartype":
            # Leftward and along the y axis, the cell covers each glyph's bitmap where it lies.
            reaches = [own.mirrored_reach(i) if bx else own.ink_reach(i) for own, i in letters]
            ends = [end for _, end in reaches]
            starts = [
                -16 if own.blank_begins_before(i) else start
                for (own, i), (start, _) in zip(letters, reaches, strict=True)
            ]
            left = min(0, *map(add, lengths, starts))
        else:
            ends = [max(16, own.drawn_end(i)) for own, i in letters]
            inks = [own.slanted_ink(i) for own, i in letters]
            ends = [end if ink is None else (ink[1] + 15) & ~15 for end, ink in zip(ends, inks, strict=True)]
            # Letters that step back behind the start widen the cell there.
            for (own, index), reach in zip(letters, lengths, strict=True):
                if reach < 0:
                    ink = own.ink(index)[0] if own.smoothing != "cleartype" else 16 * own.sampled_start(index)
                    left = min(left, reach + ink)
        length = max(length, *map(add, lengths, ends))
    if sampled:
        # The cell covers the pixels of the glyphs' ClearType samples, which hold all their ink.
        right = length
    else:
        # A recorded cell also reaches as far past the run's end as the ink does past its advances. The bitmaps of a
        # drawn one hold that ink already.
        left, right = min(left, position) if explicit else 0, length + (0 if drawn else max(0, right - position))
        if explicit and not drawn and run.offsets:
            ends = (
                ahead(offset) + own.advance_length(i) for offset, (own, i) in zip(run.offsets, letters, strict=True)
            )
            right = max(right, *ends)
        if drawn and all(frame.base):
            left &= ~15  # Along neither axis, protruding ink starts at a whole pixel.
    return left, right


def opaque_area(
    font: TransformedFont, run: TransformedRun, letters, *, explicit=False, drawn=False, recorded_scale=None, spacing=0
):
    """The 28.4 corners of the cell parallelogram an opaque run fills.

    Along the baseline the cell spans from the origin (or, with explicit
    advances, the earliest ink) to the run's length plus any ink protruding
    past its advance; across it, the cell ascent and descent. A recorded
    run without explicit advances passes ``recorded_scale``. A ``drawn``
    cell also reaches each glyph's ink end rounded up to a whole pixel, as
    the glyph bitmaps cover, a blank one's too; a metafile's recorded bounds
    do not.
    """
    frame = font.frame()
    if run.bounds is not None:
        left, right, top, bottom = run.bounds
        _, (bx, by) = unit_vector(*matrix_column(font, 0))
    else:
        left, right = _reach(
            font, run, letters, explicit=explicit, drawn=drawn, recorded_scale=recorded_scale, spacing=spacing
        )
        if not drawn:
            right = max(right, 16)  # A recorded box is at least a pixel long.
        top, bottom = frame.ascent, -frame.descent
        bx, by = frame.base
    sx, sy = frame.side
    ox, oy = run.origin
    if not by and not sx or not bx and not sy:
        # An axis-aligned cell is a pixel rectangle, one pixel wider along x.
        cx, cy = (ox + 8) >> 4, (oy + 8) >> 4
        start = left >> 4
        if left < 0 and run.bounds is None and (by or bx < 0):
            # Protruding ink starts at the first pixel centre that it covers.
            start = -((8 - left) >> 4)
        if not by:
            x0, x1 = (cx + start, cx + ((right + 15) >> 4)) if bx >= 0 else (cx - ((right + 15) >> 4), cx - start)
            y0, y1 = (
                (cy + (bottom >> 4), cy + ((top + 15) >> 4))
                if sy >= 0
                else (cy - ((top + 15) >> 4), cy - (bottom >> 4))
            )
            x1 += 1
        else:
            x0, x1 = (
                (cx + (bottom >> 4), cx + ((top + 15) >> 4))
                if sx >= 0
                else (cx - ((top + 15) >> 4), cx - (bottom >> 4))
            )
            y0, y1 = (cy + start, cy + ((right + 15) >> 4)) if by >= 0 else (cy - ((right + 15) >> 4), cy - start)
            y1 += 1
        if drawn and font.smoothing == "cleartype":
            # ClearType cells are a pixel wider on both sides.
            x0, x1 = x0 - 1, x1 + 1
        return ((x0 * 16, y0 * 16), (x1 * 16, y0 * 16), (x1 * 16, y1 * 16), (x0 * 16, y1 * 16))
    ax, ay = _round_product(left, bx), _round_product(left, by)
    cx, cy = _round_product(right, bx), _round_product(right, by)
    ex, ey = _round_product(top, sx), _round_product(top, sy)
    gx, gy = _round_product(bottom, sx), _round_product(bottom, sy)
    return (
        (ox + ex + ax, oy + ey + ay),
        (ox + ex + cx, oy + ey + cy),
        (ox + gx + cx, oy + gy + cy),
        (ox + gx + ax, oy + gy + ay),
    )


def decoration_areas(font: TransformedFont, run: TransformedRun, metrics, *, whole=False, paired=()):
    """28.4 parallelograms for each (position, thickness) decoration, from the pixel origin along the run.

    ``whole`` ends them on whole pixels. The ``paired`` letters, of a run with
    paired advances or of one that they don't turn as far as, each have their
    own, as wide as their ink.
    """
    if paired:
        # Letters that turn otherwise than their run are ruled along their own baseline.
        ux, uy = font.frame().base if run.bounds is None else unit_vector(*matrix_column(font, 0))[1]
        spans = []
        for (drawn, index), (left, top, glyph) in zip(paired, run.glyphs, strict=True):
            ox, oy = (left - glyph.bearing[0]) * 16, (top - glyph.bearing[1]) * 16
            start, end = drawn.ink_reach(index)
            sx, sy = _round_product(start, ux), _round_product(start, uy)
            spans.append((ox + sx, oy + sy, _round_product(end, ux) - sx, _round_product(end, uy) - sy))
    else:
        ax, ay = run.advance
        if whole:
            ax, ay = (ax + 8) & ~15, (ay + 8) & ~15
        spans = [(*((value + 8) & ~15 for value in run.origin), ax, ay)]
    areas = []
    for position, thickness in metrics:
        px, py = font.offset(position)
        tx, ty = (value * 16 for value in font.thickness(thickness))
        for ox, oy, ax, ay in spans:
            x, y = ox + px * 16, oy + py * 16
            areas.append(((x, y), (x + ax, y + ay), (x + ax + tx, y + ay + ty), (x + tx, y + ty)))
    return tuple(areas)


def baseline_vector(matrix, world_baseline):
    """The unit device baseline and the logical-to-28.4 scale along it, in single precision."""
    a, _, c, _ = matrix
    length = float32(sqrt(float32(float32(a) * float32(a)) + float32(float32(c) * float32(c))))
    ux, uy = float32(float32(a) / length), float32(float32(c) / length)
    wx, wy = world_baseline
    scale = float32(float32(sqrt(float32(float32(wx * wx) + float32(wy * wy)))) * 16)
    return ux, uy, scale


def turned_advances(letters, spaces, scale):
    """The logical advances of a rotated or sheared run that is given none.

    The 28.4 device advances and the ``spaces`` after them accumulate, are
    converted to logical units and rounded half up; simulated bold adds a
    pixel to each glyph.
    """
    logical, previous, bold, device = [], 0, 0, 0
    for (font, index), space in zip(letters, spaces, strict=True):
        bold += 1 if font.widened and font.design_advances.get(index, 0) else 0
        device += font.glyph_advance(index, bold=False)[0] + space
        position = half_away(Fraction(device + 16 * bold) / Fraction(scale))
        logical.append(position - previous)
        previous = position
    return tuple(logical)


def mirrored_advances(letters, spaces, unit, whole):
    """The advances of a run that a mirroring scale draws and that is given none, in logical units and in 28.4 pixels.

    They follow GDI's scale-only path: the whole-pixel device advances and
    the ``spaces`` after them accumulate, and each origin rounds to a logical
    unit, ``unit`` pixels long, except in a face with ``whole`` advances
    (``FontFace.whole_advances``).
    """
    device = [
        (round(hypot(*font.advance(index))) >> 32) + space for (font, index), space in zip(letters, spaces, strict=True)
    ]
    if whole:
        return (0,) * len(device), device
    logical = [half_away(unscaled(Fraction(end, 16), unit)) for end in accumulate(device)]
    return tuple(end - start for start, end in pairwise([0, *logical])), None


def logical_extents(letters, spacings, scale, *, em, rotating):
    """The logical length of a run up to the end of each glyph, rounded half up.

    It follows the 28.4 device advances with ``em`` None, and otherwise the
    notional widths at the em, in logical units, that ``em`` gives for a
    glyph's font. ``spacings`` are the 28.4 lengths added after each glyph.
    """
    scale, half = Fraction(scale), Fraction(1, 2)
    extents, pixels, device, spaced, bold = [], 0, 0, 0, Fraction(0)
    for (font, index), spacing in zip(letters, spacings, strict=True):
        width = font.design_advances.get(index, 0)
        # A rotating run adds simulated bold's pixel itself.
        device += font.glyph_advance(index, bold=not rotating)[0]
        spaced += spacing
        if font.widened and width and (rotating or em is not None):
            # Simulated bold widens each glyph by a device pixel, which a whole-pixel advance holds already.
            bold += 16 / scale
        if em is None:
            extent = Fraction(device) / scale
        else:
            each = Fraction(em(font)) * scale / 16 / font.units_per_em
            if not font.postscript:
                # A pixel's 16.16 fraction for each unit of the em, which takes an exact half pixel down or up.
                each = Fraction(half_away(each * 65536), 65536)
            pixels += width * each
            extent = pixels * 16 / scale
        extents.append(floor(extent + Fraction(spaced) / scale + bold + half))
    return extents
