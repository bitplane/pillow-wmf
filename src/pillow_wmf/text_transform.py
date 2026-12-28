"""Text under general GM_ADVANCED transforms: where a run's glyphs, cells and decorations go.

A run's ``font`` is its face's, a ``TransformedFont``, which gives the baseline,
the cell and the decorations. Its ``letters`` are ``(font, glyph index)`` pairs:
another face's font draws a character that the run's own face lacks, and gives
its width and ink. Glyph origins are placed in 28.4 device units as native
general-transform placement does: the running sum of the logical advances is
scaled to 28.4 along the baseline in single precision and rounded, then
multiplied by the unit baseline vector and rounded again, both half away from
zero. A run without explicit advances is given its letters' own.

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
from .glyph import cleartype_end, cleartype_start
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
    ``starts`` are the 28.4 lengths at which its letters start, and at which the last one ends. In a run by their own
    device advances those are sums of whole units, which differ a little from where the letters lie.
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
    lengths=(),
    start_rounding=None,
    measuring=False,
    max_pixels,
):
    """Place glyphs by native general-transform placement; ``origin`` is 28.4.

    ``baseline`` gives the unit baseline vector and the logical-to-28.4 scale
    along it; ``side`` the same across it, for paired (ETO_PDY) advances.
    ``spaces`` are the 28.4 spacing along the baseline after each glyph. In a
    run by the letters' own device advances they hold those too, and
    ``lengths`` are the same in whole 28.4 units, or ``start_rounding``
    takes where each letter starts to such units.
    ``measuring`` places them for a recording's boxes.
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
        positions, bounds = _escapement_positions(font, letters, advances, baseline, spaces, rises, measuring=measuring)
    else:
        ux, uy, scale = baseline
        total = along = 0
        for value, spaced in zip(advances, accumulate(spaces), strict=True):
            total += value
            along = half_away(float32(float32(total) * float32(scale))) + spaced
            x = half_away(float32(ux * float32(along)))
            y = half_away(float32(uy * float32(along)))
            positions.append((x, y))
            starts.append(along)
        length = along
        if lengths:
            length, starts = None, accumulate(lengths, initial=0)

    total = positions.pop()
    if start_rounding:
        length, starts = None, [*map(start_rounding, starts[:-1]), _measured(*total)]
    shift = alignment.back(total)
    glyphs = []
    for (drawn, index), (px, py) in zip(letters, positions, strict=True):
        glyph = drawn.glyph(index, max_pixels)
        x = (origin_x + px - shift[0] + 8) >> 4
        y = (origin_y + py - shift[1] + 8) >> 4
        glyphs.append((x, y, glyph))
    start = origin_x - shift[0], origin_y - shift[1]
    return TransformedRun(tuple(glyphs), total, start, tuple(positions), length, bounds, tuple(starts))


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


def _ink_span(drawn, index, width, centre, alpha, *, sampled=False):
    """Where a letter's ink lies along the glyphs' own baseline: 28.4, and a quarter pixel more at either end.

    Its ``centre``, that of its ``width``, is a length along an escapement
    that runs ``alpha`` along that baseline for each unit. Drawn (``sampled``), ClearType's ink on its side is that of
    its samples; measured, that of the outline.
    """
    start = half_away(float32(float32(centre) * alpha)) - int(width / 2)
    if sampled and drawn.turned_samples():
        left, right = 16 * drawn.sampled_start(index), 16 * max(1, drawn.sampled_end(index))
    else:
        left, right = drawn.ink_reach(index)
    return start + left - 4, start + right + 4


def _escapement_positions(font, letters, advances, baseline, spaces, rises=None, *, measuring=False):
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
    inks, heights = [], []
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
        inks.append(_ink_span(drawn, index, width, centre, alpha, sampled=not measuring))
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
    lefts, rights = zip(*inks, strict=True)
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
        a, _, _, d = drawn._device_matrix()
        units = drawn.design_advances.get(index, 0)
        extra += 16 if drawn.widened and units else 0
        if a or d:
            dx, dy = (Fraction(float32(units * float32(16 * value))) for value in drawn.advance_column())
        else:
            # A quarter turn keeps whole pixels.
            dx, dy = (drawn.glyph_advance(index, bold=False)[0] * Fraction(value) for value in (ux, uy))
        x, y = x + dx + extra * Fraction(ux), y + dy + extra * Fraction(uy)
    return _measured(floor(x), floor(y))


