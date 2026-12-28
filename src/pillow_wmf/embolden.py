"""TrueType synthetic emboldening as the native rasterizer applies it.

GDI simulates a bold weight on a face that lacks one by moving outline points
in 26.6 device space, y up, after grid fitting and before scan conversion:

- each point's two adjacent edges are offset horizontally (and vertically,
  for a vertical strength) by the strength, toward the side they face;
- the point moves to where the offset edges meet, clamped to the strength;
- the whole outline then moves by the strength's left and lower parts.

A one-pixel horizontal strength takes a shortcut: edges running downward (the
right-hand side of the font's clockwise outlines) move right by the
strength's right part, edges running upward stay. Contours with fewer than
three points stay as they are, and consecutive coincident points move
together. All arithmetic is the rasterizer's integer arithmetic.
"""

from PIL import Image, ImageChops

from .font_scaler import fix_mul
from .numeric import trunc_div
from .outline_scan import flatten

HUNDREDTH = 0x28F  # In 16.16.
REPEATED = 50  # The most pixels of an em whose bold PostScript letters are copies of samples next to each other.

# How many samples small letters in ClearType get bolder by, how many stay blank before the ink that follows, and the
# least that an edge moves all the same.
SMEARED = 6
CLEAR = 4
LEAST_SMEARED = 2
# Letters of fewer pixels per em, and of fewer rows, keep clear of the ink that follows. Others are just wider.
SMEARED_EM = 25
SMEARED_ROWS = 49


def _div(divisor: int, value: int) -> int:
    """``value / divisor`` rounded half away from zero (the rasterizer's CompDiv)."""
    half = trunc_div(divisor, 2) if divisor else 0
    value += half if (divisor < 0) == (value < 0) else -half
    if not divisor:
        return 0x7FFFFFFF + (value < 0)
    return trunc_div(value, divisor)


def _mul26_6(a: int, b: int) -> int:
    if -0xB505 < a < 0xB505 and -0xB505 < b < 0xB505:
        return (a * b + 0x20) >> 6
    product = (abs(a) * abs(b) + 0x20) >> 6
    return -product if (a < 0) != (b < 0) else product


def _frac_sqrt(value: int) -> int:
    """The square root of a 2.30 fraction, as a 2.30 fraction."""
    if value < 0:
        return -0x80000000
    mask = 0xFFFFFFFF
    bit = 0x10000000
    root = 0x40000000 if value >= 0x40000000 else 0
    remainder = (value - 0x40000000) & mask if value >= 0x40000000 else value
    while True:
        last = remainder
        if bit + root <= last:
            last = (last - (bit + root)) & mask
            root = (root + bit * 2) & mask
        remainder = (last * 2) & mask
        bit >>= 1
        if not bit:
            break
    if root < remainder:
        difference = (remainder - root) & mask
        root += 1
        last = (difference * 2 - 1) & mask
    else:
        last = (last << 2) & mask
    return root + (root < last)


def _normalize(x: int, y: int) -> tuple[int, int]:
    """A unit vector in 2.14 (the interpreter's itrp_Normalize)."""
    if not x and not y:
        return 0x4000, 0
    if -0x7FFF <= x < 0x7FFF and -0x7FFF <= y <= 0x7FFE:
        shift, total = 15, x * x + y * y
        while total < 0x20000000:
            total <<= 2
            shift += 1
        x, y = x << shift, y << shift
    else:
        while x < 0x20000000:
            if x < -0x1FFFFFFF or not -0x1FFFFFFF <= y <= 0x1FFFFFFF:
                break
            x, y = x * 2, y * 2
        total = ((y * y + 0x20000000) >> 30) + ((x * x + 0x20000000) >> 30)
    root = _frac_sqrt(total)
    if not root:
        return 0x7FFF, 0x7FFF
    half = root // 2

    def component(value):
        rounded = value * 0x40000000 + (half if value >= 0 else -half)
        return (trunc_div(rounded, root) + 0x8000) >> 16

    return component(x), component(y)


def _intersect(p0, p1, q0, q1) -> tuple[int, int]:
    """Where line p0-p1 meets line q0-q1 (the rasterizer's Intersect26Dot6)."""
    pdx, pdy = p1[0] - p0[0], p1[1] - p0[1]
    qdx, qdy = q1[0] - q0[0], q1[1] - q0[1]
    if not pdy:
        if not qdx:
            return q0[0], p0[1]
        numerator, denominator = q0[1] - p0[1], -qdy
    elif not pdx:
        if not qdy:
            return p0[0], q0[1]
        numerator, denominator = q0[0] - p0[0], -qdx
    elif abs(pdx) < abs(pdy):
        numerator = _div(pdy, (q0[1] - p0[1]) * pdx) - q0[0] + p0[0]
        denominator = qdx - _div(pdy, qdy * pdx)
    else:
        numerator = (q0[1] - p0[1]) - _div(pdx, (q0[0] - p0[0]) * pdy)
        denominator = _div(pdx, qdx * pdy) - qdy
    if abs(denominator) < 0x11:
        return (q0[0] + p1[0]) >> 1, (p1[1] + q0[1]) >> 1
    return q0[0] + _div(denominator, qdx * numerator), q0[1] + _div(denominator, qdy * numerator)


