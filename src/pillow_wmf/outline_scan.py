"""The font driver's scan converter: outlines as rows of whole or sampled pixels."""

from bisect import bisect_right
from collections import Counter, defaultdict
from fractions import Fraction
from functools import cache, lru_cache, partial
from itertools import chain, repeat
from math import floor, lcm
from operator import itemgetter

from .budget import charge_painting
from .font_scaler import fix_mul
from .geometry import flatten_cubic
from .numeric import half_away
from .postscript_scan import scan_letters
from .smoothing import CLEARTYPE_SAMPLES, GRAY_SAMPLES, cleartype_levels, gray_levels, smeared_samples


def bold_strength(em) -> int:
    """The whole pixels an em emboldens by vertically; it does by one more horizontally."""
    return (EMBOLDEN_PER_MILLE * em - 10) // 1000


def sign(value) -> int:
    return (value > 0) - (value < 0)


def spread(pixels, direction, distance):
    """Pixels together with their copies up to ``distance`` pixels along a direction."""
    dx, dy = direction
    reached = 0
    while reached < distance:
        step = min(reached + 1, distance - reached)
        pixels = pixels | {(x + step * dx, y + step * dy) for x, y in pixels}
        reached += step
    return pixels


# The horizontal emboldening strength, per mille of the em: a whole pixel
# up to 50 pixels per em.
EMBOLDEN_PER_MILLE = 20
# The most 64ths of a pixel or a sample from one end of an arc to the other, along an axis, that a scan takes at once.
LONG_ARC = 3200


def raw_contours(outline, pieces=8):
    """Contours of notional (point, on-curve) pairs as the font stores them.

    CFF outlines' cubic arcs become ``pieces`` on-curve lines each, so that every
    later stage sees TrueType's quadratic contours. With 0 they stay arcs, for ``bent_lines``.
    """
    points, tags, ends = outline.points, outline.tags, outline.contours
    start = 0
    for end in ends:
        raw = [(points[i], tags[i] & 3) for i in range(start, end + 1)]
        start = end + 1
        if pieces and any(tag == 2 for _, tag in raw):
            raw = cubic_lines(raw, partial(_even_steps, pieces))
        if raw:
            yield [(point, tag & 1) for point, tag in raw]


def _even_steps(pieces, p0, p1, p2, p3):
    """The ends of that many lines, as far apart on the arc's parameter."""
    for step in range(1, pieces + 1):
        t = Fraction(step, pieces)
        s = 1 - t
        yield tuple(s**3 * p0[k] + 3 * s * s * t * p1[k] + 3 * s * t * t * p2[k] + t**3 * p3[k] for k in (0, 1))


def cubic_lines(raw, divided):
    """A contour of (point, tag) with each cubic arc (tag 2 controls) replaced by lines, to the points that
    ``divided`` gives for its four."""
    first = next((i for i, (_, tag) in enumerate(raw) if tag == 1), None)
    if first is None:
        return []
    raw = raw[first:] + raw[:first]
    contour = [raw[0]]
    i = 1
    while i <= len(raw):
        point, tag = raw[i % len(raw)]
        if tag == 2:
            arc = contour[-1][0], point, raw[(i + 1) % len(raw)][0], raw[(i + 2) % len(raw)][0]
            contour += ((end, 1) for end in divided(*arc))
            i += 3
        else:
            contour.append((point, tag))
            i += 1
    contour.pop()  # the closing copy of the start point
    return contour


def from_on_curve(raw, half, half_down=None):
    """A contour of (point, on-curve) pairs from an on-curve point, with the midpoints implied between offs.

    ``half`` halves the sum of two coordinates, and ``half_down``, if given, that of two coordinates down.
    """
    half_down = half_down or half
    expanded = []
    for i, (point, on) in enumerate(raw):
        previous, previous_on = raw[i - 1]
        if not on and not previous_on:
            expanded.append(((half(point[0] + previous[0]), half_down(point[1] + previous[1])), 1))
        expanded.append((point, on))
    first = next((i for i, (_, on) in enumerate(expanded) if on), None)
    return None if first is None else expanded[first:] + expanded[:first]


class Contours(list):
    """Contours for ``scan_outline``, with all ``points`` of the glyph, for which its bitmap has room."""

    __slots__ = ("points",)

    def __init__(self, contours, points):
        super().__init__(contours)
        self.points = points

    def moved(self, across):
        """These contours ``across`` further to the right."""
        return Contours(
            ([(x + across, *rest) for x, *rest in contour] for contour in self),
            [(x + across, y) for x, y in self.points],
        )