def escapement_extents(font, letters, baseline, spacing):
    """Each character's 28.4 reach along an escapement apart from the glyph orientation, and the run's length.

    The length is the glyphs' ink along their own baseline rather than the
    escapement, each glyph's rounded out to whole pixels and widened by a
    quarter of one. An empty glyph's ink is one pixel, as the driver has it.
    """
    ux, uy, _ = baseline
    frame = font.frame()
    alpha, beta = _escapement_split(font, ux, uy)
    reach, extents, inks = 0, [], []
    for (drawn, index), extra in zip(letters, spacing, strict=True):
        width, _ = drawn.glyph_advance(index)
        back, forward = _gen_widths(alpha, beta, width, *drawn.ink_extent(index), frame.ascent)
        inks.append(_ink_span(drawn, index, width, reach + back, alpha))
        reach += back + forward + extra
        extents.append(reach)
    return extents, max(end for _, end in inks) - min(start for start, _ in inks)


def _round_product(value, factor) -> int:
    return half_away(float32(float32(value) * factor))


def _measured(x, y):
    """The length of a 28.4 vector, which GDI measures in pixels and single precision."""
    x, y = float32(x * 0.0625), float32(y * 0.0625)
    return half_away(16 * float32(sqrt(float32(float32(x * x) + float32(y * y)))))


def _ahead(font, vector):
    """The 28.4 length from a run's start to a glyph, negative where the glyph lies behind it."""
    (x, y), (bx, by) = vector, font.frame().base
    return _measured(x, y) if x * bx + y * by >= 0 else -_measured(x, y)


def _run_reach(run):
    """The 28.4 length of a run. Explicit advances reach one along the baseline, which GDI keeps."""
    return _measured(*run.advance) if run.length is None else run.length


def _earliest_ink(letters, lengths):
    """Where the ink of a run first starts, in 28.4 from its origin; its letters lie at ``lengths``."""
    earliest = 0
    for (own, index), length in zip(letters, lengths, strict=True):
        slanted = own.slanted_ink(index)
        exact = slanted or own.outline_ink(index)
        start, end = exact or own.ink(index)
        base_length = own.frame().base_length
        if not exact and own.bounds is not None and not (own.turned is not None and own.postscript):
            # Ink that the font-wide bitmap leaves out does not widen the cell. PostScript outlines on their side
            # lie across these bounds.
            low, high = (half_away(float32(units * base_length)) for units in own.bounds[::2])
            start = max(start, low) if max(start, low) < min(end, high) else 0
        earliest = min(earliest, length + start)
    return earliest


def _mirrored_reach(font, index):
    """Where a glyph's bitmap starts and ends along a run that goes leftward, in 28.4 but whole pixels.

    ClearType samples the outline as it is drawn: hinting can make it narrower than the letter's design.
    """
    if font.smoothing != "cleartype" or index not in font.ink_spans:
        return font.mirrored_reach(index)
    xs = [Fraction(x, 64) for contour in font._scan_contours(index)[1] for x, *_ in contour] or [0]
    return -16 * cleartype_end(max(xs)), 16 * (font.embolden - cleartype_start(min(xs)))


def _drawn_reach(font, run, letters, explicit):
    """Where the cell of a drawn run that keeps to its baseline starts and ends along it, in 28.4."""
    bx, by = font.frame().base
    offsets, lengths, starts = run.offsets, run.starts[:-1], None
    length = _run_reach(run)
    past = run.starts[-1] if lengths else length
    if not by and bx > 0 and font.smoothing != "cleartype":
        # Rightward, glyphs without ClearType lie at whole pixels: their
        # ink ends from there, not from their exact origins.
        ox = run.origin[0]
        offsets, lengths = [((((ox + x + 8) >> 4) - ((ox + 8) >> 4)) * 16, y) for x, y in offsets], ()
        past = length
    lengths = lengths or [_ahead(font, offset) for offset in offsets]
    sampled = font.turned_samples()
    if sampled:
        # The cell covers the pixels of the glyphs' ClearType samples, which hold all their ink.
        ends = [16 * max(1, own.sampled_end(i)) for own, i in letters]
        starts = [16 * own.sampled_start(i) for own, i in letters]
    elif not by and bx < 0 or not bx and font.smoothing != "cleartype":
        # Leftward and along the y axis, the cell covers each glyph's bitmap where it lies.
        reaches = [_mirrored_reach(own, i) if bx else own.ink_reach(i) for own, i in letters]
        ends = [end for _, end in reaches]
        starts = [
            -16 if own.blank_begins_before(i) else start for (own, i), (start, _) in zip(letters, reaches, strict=True)
        ]
    else:
        # Only a blank glyph's bitmap is a pixel wide; the ink of a mark may end before its origin.
        ends = [
            (exact[1] if exact else (ink[1] + 15) & ~15) if i in own.ink_spans else 16
            for own, i, ink, exact in (
                (own, i, own.slanted_ink(i) or own.ink(i), own.outline_ink(i)) for own, i in letters
            )
        ]
    # The cell reaches as far past the run's end as the last ink does past the letters' advances.
    right = max(0, length, *(length + start + end - past for start, end in zip(lengths, ends, strict=True)))
    if not explicit and not sampled:
        return 0, right
    left = _earliest_ink(letters, lengths) if starts is None else min(0, *map(add, lengths, starts))
    if bx and by and not sampled and not font.postscript:
        # Along neither axis, protruding ink starts at a whole pixel, but PostScript ink at its own place.
        left &= ~15
    return left, right


