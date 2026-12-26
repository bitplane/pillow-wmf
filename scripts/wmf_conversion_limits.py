"""Cases for converting to WMF: figures and clips just below and above the numbers where records of 16 bits end.

``limits()`` gives (name, EMF bytes). Some clip by paths that the WMFs of GetWinMetaFileBits have as empty ones.
"""

import struct

from wmf_conversion_cases import RED, STOCK, TRANSFORMS, F, V, brush, emf, region

NONE = (0, 0, -1, -1)
SIZE = (128, 128)
BOX = (0, 0, *SIZE)
NULL_PEN = STOCK | 8
SHAPE = *brush(1, RED), F.SelectObject(NULL_PEN)
INTACT = F.Rectangle(100, 100, 120, 120)  # It tells that what follows a figure is still written.


def figure(*points, before=()):
    return emf(*SHAPE, F.SaveDC(), *before, V.Polygon(NONE, points), F.RestoreDC(-1), INTACT, box=BOX)


def around(*powers):
    """Numbers just below, at and above powers of two, of both signs."""
    for power in powers:
        for more in (-1, 0, 1):
            for sign in (1, -1):
                yield f"{sign:+}"[0] + f"2^{power}{f'{more:+}' if more else ''}", sign * ((1 << power) + more)


def figures():
    for name, far in around(14, 15, 16, 26, 27, 28):
        yield f"point-x{name}", figure((10, 10), (far, 10), (10, 60))
        yield f"point-y{name}", figure((10, 10), (60, 10), (10, far))
        # A small one that far away.
        yield f"place-x{name}", figure((far, 10), (far - 5, 10), (far, 60))
    for power in (12, 13, 14, 15, 16, 20, 26, 27, 28):
        for sign in (1.0, -1.0):
            scale = sign * 2.0**power
            for way, matrix in {
                "along": (scale, 0.0, 0.0, 1.0),
                "across": (1.5, scale, 0.0, 1.0),
                "down": (1.0, 0.0, 0.0, scale),
            }.items():
                # Triangles of 1 and of 4 units have the same scale, but not the same size.
                for size in (1, 4):
                    world = F.SetWorldTransform(*matrix, 8.0, 0.0)
                    yield (
                        f"world-{way}{sign * power:+.0f}-size-{size}",
                        figure((0, 0), (size, 0), (0, size), before=(world,)),
                    )
    for power in (10, 13, 14, 15, 16, 20):
        for size in (1, 4):
            page = F.SetMapMode(8), F.SetWindowExtEx(1, 1), F.SetViewportExtEx(1 << power, 1)
            yield f"page-{power}-size-{size}", figure((0, 0), (size, 0), (0, 7 * size), before=page)


def clips():
    drawing = F.Rectangle(0, 0, 100, 100)
    for name, far in around(15, 16, 26, 27):
        for place, edge in enumerate(("left", "top", "right", "bottom")):
            if (far < 0) != (place < 2):  # The others make an empty clip, of which one each is enough.
                continue
            box = [10, 20, 60, 70]
            box[place] = far
            yield f"clip-box-{edge}{name}", emf(*SHAPE, F.IntersectClipRect(*box), drawing, box=BOX)
            one = V.ExtSelectClipRgn(5, region(tuple(box)))
            yield f"clip-region-{edge}{name}", emf(*SHAPE, one, drawing, box=BOX)
            yield f"clip-within-{edge}{name}", nested(one, *SHAPE, drawing)
            yield (
                f"clip-turned-{edge}{name}",
                nested(one, *SHAPE, drawing, before=(F.SetWorldTransform(*TRANSFORMS["turn"]),)),
            )
            two = V.ExtSelectClipRgn(5, region((5, 5, 15, 15), tuple(box)))
            yield f"clip-regions-{edge}{name}", emf(*SHAPE, two, drawing, box=BOX)
        yield f"clip-far{name}", emf(*SHAPE, F.IntersectClipRect(far, 20, far + 50, 70), drawing, box=BOX)


def nested(*records, before=()):
    """An EMF with another one in a comment."""
    inner = emf(*records, box=BOX)
    comment = b"GDIC" + struct.pack("<I4iI", 0x40000004, *BOX, 1)
    comment += struct.pack("<IIII", 0x464D4520, 0x10000, len(inner), len(comment) + 16) + inner
    return emf(F.SaveDC(), *before, V.Comment(comment), F.RestoreDC(-1), INTACT, box=BOX)


def path_clips():
    """A clip by a path, with each part of the drawing where Windows has an empty one alone and together."""
    corners = (100, 34), (126, 63), (98, 62)
    plain = (V.Polygon16(NONE, corners),)
    fine = (
        F.ModifyWorldTransform(0.0625, 0.0, 0.0, 0.0625, 0.0, 0.0, 2),
        V.Polygon16(NONE, tuple((16 * x, 16 * y) for x, y in corners)),
        F.ModifyWorldTransform(16.0, 0.0, 0.0, 16.0, 0.0, 0.0, 2),
    )
    box = F.IntersectClipRect(66, 34, 70, 38)
    reset = V.ExtSelectClipRgn(5, b"")
    for shape, records in {"plain": plain, "fine": fine}.items():
        for offset, placed in {"": (), "-moved": (F.SetWindowOrgEx(-8, -4),)}.items():
            for before, first in {
                "alone": (),
                "after-box": (box,),
                "after-reset": (box, reset),
                "after-saved-reset": (box, F.SaveDC(), reset, F.SaveDC()),
                "after-two-resets": (box, reset, F.SaveDC(), reset, F.SaveDC()),
            }.items():
                for mode in (1, 5):
                    yield (
                        f"path-{shape}{offset}-{before}-{mode}",
                        emf(
                            *SHAPE,
                            *placed,
                            *first,
                            F.BeginPath(),
                            *records,
                            F.EndPath(),
                            F.SelectClipPath(mode),
                            F.Rectangle(90, 20, 128, 70),
                            box=BOX,
                        ),
                    )


def limits():
    yield from figures()
    yield from clips()
    yield from path_clips()