def scan_contours(raw, rows=None, *, gray=False):
    """The ``Contours`` of 26.6 (point, on-curve) pairs, without those that are all in one place.

    ``gray`` smoothing, and ClearType of ``rows`` of samples a pixel, have them as ``sampled_arcs`` gives them; without
    either they are as ``turning_arcs`` does.
    """
    # A point that accents are attached by is a contour of its own. The bitmap needs no room for it.
    raw = [contour for contour in map(list, raw) if len({point for point, _ in contour}) > 1]
    if gray:
        contours = (sampled_arcs(contour, GRAY_SAMPLES, GRAY_SAMPLES) for contour in raw)
    elif rows is None:
        contours = map(turning_arcs, raw)
    else:
        contours = (sampled_arcs(contour, CLEARTYPE_SAMPLES, rows) for contour in raw)
    points = [point for contour in raw for point, _ in contour]
    return Contours((contour for contour in contours if contour is not None), points)


def flatten(raw):
    """A contour of 26.6 (point, on-curve) pairs with lines for its quadratic arcs: at least eight each, and as many as
    keep within a unit of the arc, as the samples of a large smoothed glyph would show the difference."""
    expanded = from_on_curve(raw, lambda value: Fraction(value, 2))
    if expanded is None:
        return None
    coordinates = [value for point, _ in expanded for value in point]
    # Whole numbers over one denominator, so that each point on an arc is one fraction of their sum.
    common = lcm(*(value.denominator for value in coordinates if type(value) is Fraction))
    whole = [(_times(x, common, common), _times(y, common, common)) for (x, y), _ in expanded]
    contour = []
    for i, (point, on) in enumerate(expanded):
        if on:
            contour.append(point)
            continue
        after = (i + 1) % len(expanded)
        (x0, y0), (x1, y1), (x2, y2) = whole[i - 1], whole[i], whole[after]
        # Lines stray from the arc by a quarter of this over their number squared.
        bend, count = max(abs(x0 - 2 * x1 + x2), abs(y0 - 2 * y1 + y2)), 8
        while bend > 4 * count * count * common and count < 256:
            count *= 2
        whole_arc = count * count * common
        for first, middle, last in _arc_weights(count):
            contour.append(
                (
                    Fraction(first * x0 + middle * x1 + last * x2, whole_arc),
                    Fraction(first * y0 + middle * y1 + last * y2, whole_arc),
                )
            )
    return contour


@lru_cache(maxsize=8)
def _arc_weights(count):
    """(1 - t)², 2 (1 - t) t and t², times ``count`` squared, where each of ``count`` lines but the first starts."""
    return tuple(((count - step) ** 2, 2 * (count - step) * step, step * step) for step in range(1, count))


def _half_right(value):
    """Half of a whole coordinate, rounded to the right."""
    return (value + 1) // 2


def _apart(raw):
    """A contour's (point, on-curve) pairs with one for points that follow each other in one place, on the curve."""
    kept = []
    for point, on in raw:
        if kept and kept[-1][0] == point:
            kept[-1] = point, 1
        else:
            kept.append((point, on))
    if len(kept) > 1 and kept[0][0] == kept[-1][0]:
        kept = [*kept[1:-1], (kept[-1][0], 1)]
    return kept


def turning_arcs(raw):
    """A contour of 64ths of a pixel or of a sample, as (point, on-curve) pairs, y down, for ``scan_outline``: its
    corners as (x, y), and between two of them the control point (x, y, 0) of an arc. Arcs are cut where they turn along
    an axis, and halved if they are longer than ``LONG_ARC``.

    The points it adds are whole 64ths too: the midpoints between two points off the curve, a half to the right and up,
    and the points where it cuts an arc, to the nearest: a half away from the point that it steps from.
    The contour starts where Windows starts to scan it, with the line or arc that ends at or after its first point.
    """
    raw = _apart(raw)
    first = -2 if len(raw) > 1 and raw[-2][1] and not raw[-1][1] else -1
    expanded = from_on_curve(raw[first:] + raw[:first], _half_right, _half_up)
    if expanded is None:
        return None
    contour = []
    for i, (point, on) in enumerate(expanded):
        if on:
            contour.append(point)
            continue
        arc = expanded[i - 1][0], point, expanded[(i + 1) % len(expanded)][0]
        for j, piece in enumerate(_pieces(arc)):
            start, control, _ = piece
            if j:
                contour.append(start)
            if _bulge(piece):
                contour.append((*control, 0))
    return contour


def _pieces(arc):
    """An arc of whole points, y down, as those that Windows scans for it: none turns along an axis or is longer than
    ``LONG_ARC``."""
    parts = _cut_at_turn(arc, 1) or _cut_at_turn(arc, 0) or _halved(arc)
    return [piece for part in parts for piece in _pieces(part)] if parts else [arc]