def _recorded_reach(font, run, letters, explicit, scale, spacing):
    """Where the cell of a recorded run that keeps to its baseline starts and ends along it; see ``recorded_area``."""
    position = left = right = 0
    for own, index in letters:
        start, end = own.ink(index)
        left, right = min(left, position + start), max(right, position + end)
        position += half_away(float32(own.design_advances.get(index, 0) * own.frame().base_length))
    length = _run_reach(run)
    if scale:
        # The run's notional width through the matrix's x column, each
        # component rounded to 28.4, is measured and rounded to logical
        # units, plus the pixel that simulated bold adds to a letter.
        x, y = (
            half_away(
                sum(own.design_advances.get(i, 0) * Fraction(float32(16 * own.matrix[column])) for own, i in letters)
            )
            for column in (0, 2)
        )
        bold = 16 * sum(own.widened and own.design_advances.get(i, 0) != 0 for own, i in letters)
        length = half_away(float32(half_away(Fraction(_measured(x, y) + spacing + bold) / Fraction(scale)) * scale))
    # The cell reaches as far past the run's end as the ink does past its advances, and is at least a pixel long.
    right = max(16, length, length + right - position)
    if not explicit:
        return 0, right
    ends = (_ahead(font, offset) + own.advance_length(i) for offset, (own, i) in zip(run.offsets, letters, strict=True))
    return left, max(right, *ends)


def drawn_area(font: TransformedFont, run: TransformedRun, letters, *, explicit):
    """The 28.4 corners of the cell parallelogram that an opaque run fills as it is drawn.

    Along the baseline the cell spans from the origin or, if ``explicit``,
    the earliest ink, to the run's length or, if further, the end of a
    glyph's bitmap, a blank one's too; across it, the cell ascent and descent.
    """
    reach = _drawn_reach(font, run, letters, explicit) if run.bounds is None else None
    return _area(font, run, reach, widened=font.smoothing == "cleartype")


def recorded_area(font: TransformedFont, run: TransformedRun, letters, *, explicit, scale=None, spacing=0):
    """The corners of a run's cell as a metafile's bounds have it, which knows the glyphs' ink but no bitmaps.

    A run that turns without explicit advances gives ``scale``, the 28.4
    length of a logical unit, and the ``spacing`` in it: its cell spans whole
    logical units.
    """
    reach = _recorded_reach(font, run, letters, explicit, scale, spacing) if run.bounds is None else None
    return _area(font, run, reach)


def _pixel_span(centre, start, end, forward):
    """The pixels between two distances from a centre, along an axis or against it."""
    return (centre + start, centre + end) if forward else (centre - end, centre - start)