def _area(contour) -> int:
    """Twice the area within a contour, y up, negative where it runs clockwise."""
    return sum(
        x * after[1] - after[0] * y for (x, y, *_), after in zip(contour, contour[1:] + contour[:1], strict=True)
    )


def _bounds(contour):
    xs, ys = [point[0] for point in contour] or [0], [point[1] for point in contour] or [0]
    return min(xs), min(ys), max(xs), max(ys)


def _within(contour, other) -> bool:
    """Whether most points of a contour lie within another. Those on its edge, but for a unit's rounding, don't count.

    Of as many points inside as outside, the one furthest to the upper right decides.
    """
    edges = list(zip(other, other[1:] + other[:1], strict=True))
    balance, corner, decides = 0, None, True
    for x, y, *_ in contour:
        inside = False
        for (ax, ay, *_), (bx, by, *_) in edges:
            if ay > y + 1 < by or ay < y - 1 > by:
                continue
            side = (bx - ax) * (y - ay) - (x - ax) * (by - ay)
            if min(ax, bx) - 1 <= x <= max(ax, bx) + 1 and abs(side) <= max(abs(bx - ax), abs(by - ay)):
                break
            if (ay > y) != (by > y):
                inside ^= side > 0 if by > ay else side < 0
        else:
            balance += 1 if inside else -1
            if corner is None or x + y > corner:
                corner, decides = x + y, inside
    return balance > 0 or not balance and decides


def turned_contours(contours) -> list[bool]:
    """Which contours run the other way round: anticlockwise, y up, or clockwise where they are holes.

    A hole is what lies for the most part within an odd number of larger ones, however they run. Curves count, not
    their control points: those of a hole can stick out of a thin letter.
    """
    if len(contours) > 1:
        lines = (flatten([((x, y), on) for x, y, on in contour]) or () for contour in contours)
        contours = [[(float(x), float(y)) for x, y in line] for line in lines]
    areas = [_area(contour) for contour in contours]
    bounds = [_bounds(contour) for contour in contours]
    turned = []
    for contour, area, (left, bottom, right, top) in zip(contours, areas, bounds, strict=True):
        around = sum(
            abs(size) > abs(area)
            and west <= right
            and south <= top
            and east >= left
            and north >= bottom
            and _within(contour, other)
            for other, size, (west, south, east, north) in zip(contours, areas, bounds, strict=True)
        )
        turned.append((area > 0) == (around % 2 == 0))
    return turned


def bold_box(sides, samples: tuple[int, int], *, whole: bool) -> tuple[int, int, int, int]:
    """How far GDI+ moves the edges of bold PostScript letters to the left, right, down and up, in 16.16 samples.

    ``sides`` are those of the em, see ``em_sides``, and ``samples`` are a pixel's across and down. It is a hundredth
    of the em each way, in ``whole`` samples for letters that are fitted to the pixels and that don't turn.
    """
    if not whole:
        across, up = (fix_mul(side, HUNDREDTH) for side in sides)
        return across, across, up, up
    if samples[0] > 1 and is_repeated(sides[0], samples[0]):
        # Tall narrow letters get as much wider as copies of their samples would make them.
        return 0, bold_repeats(sides[0], samples[0]) << 16, 0, 0
    across, up = (fix_mul(side + 0x8000 & -0x10000, HUNDREDTH) for side in sides)
    return across + 0x8000 & -0x10000, (across & -0x10000) + 0x10000, up & -0x10000, up + 0x8000 & -0x10000


def is_repeated(side: int, samples: int) -> bool:
    """Whether an em is so short along its line, in 16.16 samples of so many a pixel, that copies make letters bold."""
    return side + 0x8000 >> 16 <= REPEATED * samples


