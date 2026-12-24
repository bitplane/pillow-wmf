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

from fractions import Fraction

from PIL import Image, ImageChops

from .numeric import trunc_div
from .outline_scan import flatten, sign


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


def postscript_turned(contours) -> list[bool]:
    """``turned_contours`` as GDI+ takes them in PostScript outlines, whose contours are anticlockwise outside.

    One answer holds for the whole glyph, and contours that disagree with it get thinner. A glyph is clockwise if the
    contour of its lowest point and that of its highest are, of equal ones the furthest to the left and to the right.
    Of the simple rules that were tried only this one fits the 44 letters that Windows drew of ``direction.otf`` and
    ``direction-curves.otf``.
    """
    outlines = [contour for contour in contours if contour]
    clockwise = bool(outlines) and all(
        _area(extreme(outlines, key=lambda contour: extreme((y, x) for x, y, _ in contour))) < 0
        for extreme in (min, max)
    )
    return [not clockwise] * len(contours)


def turned_clockwise(contours) -> bool:
    """Whether GDI+ takes a PostScript glyph for clockwise, y up, by its outline as it is turned on the device.

    It is if three or all of the contours of its lowest, highest, leftmost and rightmost points are. ``postscript_turned``
    says the same of all the letters it was found with. Windows' choice for one letter changes with the angle.
    """
    outlines = [contour for contour in contours if contour]
    ends = (
        extreme(outlines, key=lambda contour: extreme((point[axis], point[1 - axis]) for point in contour))
        for axis in (0, 1)
        for extreme in (min, max)
    )
    return bool(outlines) and sum(_area(contour) < 0 for contour in ends) > 2


def thicken(contours, right: int, up: int, *, clockwise: bool):
    """Make contours of (x, y, on) points, y up, so much wider to the right and higher, as GDI+ does ClearType's.

    Each edge moves to where a box of that size reaches whose centre runs along it, and each point to where its two
    edges meet, but no further than the box reaches. The control points of curves count as any others.
    """
    wide, high = Fraction(right, 2), Fraction(up, 2)
    result = []
    for contour in contours:
        # A point and its repeats move together.
        corners = [at for at, point in enumerate(contour) if point[:2] != contour[at - 1][:2]]
        if len(corners) < 3:
            result.append(list(contour))
            continue
        moved = []
        for before, at, after in zip(corners[-1:] + corners, corners, corners[1:] + corners[:1], strict=False):
            (ax, ay, *_), (x, y, *_), (bx, by, *_) = contour[before], contour[at], contour[after]
            first, second = (y - ay, ax - x), (by - y, x - bx)
            if clockwise:
                first, second = ((-nx, -ny) for nx, ny in (first, second))
            dx, dy = _box_corner(first, second, wide, high)
            place = round(x + dx + wide), round(y + dy + high)
            count = (after - at) % len(contour)
            moved += ((*place, contour[(at + k) % len(contour)][2]) for k in range(count))
        # Start where the contour did.
        start = -corners[0] % len(contour)
        result.append(moved[start:] + moved[:start])
    return result


def _box_corner(first, second, wide: Fraction, high: Fraction) -> tuple[Fraction, Fraction]:
    """How far a point moves between two edges with these outward normals."""
    (ax, ay), (bx, by) = first, second
    cross = ax * by - ay * bx
    if not cross:
        return sign(ax) * wide, sign(ay) * high
    a, b = (abs(nx) * wide + abs(ny) * high for nx, ny in (first, second))
    x, y = (a * by - b * ay) / cross, (ax * b - bx * a) / cross
    return max(-wide, min(wide, x)), max(-high, min(high, y))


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