def _area(font, run, reach, *, widened=False):
    """The corners of a run's cell that has this ``reach`` along the baseline, or the run's own bounds."""
    frame = font.frame()
    if reach is None:
        left, right, top, bottom = run.bounds
        _, (bx, by) = unit_vector(*matrix_column(font, 0))
    else:
        left, right = reach
        top, bottom = frame.ascent, -frame.descent
        bx, by = frame.base
    sx, sy = frame.side
    ox, oy = run.origin
    if not by and not sx or not bx and not sy:
        # An axis-aligned cell is a pixel rectangle, one pixel wider along x.
        cx, cy = (ox + 8) >> 4, (oy + 8) >> 4
        along, across = (left >> 4, (right + 15) >> 4), (bottom >> 4, (top + 15) >> 4)
        if left < 0 and reach is not None and (by or bx < 0):
            # Protruding ink starts at the first pixel centre that it covers.
            along = -((8 - left) >> 4), along[1]
        if not by:
            (x0, x1), (y0, y1) = _pixel_span(cx, *along, bx >= 0), _pixel_span(cy, *across, sy >= 0)
            x1 += 1
        else:
            (x0, x1), (y0, y1) = _pixel_span(cx, *across, sx >= 0), _pixel_span(cy, *along, by >= 0)
            y1 += 1
        if widened:
            # ClearType cells are a pixel wider on both sides.
            x0, x1 = x0 - 1, x1 + 1
        return ((x0 * 16, y0 * 16), (x1 * 16, y0 * 16), (x1 * 16, y1 * 16), (x0 * 16, y1 * 16))
    return tuple(
        (
            ox + _round_product(across, sx) + _round_product(along, bx),
            oy + _round_product(across, sy) + _round_product(along, by),
        )
        for along, across in ((left, top), (right, top), (right, bottom), (left, bottom))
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
        for (drawn, index), (x, y, _) in zip(paired, run.glyphs, strict=True):
            ox, oy = x * 16, y * 16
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


def logical_unit(column, linear, unit):
    """The device image of a logical unit along a column of a font's matrix, and the unit's inverse length, None if it has none.

    A logical unit there spans 1 / |W^-1 d| device units, for the column's
    ``unit`` vector d and the ``linear`` world-to-device transform W. Where
    the font driver's vector is not quite a unit long, nor is d. A W that
    scales both axes alike needs no vector.
    """
    m11, m12, m21, m22 = map(float, linear)
    determinant = float(linear[0] * linear[3] - linear[1] * linear[2])
    if not any(column) or not determinant:
        return (1.0, 0.0), None
    dx, dy = unit
    if not m12 and not m21 and abs(m11) == abs(m22):
        scale = abs(m11) / hypot(dx, dy)
        return (dx * scale, dy * scale), 1 / abs(m11)
    x, y = (float32(value / determinant) for value in (m22 * dx - m21 * dy, m11 * dy - m12 * dx))
    length = efloat_sqrt(float32(float32(x * x) + float32(y * y)))
    if not length:
        return (1.0, 0.0), None
    return (dx / length, dy / length), length


def logical_scale(unit) -> float:
    """The 28.4 length of a logical unit from its device image (see ``logical_unit``), in single precision."""
    x, y = unit
    return float32(float32(sqrt(float32(float32(x * x) + float32(y * y)))) * 16)


def turned_advances(letters, spaces, logical_length):
    """The logical advances of a rotated or sheared run that is given none.

    The 28.4 device advances and the ``spaces`` after them accumulate, are
    converted to logical units and rounded half up; simulated bold adds a
    pixel to each glyph. A device unit is ``logical_length`` of those long.
    """
    logical, previous, bold, device = [], 0, 0, 0
    scale = float32(float32(logical_length or 0) / 16)
    for (font, index), space in zip(letters, spaces, strict=True):
        bold += 1 if font.widened and font.design_advances.get(index, 0) else 0
        device += font.glyph_advance(index, bold=False)[0] + space
        position = half_away(float32(float32(device + 16 * bold) * scale))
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


def own_advances(font, letters, spaces, baseline, unit, logical_length, *, rotating, extra, whole, indices):
    """What ``place_run`` takes for a run that is given no advances: its letters' own and the ``spaces`` after them.

    ``unit`` is the device image of a logical unit along the baseline, and ``logical_length`` its inverse length.
    Runs of glyph ``indices`` and those with character ``extra`` or ``whole``
    advances go by 28.4 device lengths, others by whole logical units.
    """
    if not rotating:
        advances, lengths = mirrored_advances(letters, spaces, hypot(*unit), whole or indices)
        return {"advances": advances, "spaces": lengths}
    placing = {}
    if extra or whole or indices:
        placing = {"baseline": (*baseline[:2], 1.0)}
    if font.advance_matrix is not None:
        return placing | {"start_rounding": half_away if extra else int} if placing else placing
    if placing:
        exact = [drawn.advance_length(index) + space for (drawn, index), space in zip(letters, spaces, strict=True)]
        placing |= {"advances": (0,) * len(letters), "spaces": exact}
        if indices and not extra:
            # Windows' pictures of glyph indices have the last letter's start cut. Why they differ isn't known.
            return placing | {"start_rounding": int}
        lengths = [drawn.glyph_advance(index)[0] + space for (drawn, index), space in zip(letters, spaces, strict=True)]
        return placing | {"lengths": lengths}
    return {"advances": turned_advances(letters, spaces, logical_length), "spaces": None}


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
