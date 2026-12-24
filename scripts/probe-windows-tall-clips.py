"""Find how tall the clip regions are that GDI makes of outlines, and what it makes of small and of far ones.

Each outline is tried as a path, as a rectangle under a shear, and as the region of ExtCreateRegion under one:

    KIND ROWS made=BOOL seconds=S [box=L,T,R,B exact=BOOL count=N rectangles=...]
    limit KIND made=ROWS failed=ROWS
    turned JSON    what ExtCreateRegion makes of small rectangles, and of some at the end of its coordinates
    far JSON       with ``--far``, which only does this: what each way to make a clip gives beyond those coordinates

``exact`` tells whether the region has the pixels whose centres are within the outline. The outlines come in the
order of what they answer, and the last ones are left out once the time is up.
"""

import ctypes
import json
import random
import struct
import sys
import time
from ctypes import wintypes

from windows_wmf_render import bind, check, reference_surface

MILLION = 1_000_000
HEIGHTS = tuple(MILLION * rows for rows in (132, 100, 66, 33, 5, 1))
LEAN = 16
RGN_AND, RGN_COPY = 1, 5
HUGE = 2**27 - 1
SECONDS = 600
START = time.monotonic()


class XForm(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("m11", "m12", "m21", "m22", "dx", "dy")]


def slanted(left, top, bottom, width=8):
    """A parallelogram whose sides go ``LEAN`` pixels to the right on their way down."""
    return (left, top), (left + width, top), (left + width + LEAN, bottom), (left + LEAN, bottom)


