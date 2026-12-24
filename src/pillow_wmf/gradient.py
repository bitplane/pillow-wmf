"""Native GradientFill triangle rasterization in 48-bit fixed point.

Colours are 16-bit channels clamped to 0xff00. Each channel's plane is held
as a 64-bit value with 48 fractional bits: its per-pixel and per-row steps
are the plane's slopes divided by the triangle's doubled area and floored,
and its value at the top vertex carries a half-unit rounding bias. Rows run
from the top vertex to the row before the bottom one, each from the first
pixel at or after the edge on its left to the one at or after the edge on its
right. A horizontal edge on top starts its row with the exact colour of its
left vertex, without the bias. Pixels keep each channel's top 8 bits.
"""

from .numeric import float32, int32, round_away, trunc_div

MASK = (1 << 64) - 1
ONE = 1 << 48
LANE = 9  # Bytes for each channel in ``Shading.pixels``.


def _mdiv64(a, b, c):
    """Floor of a * b / c for b >= 0 and c > 0."""
    if a == 0 or b == 0:
        return 0
    if a < 0:
        return -((-a * b - 1) // c) - 1
    return a * b // c


def _gradient(p1, p2, p3):
    """Per-channel (dx step, dy step, value at p1) in 48-bit fixed point."""
    dx2, dx3 = p2[0] - p1[0], p3[0] - p1[0]
    dy2, dy3 = p2[1] - p1[1], p3[1] - p1[1]
    area = dy3 * dx2 - dy2 * dx3
    bias = min(dy3, min(dy2, 0)) + min(dx3, min(dx2, 0))
    size = abs(area)
    quotient, remainder = divmod(ONE, size)
    half = (size >> 1) + 1
    channels = []
    for i in range(2, 5):
        c1, c2, c3 = p1[i], p2[i], p3[i]
        along_y = int32((c3 - c1) * dx2 - (c2 - c1) * dx3)
        along_x = int32((c2 - c1) * dy3 - (c3 - c1) * dy2)
        if area < 0:
            along_x, along_y = -along_x, -along_y
        step_x = _mdiv64(along_x, remainder, size) + quotient * along_x
        step_y = _mdiv64(along_y, remainder, size) + quotient * along_y
        origin = (c1 << 48) + quotient * half + bias + trunc_div(remainder * half - bias - 1, size)
        channels.append((step_x, step_y, origin))
    return channels


def _lanes(values, times=1):
    """One integer with ``LANE`` bytes for each value modulo 2**64, all of them repeated."""
    return int.from_bytes(b"".join([(value & MASK).to_bytes(LANE) for value in values]) * times)


class Shading:
    """The colours of a triangle, and of all pixels around it, by three of its vertices and any horizontal edge on top."""

    def __init__(self, first, second, third, flat=None):
        self.x, self.y = first[:2]
        self.across, self.down, self.origin = zip(*_gradient(first, second, third), strict=True)
        self.flat = flat and min(flat)  # Its left vertex.

    def _at(self, x, y):
        """The channels of one pixel in fixed point."""
        if self.flat and y == self.flat[1]:
            return [
                (value << 48) + step * (x - self.flat[0])
                for value, step in zip(self.flat[2:], self.across, strict=True)
            ]
        return [
            value + across * (x - self.x) + down * (y - self.y)
            for value, across, down in zip(self.origin, self.across, self.down, strict=True)
        ]

    def color(self, x, y):
        return tuple([value >> 56 & 0xFF for value in self._at(x, y)])

    def pixels(self, boxes):
        """The RGB bytes of each box.

        A row is one integer, so that a single addition takes all of its pixels to the
        next row. The 64 bits of each channel have a byte before them for what they
        carry, which is enough for 255 additions.
        """
        widest = max(right - left for left, _, right, _ in boxes)
        offsets = _lanes(step * index for index in range(widest) for step in self.across)
        steps = _lanes(self.down, widest)
        for left, top, right, bottom in boxes:
            size = LANE * 3 * (right - left)
            spare = 8 * (LANE * 3 * widest - size)
            across, down = offsets >> spare, steps >> spare
            rows = []
            for y in range(top, bottom):
                if y == top or (self.flat and y == self.flat[1] + 1):
                    row = across + _lanes(self._at(left, y), right - left)
                else:
                    row += down
                rows.append(row.to_bytes(size)[1::LANE])
            yield b"".join(rows)


def _crossings(start, end, rows):
    """The first pixel at or after an edge on each of some rows."""
    (x, y), (x2, y2) = start[:2], end[:2]
    width, height = x2 - x, y2 - y
    return [x - (y - row) * width // height for row in rows]


def triangle_rows(corners, top_limit, bottom_limit):
    """The (y, left, right) rows of a triangle between two limits, and its ``Shading``. Colours are clamped already."""
    a, b, c = corners
    # Native order: top vertex, then the other two with a positive area.
    low = b
    if a[1] <= b[1]:
        low, a = a, b
    bottom = c
    if c[1] < a[1]:
        bottom, a = a, c
    top = a if a[1] < low[1] else low
    middle = low if a[1] < low[1] else a
    signed = (middle[1] - bottom[1]) * (top[0] - bottom[0]) - (top[1] - bottom[1]) * (middle[0] - bottom[0])
    if signed == 0:
        return [], None
    if signed < 0:
        middle, bottom = bottom, middle
    upper, lower = sorted((middle, bottom), key=lambda vertex: vertex[1])
    first, last = max(top[1], top_limit), min(lower[1], bottom_limit)
    if first >= last:
        return [], None
    turn = min(max(first, upper[1]), last)
    long = _crossings(top, lower, range(first, last))
    short = _crossings(top, upper, range(first, turn)) + _crossings(upper, lower, range(turn, last))
    rows = [(y, *sorted(ends)) for y, ends in enumerate(zip(long, short, strict=True), first)]
    return rows, Shading(top, middle, bottom, (top, upper) if top[1] == upper[1] else None)


def _midpoint(p, q):
    return [round_away(float32(float32(float32(b) - float32(a)) * 0.5) + float32(a)) for a, b in zip(p, q, strict=True)]


def _in_bounds(p, q, r, clip):
    xs, ys = (p[0], q[0], r[0]), (p[1], q[1], r[1])
    left, top, right, bottom = clip
    return min(xs) < right and left < max(xs) and min(ys) < bottom and top < max(ys)


SPLIT_EXTENT = 0x4000


def mesh_triangles(vertices, meshes, clip):
    """Yield each triangle's vertices in native drawing order.

    Meshes whose vertices span less than 0x4000 pixels each way draw in
    order. Larger ones are processed as a stack, last triangle first:
    triangles outside the clip bounds are dropped, and any edge longer than
    0x4000 on either axis splits the triangle at the midpoint of its longest
    edge, by single-precision arithmetic, the half on the second vertex's
    side drawn first. The stack and the added vertices have fixed capacity;
    drawing stops when either runs out. Drawing clamps the vertices' colours
    to 0xff00 in place, so later midpoints see the clamped values.
    """
    clamped = [(x, y, min(red, 0xFF00), min(green, 0xFF00), min(blue, 0xFF00)) for x, y, red, green, blue in vertices]
    xs, ys = [p[0] for p in clamped], [p[1] for p in clamped]
    if not clamped or (max(xs) - min(xs) < SPLIT_EXTENT and max(ys) - min(ys) < SPLIT_EXTENT):
        for first, second, third in meshes:
            corners = clamped[first], clamped[second], clamped[third]
            if _in_bounds(*corners, clip):
                yield corners
        return
    points = [list(v) for v in vertices]

    def draw(indexes):
        for index in indexes:
            points[index][2:5] = [min(channel, 0xFF00) for channel in points[index][2:5]]
        return tuple(tuple(points[index]) for index in indexes)

    vertex_limit = len(points) + 0x1C
    triangle_limit = len(meshes) + 0x38
    stack = [list(mesh) for mesh in meshes]
    owner = [False] * len(stack)
    vertex_count = len(points)
    count = len(stack)

    def pop():
        nonlocal count, vertex_count
        while True:
            count -= 1
            if owner[count]:
                vertex_count -= 1
            if not (count and owner[count]):
                return

    while count:
        triangle = stack[count - 1]
        if max(triangle) >= vertex_limit:
            break
        a, b, c = (points[i] for i in triangle)
        if not _in_bounds(a, b, c, clip):
            pop()
            continue
        edges = [(abs(p[0] - q[0]), abs(p[1] - q[1])) for p, q in ((a, b), (a, c), (b, c))]
        area = (b[1] - c[1]) * (a[0] - c[0]) - (a[1] - c[1]) * (b[0] - c[0])
        if all(dx <= SPLIT_EXTENT and dy <= SPLIT_EXTENT for dx, dy in edges) or area == 0:
            yield draw(triangle)
            pop()
            continue
        ab, ac, bc = (dx * dx + dy * dy for dx, dy in edges)
        i0, i1, i2 = triangle
        if ac < ab:
            # Split a-b (third c), or c-b (third a).
            near, far, third = (i0, i1, i2) if bc < ab else (i2, i1, i0)
        elif bc < ac:
            near, far, third = i0, i2, i1
        else:
            near, far, third = i2, i1, i0
        middle = _midpoint(points[near], points[far])
        middle[2:] = [value & 0xFFFF for value in middle[2:]]
        if vertex_count < len(points):
            points[vertex_count] = middle
        else:
            points.append(middle)
        # The halves are pushed above their parent, which popping the near
        # half (marked as owning the new vertex) then discards.
        index = count
        while len(stack) < index + 2:
            stack.append([0, 0, 0])
            owner.append(False)
        stack[index] = [near, third, vertex_count]
        stack[index + 1] = [far, third, vertex_count]
        owner[index + 1], owner[index] = False, True
        count = index + 2
        vertex_count += 1
        if vertex_limit < vertex_count or triangle_limit < count:
            break