def sampled_arcs(raw, columns, rows):
    """``turning_arcs`` in 64ths of a sample, of which a pixel has ``columns`` by ``rows``, from and to 64ths of a pixel."""
    contour = turning_arcs([((x * columns, y * rows), on) for (x, y), on in raw])
    return contour and [(Fraction(x, columns), Fraction(y, rows), *arc) for x, y, *arc in contour]


def _bulge(arc):
    """Twice the area of the triangle of an arc's points: 0 if they are on a line."""
    start, control, end = arc
    return abs((control[0] - start[0]) * (end[1] - start[1]) - (end[0] - start[0]) * (control[1] - start[1]))


def _halved(arc):
    """The halves of an arc that is longer than ``LONG_ARC``."""
    start, control, end = arc
    if max(abs(end[0] - start[0]), abs(end[1] - start[1])) <= LONG_ARC:
        return None
    before, after = _halfway(start, control), _halfway(control, end)
    middle = _halfway(before, after)
    return (start, before, middle), (middle, after, end)


def _halfway(first, last):
    # Windows, whose y is up, rounds both down.
    return (first[0] + last[0]) // 2, (first[1] + last[1] + 1) // 2


def _cut_at_turn(arc, axis):
    """The two parts of a quadratic arc that turns along an axis."""
    start, control, end = arc
    first, last = control[axis] - start[axis], end[axis] - control[axis]
    if first * last >= 0:
        return None
    other = 1 - axis
    t = Fraction(first, first - last)
    turn = start[axis] + _nearest(first * t)
    before = start[other] + _nearest((control[other] - start[other]) * t)
    after = control[other] + _nearest((end[other] - control[other]) * t)
    points = (
        (turn, value) if axis == 0 else (value, turn)
        for value in (before, before + _nearest((after - before) * t), after)
    )
    before, corner, after = points
    return (start, before, corner), (corner, after, end)


def _half_up(value):
    """Half of a whole coordinate, y down, rounded up."""
    return value // 2


def _nearest(distance):
    """A distance rounded to the nearest unit, a half away from 0."""
    return sign(distance) * floor(abs(distance) + Fraction(1, 2))


def arc_commands(raw):
    """A 26.6 contour of (point, on-curve) pairs as a 28.4 path figure: its start, then lines and cubic curves.

    The driver drops the two lowest bits of each coordinate, y pointing up,
    and turns arcs into cubic curves in integers that truncate toward zero.
    A contour of off-curve points only starts halfway between its last and
    first points, taken before the bits are dropped. None for no points.
    """
    if raw and not any(on for _, on in raw):
        (ax, ay), (bx, by) = raw[-1][0], raw[0][0]
        raw = [((int((ax + bx) / 2), int((ay + by) / 2)), 1), *raw]
    points = [((x >> 2, -(-y >> 2)), on) for (x, y), on in raw]
    expanded = from_on_curve(points, lambda value: int((value + 1) / 2))
    if not expanded:
        return None
    commands = []
    for i, (point, on) in enumerate(expanded):
        start, after_line = expanded[i - 1]
        if on:
            if i and after_line:
                commands.append((start, point))  # Otherwise the curve before ends here.
            continue
        end = expanded[(i + 1) % len(expanded)][0]
        controls = (tuple(int((2 * point[k] + side[k] + 2) / 3) for k in (0, 1)) for side in (start, end))
        commands.append((start, *controls, end))
    return expanded[0][0], tuple(commands)


def command_polygon(start, commands):
    """The start and commands of a 28.4 path figure as a polygon, its arcs flattened as a path's curves are."""
    polygon = [start]
    for command in commands:
        polygon += flatten_cubic(command) if len(command) == 4 else [command[1]]
    if len(polygon) > 1 and polygon[-1] == start:
        polygon.pop()
    return polygon


def _integral(contours, scale=(1, 1)):
    """Contours of whole and fractional points, multiplied by ``scale`` across and down, as whole numbers, and how
    many of their units make one of the originals."""
    common = 1
    for contour in contours:
        for point in contour:
            for value in point[:2]:
                if type(value) is not int:
                    common = lcm(common, value.denominator)
    across, down = scale[0] * common, scale[1] * common
    return [
        [(_times(x, across, common), _times(y, down, common), *arc) for x, y, *arc in contour] for contour in contours
    ], common