def bold_repeats(side: int, across: int, down: int = 1) -> int:
    """How many samples wider all ``down`` rows of a pixel get together, by the em along its line in 16.16 samples."""
    half = across * down // 2
    return min(max((fix_mul(side - (8 * across << 16), 0x10000 * down // 24) + 0x8000 >> 16) + half, half), 2 * half)


def _corners(contour) -> list[int]:
    """Where the points of a contour are that don't repeat the one before."""
    return [at for at, point in enumerate(contour) if point[:2] != contour[at - 1][:2]]


def is_clockwise(contours) -> bool:
    """Whether GDI+ takes a PostScript glyph for clockwise, y up, by its contours of (x, y, on) points.

    It does if fewer than two of the edges that end furthest to the right, left, top and bottom are followed by a turn
    to the left. The control points of curves count as any others.
    """
    edges = []
    for contour in contours:
        points = [contour[at][:2] for at in _corners(contour)]
        edges += zip(points, points[1:] + points[:1], points[2:] + points[:2], strict=True)
    if not edges:
        return False
    ends = (extreme(edges, key=lambda edge: edge[1][axis]) for axis in (0, 1) for extreme in (max, min))
    turns = ((x - ax) * (by - y) - (y - ay) * (bx - x) for (ax, ay), (x, y), (bx, by) in ends)
    return sum(turn > 0 for turn in turns) < 2


def thicken(contours, box):
    """Contours of (x, y, on) points in 16.16 samples, y up, in bold as GDI+ makes PostScript letters.

    Each edge moves to where a ``bold_box`` reaches that runs along it, and each point to where its two edges meet,
    but no further than the box reaches. The control points of curves count as any others. The letter then moves by
    the left and lower parts of the box.
    """
    left, right, down, up = box
    way = -1 if is_clockwise(contours) else 1

    def moved(start, end):
        dx, dy = way * (end[0] - start[0]), way * (end[1] - start[1])
        x, y = right if dy > 0 else -left if dy < 0 else 0, up if dx < 0 else -down if dx > 0 else 0
        return (start[0] + x, start[1] + y), (end[0] + x, end[1] + y)

    result = []
    for contour in contours:
        places, thick = _corners(contour), list(contour)
        for before, at, after in zip(places[-1:] + places, places, places[1:] + places[:1], strict=False):
            x, y, _ = contour[at]
            meeting = _meeting(moved(contour[before], contour[at]), moved(contour[at], contour[after]))
            point = [
                max(old - least, min(old + most, new)) + least
                for old, new, least, most in zip((x, y), meeting, (left, down), (right, up), strict=True)
            ]
            # A point and its repeats move together.
            for place in range(at, after if after > at else after + len(contour)):
                thick[place % len(contour)] = *point, contour[place % len(contour)][2]
        result.append(thick)
    return result


def _meeting(first, second) -> tuple[int, int]:
    """Where the lines through two edges meet, or the start of the second if they don't."""
    ((ax, ay), (bx, by)), ((cx, cy), (dx, dy)) = first, second
    cross = (bx - ax) * (dy - cy) - (by - ay) * (dx - cx)
    if (bx, by) == (cx, cy) or not cross:
        return cx, cy
    along = ((ay - cy) * (dx - cx) - (ax - cx) * (dy - cy)) / cross
    return int((bx - ax) * along + ax), int((by - ay) * along + ay)


def postscript_repeats(em: int) -> int:
    """How many pixels wider GDI makes the bitmaps of PostScript outlines, by the whole pixels per em."""
    return (em + 47) // 37


def repeated(image: Image.Image, across: int, down: int = 0) -> Image.Image:
    """A mask of 8 bits with its copies up to so many pixels right and down, or left and up if negative.

    A pixel takes the most that any of them has. The result has room for all of them.
    """
    width, height = image.size
    result = Image.new("L", (width + abs(across), height + abs(down)))
    result.paste(image, (max(0, -across), max(0, -down)))
    for steps, offset in ((across, (1, 0)), (down, (0, 1))):
        reached, distance = 0, abs(steps)
        while reached < distance:
            step = min(reached + 1, distance - reached) * (1 if steps > 0 else -1)
            result = ImageChops.lighter(result, ImageChops.offset(result, step * offset[0], step * offset[1]))
            reached += abs(step)
    return result


def _row_runs(image: Image.Image) -> list[list[tuple[int, int]]]:
    """Where the runs of ink in each row of a mask begin and end."""
    width, pixels, rows = image.width, image.tobytes(), []
    for start in range(0, len(pixels), width):
        row, runs, end = pixels[start : start + width] + b"\0", [], 0
        while row.count(255, end):
            left = row.index(255, end)
            end = row.index(0, left)
            runs.append((left, end))
        rows.append(runs)
    return rows


def _edge_below(runs, below, edge: int) -> int | None:
    """The edge that goes on in the next row from the right edge of a run, or None where it breaks off."""
    after = next((left for left, _ in runs if left >= edge), None)
    for left, right in below:
        if left <= edge < right:
            # It goes to the right, below what is blank in this row.
            return right if right - edge < SMEARED and (after is None or right < after) else None
    before = max((right for _, right in below if right <= edge), default=None)
    if before is None or edge - before >= SMEARED:
        return None
    return before if any(left <= before and right == edge for left, right in runs) else None


def smeared(image: Image.Image) -> Image.Image:
    """A mask of 6 samples a pixel across, made bolder as DirectWrite does it with small letters in ClearType.

    Ink reaches up to a pixel further to the right, but keeps clear of the ink that follows. An edge that runs down
    through several rows moves by one amount in all of them, so that it stays as smooth as it was: the mean of what
    there is room for.
    """
    rows = _row_runs(image)
    moved = [{} for _ in rows]
    for top, runs in enumerate(rows):
        for _, edge in reversed(runs):
            if edge in moved[top]:
                continue
            line = []
            for row in range(top, len(rows)):
                line.append((row, edge))
                below = rows[row + 1] if row + 1 < len(rows) else ()
                edge = _edge_below(rows[row], below, edge)
                if edge is None:
                    break
            gaps = [
                min((left - edge for left, _ in rows[row] if left >= edge), default=CLEAR + SMEARED)
                for row, edge in line
            ]
            room = sum(min(max(gap - CLEAR, 0), SMEARED) for gap in gaps)
            amount = max((room + len(gaps) // 2) // len(gaps), LEAST_SMEARED)
            for (row, edge), gap in zip(line, gaps, strict=True):
                moved[row].setdefault(edge, min(amount, gap))
    result = Image.new("L", (image.width + SMEARED, image.height))
    result.paste(image)
    for row, edges in enumerate(moved):
        for edge, amount in edges.items():
            result.paste(255, (edge, row, edge + amount, row + 1))
    return result


def embolden(contours, x_strength: int, y_strength: int = 0, *, grid_fitted: bool, turned=None):
    """Embolden contours of (x, y, on) 26.6 points, y up, clockwise outside.

    ``x_strength`` and ``y_strength`` are whole pixels. A grid-fitted outline
    puts a strength's odd pixel on the right and top; otherwise each side
    takes half. ``turned`` tells which contours run the other way round, and
    they keep doing so.
    """
    turned = turned or [False] * len(contours)
    # ``top`` offsets edges facing up and ``bottom`` edges facing down, and the
    # outline then moves up by ``bottom``: the odd pixel goes to the lower half.
    if grid_fitted:
        left, top = (x_strength >> 1) << 6, (y_strength >> 1) << 6
        right, bottom = (x_strength - (x_strength >> 1)) * 64, (y_strength - (y_strength >> 1)) * 64
    else:
        left = right = x_strength << 5
        bottom = top = y_strength << 5
    simple = x_strength == 1
    result = []
    for contour, against in zip(contours, turned, strict=True):
        count = len(contour)
        if count < 3:
            result.append(list(contour))
            continue
        moved = [list(point) for point in contour]
        index = 0
        while index < count:
            current = contour[index][:2]
            last = index
            while last + 1 < count and contour[last + 1][:2] == current:
                last += 1
            previous = contour[index - 1][:2] if index else contour[-1][:2]
            following = contour[last + 1][:2] if last + 1 < count else contour[0][:2]
            point = _embolden_point(previous, current, following, against, simple, left, right, bottom, top)
            for k in range(index, last + 1):
                moved[k][0], moved[k][1] = point
            index = last + 1
        result.append([tuple(point) for point in moved])
    return result


def _embolden_point(previous, current, following, against, simple, left, right, bottom, top):
    # Each edge's left normal, (-dy, dx), faces outward on a clockwise outline.
    first = (previous[1] - current[1], current[0] - previous[0])
    second = (current[1] - following[1], following[0] - current[0])
    if against:
        first, second = (-first[0], -first[1]), (-second[0], -second[1])
    if simple:
        start, end = previous, following
        one = (current[0] + (right if first[0] > 0 else 0), current[1])
        two = (current[0] + (right if second[0] > 0 else 0), current[1])
    else:

        def offset(normal):
            nx, ny = (component >> 8 for component in _normalize(*normal))
            return _mul26_6(nx, right if nx >= 1 else left), _mul26_6(ny, top if ny >= 0 else bottom)

        (ax, ay), (bx, by) = offset(first), offset(second)
        start, one = (previous[0] + ax, previous[1] + ay), (current[0] + ax, current[1] + ay)
        two, end = (current[0] + bx, current[1] + by), (following[0] + bx, following[1] + by)
    if one == two:
        x, y = two
    else:
        x, y = _intersect(start, one, two, end)
        dx, dy = x - current[0], y - current[1]
        if right < dx:
            x = current[0] + right
        if dx < -left:
            x = current[0] - left
        if dy < -bottom:
            y = current[1] - bottom
        if top < dy:
            y = current[1] + bottom  # (sic) the rasterizer clamps upward moves by the lower half
    return x + left, y + bottom