def slanted_pixels(left, top, bottom, width=8):
    """The rectangles of the pixels in it."""
    starts = [top, *(top + step * (bottom - top) // LEAN + 1 for step in range(LEAN)), bottom]
    return [
        (left + step, first, left + step + width, end)
        for step, (first, end) in enumerate(zip(starts, starts[1:], strict=False))
        if first < end
    ]


def curved(half):
    """A convex outline of 60 points."""
    ys = [round(half * (step - 15) / 15) for step in range(31)]
    side = [(round(2000 * (1 - (y / half) ** 2)), y) for y in ys]
    return (*side, *((-x, y) for x, y in reversed(side[1:-1])))


def zigzag(half, count):
    """An outline of ``count`` points that is not convex, with two sides in every row."""
    steps = count - 2
    ys = [round(half * (2 * step - steps + 1) / (steps - 1)) for step in range(steps)]
    if count == 4:
        return (0, -half), (LEAN, 0), (0, half), (4, 0)
    return ((0, -half), *((LEAN - 8 * (step % 2), y) for step, y in enumerate(ys)), (0, half))


def crown(half, count):
    """An outline of ``count`` points, an even number, with ``count - 4`` sides in the rows of its upper half."""
    points = [(4 * step, 0 if step % 2 else -half) for step in range(count - 3)]
    return (*points, (points[-1][0] + 4, -half), (points[-1][0] + 4, half), (-4, half))


# What makes the outlines of a path from half its height.
PATHS = {
    "path-one": lambda half: (slanted(0, -half, half),),
    "path-two": lambda half: (slanted(0, -half, half), slanted(40, -half, half)),
    "path-triangle": lambda half: (((0, -half), (LEAN, -half), (LEAN, half)),),
    "path-two-stacked": lambda half: (slanted(0, -half, -9), slanted(0, 9, half)),
    "path-one-hollow": lambda half: (
        ((0, -half), (4, -half), (4, half - 9), (12, half - 9), (12, -half), (16, -half), (16, half), (0, half)),
    ),
    "path-one-curved": lambda half: (curved(half),),
    **{f"path-zigzag-{count}": lambda half, count=count: (zigzag(half, count),) for count in (4, 5, 8, 16, 40)},
    "path-two-triangles": lambda half: tuple(((x, -half), (x + 9, -half), (x + 9, half)) for x in (0, 40)),
    "path-three-triangles": lambda half: tuple(((x, -half), (x + 9, -half), (x + 9, half)) for x in (0, 20, 40)),
    "path-four": lambda half: tuple(slanted(40 * index, -half, half) for index in range(4)),
    "path-triangle-and-curved": lambda half: (((80, -half), (90, -half), (90, half)), curved(half)),
    **{f"path-crown-{count}": lambda half, count=count: (crown(half, count),) for count in (6, 12, 40)},
}
# The rectangles of a region from half its height.
REGIONS = {
    "region-one": lambda half: ((8, -half, 16, half),),
    "region-two": lambda half: ((8, -half, 16, half), (48, -half, 56, half)),
    "region-two-stacked": lambda half: ((8, -half, 16, -8), (8, 8, 16, half)),
}
KINDS = (
    *("path-one", "path-two", "region-one", "region-two", "rectangle", "path-one-hollow"),
    *("path-two-stacked", "region-two-stacked", "path-triangle", "path-one-curved"),
    *(f"path-zigzag-{count}" for count in (4, 5, 8, 16, 40)),
    *("path-two-triangles", "path-three-triangles", "path-four", "path-triangle-and-curved"),
    *(f"path-crown-{count}" for count in (6, 12, 40)),
)


class Probe:
    def __init__(self, gdi, dc):
        ptr, integer, boolean = ctypes.c_void_p, ctypes.c_int, wintypes.BOOL
        rect, dword = ctypes.POINTER(wintypes.RECT), wintypes.DWORD
        self.dc = dc
        four = integer, integer, integer, integer
        self.create = bind(gdi, "CreateRectRgn", ptr, *four)
        self.ext_create = bind(gdi, "ExtCreateRegion", ptr, ctypes.POINTER(XForm), dword, ctypes.c_char_p)
        self.combine = bind(gdi, "CombineRgn", integer, ptr, ptr, ptr, integer)
        self.region_box = bind(gdi, "GetRgnBox", integer, ptr, rect)
        self.region_data = bind(gdi, "GetRegionData", dword, ptr, dword, ptr)
        self.holds = bind(gdi, "PtInRegion", boolean, ptr, integer, integer)
        self.delete = bind(gdi, "DeleteObject", boolean, ptr)
        self.select_clip = bind(gdi, "SelectClipRgn", integer, ptr, ptr)
        self.clip_region = bind(gdi, "GetClipRgn", integer, ptr, ptr)
        self.intersect = bind(gdi, "IntersectClipRect", integer, ptr, *four)
        self.exclude = bind(gdi, "ExcludeClipRect", integer, ptr, *four)
        self.begin, self.end = (bind(gdi, name, boolean, ptr) for name in ("BeginPath", "EndPath"))
        self.polygon = bind(gdi, "Polygon", boolean, ptr, ptr, integer)
        self.select_path = bind(gdi, "SelectClipPath", boolean, ptr, integer)
        self.graphics_mode = bind(gdi, "SetGraphicsMode", integer, ptr, integer)
        self.world = bind(gdi, "SetWorldTransform", boolean, ptr, ctypes.POINTER(XForm))

    def box(self, region):
        box = wintypes.RECT()
        self.region_box(region, ctypes.byref(box))
        return box.left, box.top, box.right, box.bottom

    def rectangles(self, region, most=1 << 16):
        """What GetRegionData gives of a region, or None if that is too long."""
        size = self.region_data(region, 0, None)
        if not 32 <= size <= 32 + 16 * most:
            return None
        data = ctypes.create_string_buffer(size)
        check(self.region_data(region, size, data), "GetRegionData")
        count = struct.unpack_from("<I", data.raw, 8)[0]
        return [struct.unpack_from("<4i", data.raw, 32 + 16 * index) for index in range(count)]

    def create_region(self, rectangles, transform):
        header = struct.pack("<4I4i", 32, 1, len(rectangles), 16 * len(rectangles), 0, 0, 0, 0)
        data = header + b"".join(struct.pack("<4i", *rectangle) for rectangle in rectangles)
        return self.ext_create(ctypes.byref(XForm(*transform)) if transform else None, len(data), data)

    def rows(self, region, half):
        """The pixels of some rows, near where a side moves by one."""
        return {
            y: [x for x in range(-2, 68) if self.holds(region, x, y)]
            for step in (0, 5, 11, 15)
            for y in (-half + step * half // 8, -half + step * half // 8 + 1)
        }

    def clip(self, kind, half):
        """Whether the clip can be made, and its region if it can."""
        shear = 1.0, 0.0, LEAN / (2 * half), 1.0, 0.0, 0.0
        if kind in REGIONS:
            return self.create_region(REGIONS[kind](half), shear)
        self.select_clip(self.dc, None)
        # A clip that a call that fails leaves alone.
        check(self.intersect(self.dc, 1, 1, 3, 3), "IntersectClipRect")
        if kind == "rectangle":
            self.select_clip(self.dc, None)
            self.graphics_mode(self.dc, 2)
            check(self.world(self.dc, ctypes.byref(XForm(*shear))), "SetWorldTransform")
            made = self.intersect(self.dc, 8, -half, 16, half)
            self.world(self.dc, ctypes.byref(XForm(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
            self.graphics_mode(self.dc, 1)
        else:
            check(self.begin(self.dc), "BeginPath")
            for outline in PATHS[kind](half):
                points = (wintypes.POINT * len(outline))(*outline)
                check(self.polygon(self.dc, points, len(outline)), "Polygon")
            check(self.end(self.dc), "EndPath")
            made = self.select_path(self.dc, RGN_COPY)
        if not made:
            return None
        region = check(self.create(0, 0, 0, 0), "CreateRectRgn")
        found = self.clip_region(self.dc, region)
        self.select_clip(self.dc, None)
        if found != 1:
            self.delete(region)
            print(f"GetClipRgn gives {found}", flush=True)
            return None
        return region

    def attempt(self, kind, rows, look=True):
        """Make one clip of about so many rows and print it; (made, exact)."""
        started = time.monotonic()
        half = rows // 2 if kind in PATHS else rows // 16 * 8  # Which a float holds.
        region = self.clip(kind, half)
        line = f"{kind} {2 * half} made={bool(region)} seconds={time.monotonic() - started:.2f}"
        exact = None
        if region:
            line += " box={},{},{},{}".format(*self.box(region))
            if look:
                # A combination joins equal rows.
                joined, all_of_it = self.create(0, 0, 0, 0), self.create(-HUGE, -HUGE, HUGE, HUGE)
                combined = self.combine(joined, region, all_of_it, RGN_AND)
                found = self.rectangles(joined, 4096) if combined else None
                lefts = {"path-one": (0,), "region-one": (0,), "rectangle": (0,)}.get(kind, (0, 40))
                if not combined:
                    line += f" not joined, rows={self.rows(region, half)}"
                elif kind in ("path-one", "path-two", "region-one", "region-two", "rectangle"):
                    pixels = [rectangle for left in lefts for rectangle in slanted_pixels(left, -half, half)]
                    exact = found is not None and sorted(found) == sorted(pixels)
                    line += f" exact={exact}"
                line += f" count={len(found) if found is not None else None}"
                if found is not None and len(found) <= 40 and not exact:
                    line += f" rectangles={found}"
                self.delete(joined)
                self.delete(all_of_it)
            self.delete(region)
        print(line, flush=True)
        return bool(region), exact

    def limits(self, kind):
        """Try the heights, then find where the answers change."""
        answers = {rows: self.attempt(kind, rows) for rows in HEIGHTS if not late()}
        for name, index, precision in (("limit", 0, 2 if kind in PATHS else 16), ("inexact", 1, 1 << 16)):
            known = [(rows, answer[index]) for rows, answer in answers.items() if answer[index] is not None]
            fails = min((rows for rows, good in known if not good), default=None)
            works = max((rows for rows, good in known if good and rows < (fails or 0)), default=None)
            if fails is None or works is None:
                print(f"{name} {kind} not found in {known}", flush=True)
                continue
            while fails - works > precision and not late():
                rows = (works + fails) // (2 * precision) * precision
                answer = self.attempt(kind, rows, look=index == 1)[index]
                works, fails = (rows, fails) if answer else (works, rows)
            print(f"{name} {kind} made={works} failed={fails}", flush=True)

    def turned(self, rectangles, transform):
        region = self.create_region(rectangles, transform)
        result = {"rectangles": rectangles, "transform": transform, "made": bool(region)}
        if region:
            result |= {"box": self.box(region), "pixels": self.rectangles(region)}
            self.delete(region)
        print("turned " + json.dumps(result), flush=True)

    def far(self, way, rectangles, transform):
        """The region of the first rectangle, or of all of them for ExtCreateRegion, made in one of ``FAR_WAYS``."""
        region = None
        if way == "region":
            region = self.create_region(rectangles, transform)
        else:
            rectangles = rectangles[:1]
            left, top, right, bottom = rectangles[0]
            self.select_clip(self.dc, None)
            if way == "exclude":
                whole = check(self.create(-HUGE, -HUGE, HUGE, HUGE), "CreateRectRgn")
                self.select_clip(self.dc, whole)
                self.delete(whole)
            self.graphics_mode(self.dc, 2)
            check(self.world(self.dc, ctypes.byref(XForm(*transform))), "SetWorldTransform")
            if way == "path":
                points = (wintypes.POINT * 4)((left, top), (right, top), (right, bottom), (left, bottom))
                check(self.begin(self.dc), "BeginPath")
                drawn = self.polygon(self.dc, points, 4)
                self.end(self.dc)
                made = drawn and self.select_path(self.dc, RGN_COPY)
            else:
                made = (self.exclude if way == "exclude" else self.intersect)(self.dc, left, top, right, bottom)
            self.world(self.dc, ctypes.byref(XForm(1.0, 0.0, 0.0, 1.0, 0.0, 0.0)))
            self.graphics_mode(self.dc, 1)
            if made:
                region = check(self.create(0, 0, 0, 0), "CreateRectRgn")
                if self.clip_region(self.dc, region) != 1:
                    self.delete(region)
                    region = None
            self.select_clip(self.dc, None)
        result = {"way": way, "rectangles": rectangles, "transform": transform, "made": bool(region)}
        if region:
            pixels = self.rectangles(region)
            result |= {"box": self.box(region), "count": pixels and len(pixels), "pixels": pixels and pixels[:60]}
            self.delete(region)
        print("far " + json.dumps(result), flush=True)


FAR_WAYS = "region", "intersect", "exclude", "path"


def far_clips():
    """(rectangles, transform) of regions around places on both sides of where 28.4 coordinates end or start again."""
    generator = random.Random(526)
    turns = (
        *((0.0, 1.0, -1.0, 0.0), (0.0, -1.0, 1.0, 0.0), (0.0, 1.0, 1.0, 0.0), (0.0, 4.0, -2.0, 0.0)),
        *((0.75, 0.625, -0.625, 0.75), (-0.5, 0.75, 0.75, 0.5), (1.0, 0.0, 0.5, 1.0), (1.0, 0.25, 0.0, 1.0)),
        *((3.0, 0.5, -1.0, 2.0), (-1.0, 0.0, 0.0, 1.0), (2.0, 0.0, 0.0, 2.0), (4.0, 0.0, 0.0, -0.5)),
        (1.0, 0.0, 0.0, 1.0),
    )
    places = [sign * (end + by) for end in (2**27, 2**28, 2**29, 2**31) for sign in (1, -1) for by in (-4096, 4096)]
    for index in range(240):
        m11, m12, m21, m22 = turns[index % len(turns)]
        places_here = [generator.choice(places), generator.choice((0, 0, 600, generator.choice(places)))]
        generator.shuffle(places_here)
        moved = [generator.choice((0, 0, place, place // 2)) for place in places_here]
        x, y = (place - by for place, by in zip(places_here, moved, strict=True))
        scale = m11 * m22 - m12 * m21
        x, y = (x * m22 - y * m21) / scale, (y * m11 - x * m12) / scale
        x, y = (max(-(2**31) + 20_000, min(2**31 - 20_000, round(value) // 16 * 16)) for value in (x, y))
        # Some reach over the end.
        size = generator.choice((160, 160, 12_000))
        rectangles = [(x, y, x + size, y + 96), (x + 32, y + 192, x + 64, y + 320), (x - 96, y + 48, x - 48, y + 256)]
        yield rectangles[: 1 + index // len(turns) % 3], (m11, m12, m21, m22, *map(float, moved))
    # From here to there, so that the sides are longer than 32 bits hold.
    for reach in (2**26, 2**27 - 512, 2**27 + 512, 2**28 - 512, 2**28 + 512):
        for slope in (2.0**-22, -(2.0**-24)):
            for start in (0, -reach):
                yield [(start, 0, reach, 64)], (1.0, slope, 0.0, 1.0, 0.0, 0.0)
                yield [(0, start, 64, reach)], (0.0, 1.0, 1.0, slope, 0.0, 0.0)
                yield [(start, 0, reach, 64)], (1.0, slope, -0.5, 1.0, float(2**27 - 512), 0.0)
                # Which corner comes before one that cannot be converted, within an outline and from one to the next.
                yield [(start, 0, reach, 64), (40, 96, 72, 128), (0, 160, reach, 192)], (1.0, slope, 0.0, 1.0, 0.0, 0.0)
                yield [(40, 0, 72, 32), (start, 24, reach, 96)], (0.0, 1.0, 1.0, 0.0, 0.0, 0.0)
    for reach in (2**27 - 512, 2**27 + 512, -(2**27) - 512):
        near, far = (40, 96, 72, 128), (min(reach, 8), 0, max(reach, 8), 64)
        down = tuple(far[index] for index in (1, 0, 3, 2))
        for rectangles in ([near, far], [far, near], [down, near], [near, down, far]):
            yield rectangles, (2.0, 0.0, 0.0, 2.0, 0.0, 0.0)
            yield rectangles, (0.0, 2.0, 2.0, 0.0, 0.0, 0.0)
    # Translations that do not fit 32 bits themselves.
    for matrix in ((1.0, 0.0, 0.0, 1.0), (0.0, 1.0, -1.0, 0.0), (2.0, 0.0, 0.0, 2.0)):
        for far in (2.0**32 - 4096, 2.0**32 + 4096, -(2.0**32) - 4096, 2.0**33 + 4096, 1e20):
            yield [(0, 0, 160, 96)], (*matrix, far, 0.0)
    # Whether an axis that keeps its scale is as exact as a translation.
    for matrix in ((-1.0, 0.0, 0.0, 1.0), (1.0, 0.0, 0.0, 2.0), (1.0, 0.0, 0.0, 1.0), (0.0, 1.0, 1.0, 0.0)):
        for x, y in ((2**25 + 1, 3), (3, 2**25 + 3), (2**26 + 3, 2**25 + 1)):
            yield [(x, y, x + 35, y + 22)], (*matrix, 16.0, 0.0)


def late():
    return time.monotonic() - START > SECONDS


def small_regions():
    """(rectangles, transform) of regions of a few rectangles, many of them too thin for a pixel."""
    generator = random.Random(501)
    turns = (0.8, 0.6, -0.6, 0.8), (0.0, 1.0, -1.0, 0.0), (0.5, 0.25, -0.125, 0.375), (1.0, 0.0, 0.5, 1.0)
    for index in range(240):
        rectangles = []
        for _ in range(index % 4):
            x, y = generator.randint(-40, 40), generator.randint(-40, 40)
            rectangles.append((x, y, x + generator.choice((1, 2, 3, 20)), y + generator.choice((1, 2, 9, 30))))
        offset = generator.choice((0.0, 0.5, -20_000.25)), generator.choice((0.0, -7.5, 1_000_000.0))
        yield rectangles, (*turns[index // 4 % 4], *offset)


def far_regions():
    """Regions that end at and beyond the 27-bit coordinates, upright, turned and moved there."""
    for end in (2**27 - 8, 2**27, 2**27 + 8):
        for x, y in ((end, 40), (40, end)):
            near, far = (x - 16, y - 16, x, y), (-x, -y, 16 - x, 16 - y)
            for rectangle in (near, far):
                yield [rectangle], None
                yield [rectangle], (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
                yield [rectangle], (0.0, 1.0, -1.0, 0.0, 0.0, 0.0)
        yield [(0, 0, 16, 16)], (0.0, 1.0, 1.0, 0.0, float(end - 16), 0.0)
        yield [(0, 0, 16, 16)], (0.0, 1.0, 1.0, 0.0, 0.0, float(-end))


def main():
    print(f"windows {sys.getwindowsversion()}", flush=True)
    with reference_surface(64, 64) as (gdi, dc, _):
        probe = Probe(gdi, dc)
        if "--far" in sys.argv:
            for rectangles, transform in far_clips():
                for way in FAR_WAYS:
                    probe.far(way, rectangles, transform)
            return
        for rectangles, transform in (*small_regions(), *far_regions()):
            probe.turned(rectangles, transform)
        for kind in KINDS:  # What is found at a height without surprises.
            probe.attempt(kind, 4000)
        for kind in KINDS:
            if not late():
                probe.limits(kind)
        print(f"done after {time.monotonic() - START:.0f} seconds", flush=True)


if __name__ == "__main__":
    main()