def _times(value, factor, common):
    """``value`` times ``factor``, a multiple of ``common``, which ``value``'s denominator divides."""
    return value * factor if type(value) is int else value.numerator * (factor // value.denominator)


def _segments(contours):
    """The lines (start, end) and arcs (start, control, end) between the corners of contours; see ``turning_arcs``."""
    segments = []
    for contour in contours:
        for i, (point, following) in enumerate(zip(contour, contour[1:] + contour[:1], strict=True)):
            if len(point) == 3:
                segments.append((contour[i - 1], point, following))
            elif len(following) == 2:
                segments.append((point, following))
    return segments


def _passed(arc, axis, unit):
    """The centre lines of ``axis`` that an arc of ``_integral`` points crosses between its ends, each with the first
    pixel along it whose centre is past the arc."""
    start, _, end = arc
    signs = [1 if end[k] > start[k] else -1 for k in (0, 1)]
    points = (tuple(sign * point[k] // unit for k, sign in enumerate(signs)) for point in arc)
    for line, pixel in _walk(*points, signs[0] == signs[1])[axis].items():
        yield line if signs[axis] > 0 else -line - 1, pixel * signs[1 - axis]


@lru_cache(maxsize=1024)
def _walk(start, control, end, slack):
    """Beside which pixels an arc of whole points passes the pixel centres, mirrored to run right and down: for the
    columns' centres by column the first row below the arc, and for the rows' by row the first column past it.

    Windows goes from centre to centre along the arc, and takes its next step by the side of the arc that a centre is
    on. It has 32 bits for that, so it rounds the points of a large arc, and drops the last bits of what it starts with.
    ``slack`` is one such bit that it adds.
    """
    (column, row), (last_column, last_row) = (
        [(value + add) // 64 for value in p] for p, add in ((start, 32), (end, 31))
    )
    # The distances from the start: of the first centre, of the control point and of the end.
    x, y = 64 * column + 32 - start[0], 64 * row + 32 - start[1]
    across, down = control[0] - start[0], control[1] - start[1]
    width, height = end[0] - start[0], end[1] - start[1]
    bulge = 2 * (height * across - width * down)
    size = max(width, height).bit_length()
    grain = max(0, -((29 - size - bulge.bit_length()) // 3))
    if grain:
        half = 1 << grain - 1
        x, y, across, down, width, height = (value + half >> grain for value in (x, y, across, down, width, height))
        bulge = 2 * (height * across - width * down)
    # The side is the sign of (tall x - wide y)**2 + 2 bulge (down x - across y), here over two pixels.
    wide, tall = width - 2 * across, height - 2 * down
    shift = 6 - grain
    half = 1 << shift - 1
    right = (x + half) * tall * tall - wide * tall * y + bulge * down
    below = (y + half) * wide * wide - wide * tall * x - bulge * across
    if size < 8:
        side = (tall * x - wide * y) ** 2 + 2 * bulge * (down * x - across * y)
        right, below = right << shift + 1, below << shift + 1
        shift *= 2
    else:
        side = (tall * tall // 2 * x - wide * tall * y + bulge * down >> shift) * x
        side += (wide * wide // 2 * y - bulge * across >> shift) * y
        shift -= 1
    bend, both, sag = tall * tall << shift, -2 * wide * tall << shift, wide * wide << shift
    side += slack
    by_column, by_row = {}, {}
    while column < last_column or row < last_row:
        if column == last_column or row == last_row:
            goes_down = row < last_row
        elif bulge > 0:
            goes_down = side >= 0 and below <= sag
        else:
            goes_down = side < 0 or right > bend
        if goes_down:
            by_row[row] = column
            row += 1
            side, right, below = side + below, right + both, below + 2 * sag
        else:
            by_column[column] = row
            column += 1
            side, right, below = side + right, right + 2 * bend, below + both
    return by_column, by_row


def _halved_crossing(arc, axis, unit, line):
    """Where an arc of ``_integral`` points crosses the centre ``line`` of ``axis``, in whole 64ths.

    Windows halves the arc, y up, down to a point on the line, or to one that no half gets closer. It rounds the
    halves' control points down, and the point between them to the nearest, a half down.
    """
    other = 1 - axis
    # Points are along the axis and across it.
    along, across = (-1, 1) if axis else (1, -1)
    start, control, end = (
        (along * ((2 * point[axis] + unit) // (2 * unit)), across * ((2 * point[other] + unit) // (2 * unit)))
        for point in arc
    )
    centre = along * (64 * line + 32)
    while centre not in (start[0], end[0]):
        middle = tuple((a + 2 * b + c + 1) >> 2 for a, b, c in zip(start, control, end, strict=True))
        if middle in (start, end):
            break
        if min(start[0], middle[0]) <= centre <= max(start[0], middle[0]):
            control, end = tuple((a + b) >> 1 for a, b in zip(start, control, strict=True)), middle
        else:
            start, control = middle, tuple((b + c) >> 1 for b, c in zip(control, end, strict=True))
    return across * (end if centre == end[0] else start)[1]


def _stepped_crossing(line, axis, unit, centre):
    """Where a straight ``line`` of ``_integral`` points crosses the ``centre`` line of ``axis``, in whole 64ths.

    Windows steps from the line's start: a half goes away from it.
    """
    start, end = ([(2 * value + unit) // (2 * unit) for value in point] for point in line)
    rise, run = end[axis] - start[axis], end[1 - axis] - start[1 - axis]
    if not rise:
        return start[1 - axis]
    steps = 2 * abs(run * (64 * centre + 32 - start[axis])) + abs(rise)
    return start[1 - axis] + sign(run) * (steps // (2 * abs(rise)))


def _ways(contours, axis, unit):
    """Where contours of ``_integral`` points go in and out along the centre lines of ``axis``: by the line's pixel
    index the ways in and the ways out, in the order of the outline. Each has the first pixel whose centre is past it,
    and the line, arc or point that goes there.

    TrueType's outlines have their ink to the right, and that side alone tells in from out. A way in on a centre is
    before it, and a way out after it. What runs along a centre line counts as just beside it: beyond it if it goes
    forward, before it if it goes back. A corner that only touches the line is a way in and a way out.
    """
    other, half, whole = 1 - axis, 32 * unit, 64 * unit
    # Which way along ``axis`` goes in.
    inward = -1 if axis else 1
    found = defaultdict(lambda: ([], []))

    def pixel(position, out):
        """The first pixel whose centre is past ``position``, or for a way in on it."""
        return (position - half) // whole + 1 if out else -((half - position) // whole)

    def meet(before, corner, after):
        line, remainder = divmod(corner[axis] - half, whole)
        if remainder:
            return
        beyond = []
        for start, end, side in ((before, corner, -1), (corner, after, 1)):
            step = (end[axis] - start[axis]) * inward * side
            beyond.append((step or end[other] - start[other]) > 0)
        touches = beyond[0] == beyond[1] and before[axis] != corner[axis] != after[axis]
        for out in (0, 1):
            if touches or beyond[0] != beyond[1] and beyond[0] == out:
                found[line][out].append((pixel(corner[other], out), (corner,)))

    for contour in contours:
        segments = [segment for segment in _segments([contour]) if segment[0] != segment[-1]]
        for i, segment in enumerate(segments):
            start, end = segment[0], segment[-1]
            if i:
                meet(segments[i - 1][0], start, end)
            rise, run = end[axis] - start[axis], end[other] - start[other]
            if not rise:
                continue
            out = (rise > 0) != (inward > 0)
            if len(segment) == 3:
                for line, past in _passed(segment, axis, unit):
                    found[line][out].append((past, segment))
                continue
            low, high = sorted((start[axis], end[axis]))
            # Along the line, a step to the next centre line moves the crossing by whole * run / rise.
            size = abs(rise)
            run = run if rise > 0 else -run
            first = (low - half) // whole + 1
            position = start[other] * size + (whole * first + half - start[axis]) * run
            for line in range(first, -((half - high) // whole)):
                past = (
                    (position - half * size) // (whole * size) + 1
                    if out
                    else -((half * size - position) // (whole * size))
                )
                found[line][out].append((past, segment))
                position += whole * run
        if segments:
            meet(segments[-1][0], segments[0][0], segments[0][-1])
    return found


def _strokes(ways, *, last_first=False):
    """The way in and the way out of each stretch of ink along a line of ``_ways``, from the first: Windows pairs them
    by their number, whatever the outline does in between. Of those before one pixel the outline's first comes first, or
    with ``last_first`` its last."""
    return zip(*(sorted(way[:: -1 if last_first else 1], key=itemgetter(0)) for way in ways), strict=True)


def scan_outline(contours, **control):
    """The pixels of ``scan_rows``, as pairs of a column and a row."""
    return {(column, row) for row, columns in scan_rows(contours, **control).items() for column in columns}


def scan_rows(
    contours,
    *,
    dropout=True,
    stubs=True,
    smart=False,
    postscript=None,
    touched=False,
    scale=(1, 1),
    points=(),
    room=(0, 0),
    step=1,
):
    """The columns of the pixels in each row that a TrueType outline of 26.6 device points covers, y down.

    Its contours are as in ``turning_arcs``.

    Along every row of pixel centres, the ink goes from a way in to the way out of the same number (see ``_ways``) and
    covers the pixels whose centres are between them. Dropout control then fills, along every row and column of
    centres, each stretch of ink that holds no centre: the pixel to the left or below, or the other neighbour when that
    one lies outside the glyph bitmap. A stretch beside a pixel already covered is left alone; rows go first, then each
    column from the top. ``dropout`` false skips that step, and ``stubs`` false leaves out the stretches at a tip of the
    glyph (see ``dropout_control``). With ``smart`` the pixel is the one whose centre is nearer to the middle of the
    stretch.

    PostScript outlines have none of this: with the rules in ``postscript`` they are scanned by ``scan_letters``.
    ``scale`` multiplies the points across and down first. ``touched`` is for ``touched_runs`` instead.
    ``points`` are more that the glyph bitmap has room for: those off the outline's curves, which ``Contours`` bring.
    A glyph whose bitmap would have no column or no row keeps the stretches at its tips whatever ``stubs`` says.
    ``room`` is which way along each axis simulated bold widens the finished glyph, as signs: its bitmap has room there,
    but a pixel that dropout control puts in it is lost. The bitmap starts at a multiple of ``step`` columns.
    """
    points = points or getattr(contours, "points", ())
    covered = defaultdict(set)
    if touched or not dropout and not postscript:
        for row, start, stop in touched_runs(contours, scale) if touched else _inked_runs(contours, scale):
            covered[row].update(range(start, stop))
        return covered
    if postscript:
        return scan_letters(contours, scale, postscript)
    contours, unit = _integral(contours, scale)
    half, whole = 32 * unit, 64 * unit
    corners = [point for contour in contours for point in contour if len(point) == 2]
    if not corners:
        return {}
    xs, ys = ([point[axis] for point in corners] for axis in (0, 1))
    charge_painting(((max(ys) - min(ys)) // whole + 3) * len(corners) // 4)
    ways = [_ways(contours, axis, unit) for axis in (0, 1)]
    for row, line in ways[1].items():
        for (first, _), (stop, _) in _strokes(line):
            covered[row].update(range(min(first, stop), max(first, stop)))
    # Dropout pixels stay inside the glyph bitmap, whose pixels have centres
    # within the outline's extent (rounded half up in the rasterizer's y-up
    # frame): a choice outside it takes the other neighbour instead.
    xs += (x * scale[0] * unit for x, _ in points)
    ys += (y * scale[1] * unit for _, y in points)
    left, bottom = (min(xs) + 31 * unit) // whole, (max(ys) + half) // whole - 1
    right, top = (max(xs) + half) // whole - 1, (min(ys) + 31 * unit) // whole
    stubs = stubs or right < left or bottom < top
    right, top = max(left, right), min(bottom, top)
    left -= left % step

    @cache
    def crossed(axis, line):
        """How often the outline goes in or out before each pixel along the centre ``line`` of ``axis``."""
        return Counter(pixel for way in ways[axis].get(line, ()) for pixel, _ in way)

    def stub(axis, line, pixel):
        """Whether the glyph ends beside a stretch on ``line``: of the square between its two pixel centres and those
        of the next line either way, the outline crosses the other three sides less than twice."""
        return any(
            crossed(axis, beside)[pixel]
            + sum(crossed(1 - axis, side)[max(line, beside)] for side in (pixel - 1, pixel))
            < 2
            for beside in (line - 1, line + 1)
        )

    def middle(axis, line, stroke):
        """Twice the middle of a stretch, in the whole 64ths that smart dropout control has for it."""
        return sum(_place(way, axis, unit, line) for _, way in stroke)

    def gaps(axis, line):
        """The stretches along a line that hold no pixel centre, each with the pixel after it."""
        for stroke in _strokes(ways[axis][line], last_first=axis == 0):
            (first, _), (stop, _) = stroke
            if first == stop and (stubs or not stub(axis, line, first)):
                yield first, stroke

    for row in ways[1]:
        for first, stroke in gaps(1, row):
            if covered[row].isdisjoint((first - 1, first)):
                chosen = middle(1, row, stroke) - 1 >> 7 if smart else first - 1
                if chosen < left:
                    chosen = left if room[0] >= 0 else None
                elif chosen > right:
                    chosen = right if room[0] <= 0 else None
                if chosen is not None:
                    covered[row].add(chosen)
    for column in ways[0]:
        for first, stroke in gaps(0, column):
            if column not in covered[first - 1] and column not in covered[first]:
                chosen = middle(0, column, stroke) >> 7 if smart else first
                if chosen < top:
                    chosen = top if room[1] >= 0 else None
                elif chosen > bottom:
                    chosen = bottom if room[1] <= 0 else None
                if chosen is not None:
                    covered[chosen].add(column)
    return covered


def _place(way, axis, unit, line):
    """Where a line, arc or point of ``_ways`` meets the centre ``line`` of ``axis``, in whole 64ths."""
    if len(way) == 1:
        return (2 * way[0][1 - axis] + unit) // (2 * unit)
    return (_halved_crossing if len(way) == 3 else _stepped_crossing)(way, axis, unit, line)


def smoothed_mask(
    contours,
    smoothing,
    *,
    rows=1,
    bold=(0, 0),
    window=None,
    covering=None,
    repeats=0,
    **control,
):
    """An upright glyph's mask in "cleartype" or "gray" ``smoothing``, from its contours of 26.6 device points, y down:
    its size, the offset of its first pixel and its levels. GDI scans the outline more finely than the pixels (see
    ``smoothing``), by the rules of ``scan_outline``; ClearType ``rows`` times a pixel down. Simulated bold smears it by
    ``bold`` (see ``sampled_bold``), that of PostScript outlines by ``repeats`` pixels to the right, and it is cut to
    a ``window`` of columns (see ``cleartype_levels``). ``covering`` is for ``gray_levels``."""
    across, down = (GRAY_SAMPLES, GRAY_SAMPLES) if smoothing == "gray" else (CLEARTYPE_SAMPLES, rows)
    # A gray glyph's bitmap starts with a whole pixel.
    runs = covered_runs(contours, scale=(across, down), step=GRAY_SAMPLES if smoothing == "gray" else 1, **control)
    if repeats:
        runs = smeared_samples(runs, repeats)
    if smoothing == "gray":
        return gray_levels(runs, bold, window, covering)
    return cleartype_levels(runs, rows, bold, window)


def rounded_over(extent, samples, moved=0):
    """The pixel that a turned glyph's ClearType bitmap is placed at: the extent in finer samples over ``samples`` in
    16.16 (half added, truncated), with what the glyph is ``moved`` by, in pixels, rounded half up.

    The bitmap itself starts at the pixel holding the corner of the extent, which can be another one."""
    quotient = extent * 65536 + samples // 2
    quotient = quotient // samples if quotient >= 0 else -(-quotient // samples)
    return floor((quotient + round(65536 * moved) + 32768) / 65536)


def _touched_columns(x, y, next_x, next_y):
    """The first and last pixel that a line from its lower end on touches in each row above, in 65536ths, y up.

    The line is followed from row to row in whole numbers that start from two rounded products, so it can be a pixel
    off where it leaves a row by the side of a pixel.
    """
    column, end = x >> 16, next_x >> 16
    first, last = y >> 16, next_y >> 16
    if first == last or column == end:
        return [(min(column, end), max(column, end))] * (last - first + 1)
    across, up = next_x - x, next_y - y
    if (abs(across) | up) & 0x60000000:
        across, up = across >> 2, up >> 2
    below = fix_mul((y & 0xFFFF) - 0x10000, across)
    if across < 0:
        beyond = fix_mul(-(x & 0xFFFF), up) + below
        ends = [column - max(0, -(-(beyond - across * i) // up)) for i in range(last - first)]
        # Only the first of them can be beyond the end.
        ends[1:] = [max(end, reached) for reached in ends[1:]]
        return list(zip([*ends, end], [column, *ends], strict=True))
    beyond = fix_mul((x & 0xFFFF) - 0x10000, up) - below
    ends = [column + max(0, (beyond + across * i) // up + 1) for i in range(last - first)]
    ends[1:] = [min(end, reached) for reached in ends[1:]]
    return list(zip([column, *ends], [*ends, end], strict=True))


def touched_runs(contours, scale=(1, 1)):
    """The pixels that any of an outline of lines lies in, as the runs of ``covered_runs``."""
    lines = []
    for contour in contours:
        points = [(half_away(1024 * scale[0] * x), half_away(-1024 * scale[1] * y)) for x, y, *_ in contour]
        lines += zip(points, points[1:] + points[:1], strict=True)
    if not lines:
        return []
    heights = [y for (_, y), _ in lines]
    charge_painting((max(heights) - min(heights) >> 16) * len(lines) // 4)
    rows = defaultdict(list)
    for start, end in lines:
        direction = 1 if start[1] < end[1] else -1
        (x, y), (next_x, next_y) = (start, end) if direction > 0 else (end, start)
        # What ends at the side of a pixel does not touch the next one.
        whole, next_whole = not y & 0xFFFF, not next_y & 0xFFFF
        if y == next_y and whole:
            continue
        next_y -= next_whole
        beside = x == next_x and not x & 0xFFFF
        x, next_x = x - (x >= next_x and not x & 0xFFFF), next_x - (next_x >= x and not next_x & 0xFFFF)
        first, last = y >> 16, next_y >> 16
        for row, (left, right) in enumerate(_touched_columns(x, y, next_x, next_y), first):
            # Each of the row's two sides that the line meets counts.
            sides = (row > first or whole) + (row < last or next_whole)
            rows[row].append((left, right, left + beside, direction * sides))
    pieces = {}
    for row, edges in rows.items():
        pieces[-row - 1] = runs = []
        winding, start, stop = 0, None, None
        for left, right, inner, sides in sorted(edges):
            if start is not None and left >= stop and not winding and len(edges) > 2:
                runs.append((start, stop))
                start = None
            start, stop = (inner, right + 1) if start is None else (min(start, inner), max(stop, right + 1))
            winding += sides
        runs.append((start, stop))
    return _merged(pieces)


def covered_runs(contours, *, dropout=True, touched=False, scale=(1, 1), **control):
    """``scan_outline``'s pixels as runs along each row: (row, first column, column after the last).

    Without dropout control they come straight from the outline, so that a large glyph costs its rows and not its pixels.
    """
    if touched:
        return touched_runs(contours, scale)
    if not dropout and not control.get("postscript"):
        return _inked_runs(contours, scale)
    rows = scan_rows(contours, dropout=dropout, scale=scale, **control)
    runs = []
    for row in sorted(rows):
        found, at = sorted(rows[row]), 0
        while at < len(found):
            # Along a run a column is as far ahead of its place in the row.
            start = found[at]
            at = bisect_right(range(len(found)), start - at, at, key=lambda place: found[place] - place)  # noqa: B023
            runs.append((row, start, found[at - 1] + 1))
    return runs


def _inked_runs(contours, scale):
    """The runs of ``covered_runs`` of a TrueType outline without dropout control."""
    contours, unit = _integral(contours, scale)
    ys = [point[1] for contour in contours for point in contour]
    if not ys:
        return []
    charge_painting((max(ys) - min(ys)) // (64 * unit) * len(ys) // 4)
    pieces = defaultdict(list)
    for row, line in _ways(contours, 1, unit).items():
        for (first, _), (stop, _) in _strokes(line):
            if first != stop:
                pieces[row].append((min(first, stop), max(first, stop)))
    return _merged(pieces)


def _merged(pieces):
    """The runs of ``covered_runs`` from the pieces of them in each row, which can overlap or be empty."""
    runs = []
    for row in sorted(pieces):
        merged = []
        for start, stop in sorted(pieces[row]):
            if stop <= start:
                continue
            if merged and start <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], stop)
            else:
                merged.append([start, stop])
        runs += [(row, start, stop) for start, stop in merged]
    return runs


def sampled_bold(strength, matrix=(1, 0, 0, -1)):
    """How far simulated bold smears a smoothed glyph through a ``matrix`` (as ``TransformedFont`` has it) along the
    device axes, as (pixels right, rows of samples down) for ``smoothed_mask``. ``strength`` is the bold's whole
    pixels, from the em. See ``smoothing``.

    The samples are smeared a pixel more than the strength along the glyph's x axis and the strength along its y
    axis, whichever ways they lie on the device: the driver takes those of the nearest quarter turn, so a slant
    such as a simulated italic's smears as upright. Rows of samples, not of pixels, count the reach down.
    """
    a, b, c, d = (0 if not value else 1 if value > 0 else -1 for value in matrix)
    across = a * (strength + 1) if a else b * strength
    down = c * (strength + 1) if c else d * strength
    return across, down


def offset_contours(contours, scale, offsets):
    """Contours in font units after the first step of ``scale``, as (x, y, on-curve) points.

    The points of a component are scaled without its offset, which is scaled
    by itself and may be rounded: see ``TransformedFont._component_offsets``.
    """
    return [
        [(scale.across(u - ax) + x, scale.up(v - ay) + y, on) for (u, v), on in contour]
        for contour, (ax, ay, x, y) in zip(contours, chain(offsets or (), repeat((0, 0, 0, 0))), strict=False)
    ]


def device_contours(outline, slant=0, *, rows=None, gray=False):
    """A FreeType outline of 26.6 points, y up, as contours, y down: see ``scan_contours``.

    ``slant`` is the 16.16 slope of simulated italic, where the outline is still upright.
    """
    raw = ([((x + fix_mul(y, slant), -y), on) for (x, y), on in contour] for contour in raw_contours(outline))
    return scan_contours(raw, rows, gray=gray)
