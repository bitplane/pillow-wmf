"""EMF+ fixtures that GDI+ draws as version 2, for what it draws otherwise than as version 1.

That is the edges of images under smoothing, and the frame of a WMF without
placeable bounds. Their names start with ``emfplus-version2-``, which selects
the version in reference_cases.py.
"""

from dataclasses import replace
from math import cos, radians, sin

from emfplus_effect_fixtures import matrix
from emfplus_image_fixtures import NESTED, NO_OBJECT, Mode, Sheet, embedded, placeable_wmf, sixteen_colors, squares_emf
from emfplus_wmf_fixtures import BLUE, RED, Drawing, scene

from pillow_wmf.emfplus import Points
from pillow_wmf.emfplus.constants import (
    CombineMode,
    CompositingMode,
    CompositingQuality,
    MetafileType,
    PixelOffsetMode,
    UnitType,
)
from pillow_wmf.emfplus.constants import SmoothingMode as Smoothing
from pillow_wmf.emfplus.drawing import DrawImagePoints
from pillow_wmf.emfplus.fixed import (
    ResetClip,
    ResetWorldTransform,
    SetAntiAliasMode,
    SetClipRect,
    SetCompositingMode,
    SetCompositingQuality,
    SetWorldTransform,
)
from pillow_wmf.emfplus.images import MetafileImage
from pillow_wmf.emfplus.system import SerializableObject

SMALL, LARGE = (0, 0, 9, 8), (0, 0, 90, 80)
# Image, source and destination. They are a pixel apart, also with their edges.
CELLS = (
    ("small", SMALL, (2, 2, 36, 36)),
    ("small", SMALL, (44.3, 2.6, 34.4, 33.7)),
    ("large", LARGE, (86, 2, 38, 30)),
    ("large", LARGE, (2.4, 44.7, 34.3, 26.5)),
    ("small", SMALL, ((52.3, 43.1), (82.4, 51.6), (44.2, 73.8))),
    ("large", LARGE, ((96.3, 41.1), (124.4, 53.6), (87.2, 70.8))),
    ("small", SMALL, (3, 78, 9, 8)),
    ("small", SMALL, (16.5, 78.25, 9, 8)),
    ("large", (7.5, 3.25, 21, 18.5), (3.5, 91.25, 34.25, 32.5)),
    ("small", SMALL, ((78.6, 84.3), (46.2, 84.3), (78.6, 122.8))),
    ("large", LARGE, ((90.2, 80.4), (122.7, 84.6), (99.8, 120.3))),
)
# Red at half, and green and blue exchanged.
HALF_RED = matrix((0.5, 0, 0, 0, 0), (0, 0, 1, 0, 0), (0, 0.8, 0, 0, 0), (0, 0, 0, 1, 0), (0, 0, 0, 0, 1))


def color(x, y, width, _):
    """One of sixteen colours, a third of them translucent: single pixels in a small image, and blocks in a large one."""
    index = (3 * x + 5 * y if width < 10 else x // 7 + 3 * (y // 5) ^ x & 1) % 16
    alpha = (255, 255, 128, 255, 255, 37)[index % 6]
    return 255 * (index & 1), 85 * (index >> 1 & 3), 28 * index % 256, alpha


def opaque(*place):
    return (*color(*place)[:3], 255)


def smooth(mode=Smoothing.ANTI_ALIAS_8X4):
    return SetAntiAliasMode(anti_alias=mode != Smoothing.NONE, mode=mode)


def images(sheet, color):
    return {name: sheet.define(sixteen_colors(*size, color)) for name, size in (("small", (9, 8)), ("large", (90, 80)))}


def cells(mode, *states, color=color, offset=PixelOffsetMode.DEFAULT, smoothing=Smoothing.ANTI_ALIAS_8X4):
    """Images made larger and smaller, on whole pixels and between them, turned, mirrored, sheared and in part."""
    sheet = Sheet()
    defined = images(sheet, color)
    sheet.mode(mode, offset)
    sheet.writer.add(smooth(smoothing), *states)
    for image, source, place in CELLS:
        sheet.image(defined[image], source, place)
    return sheet.finished()


def states():
    """Under a world transform, with an effect, and with smoothing off and on again."""
    sheet = Sheet()
    defined = images(sheet, color)
    add = sheet.writer.add
    turn = radians(14)
    for column, mode in enumerate((Mode.BILINEAR, Mode.HIGH_QUALITY_BICUBIC)):
        left = 64 * column
        sheet.mode(mode)
        add(smooth(), SetWorldTransform((cos(turn), sin(turn), -sin(turn), cos(turn), left + 14.0, 1.0)))
        sheet.image(defined["small"], SMALL, (0.3, 0.4, 40.5, 28.2))
        add(ResetWorldTransform())
        add(SerializableObject.create(HALF_RED))
        points = Points.floats(((left + 6.4, 47.3), (left + 58.7, 47.3), (left + 6.4, 74.6)))
        source = tuple(map(float, LARGE))
        add(DrawImagePoints(NO_OBJECT, UnitType.PIXEL, source, points, image=defined["large"], effect=True))
        for row, smoothing in enumerate((Smoothing.NONE, Smoothing.HIGH_QUALITY)):
            add(smooth(smoothing))
            y = 80.0 + 24 * row
            sheet.image(defined["small"], SMALL, ((left + 8.3, y), (left + 57.6, y + 4.4), (left + 5.5, y + 16.7)))
    return sheet.finished()


def clips():
    """Clips that leave some rows only the partly covered pixels at an edge."""
    sheet = Sheet()
    defined = images(sheet, color)
    add = sheet.writer.add
    add(smooth())
    for row, mode in enumerate((Mode.BILINEAR, Mode.HIGH_QUALITY_BILINEAR, Mode.HIGH_QUALITY_BICUBIC)):
        sheet.mode(mode)
        for column, (image, source) in enumerate((("small", SMALL), ("large", LARGE))):
            x, y = 64 * column, 42 * row
            combine = CombineMode.REPLACE
            for box in (
                (x + 4, y, 30, 6),
                (x + 4, y + 6, 1, 6),
                (x + 4, y + 12, 1, 6),
                (x + 12, y + 12, 9, 6),
                (x + 4, y + 18, 40, 5),
                (x + 40, y + 23, 20, 5),
                (x + 4, y + 28, 1, 14),
                (x + 6, y + 28, 1, 14),
                (x + 8, y + 28, 50, 9),
            ):
                add(SetClipRect(tuple(map(float, box)), combine=combine))
                combine = CombineMode.UNION
            sheet.image(defined[image], source, (x + 4.4, y + 2.3, 50.3, 37.2))
            add(ResetClip())
    return sheet.finished()


def metafiles():
    """Metafiles that GDI+ draws through a bitmap, mirrored and turned, and bare WMFs, which it does not draw."""
    sheet = Sheet()
    squares, placeable = (
        sheet.define(embedded(squares_emf())),
        sheet.define(embedded(placeable_wmf((10, 10, 140, 120)))),
    )
    bare = sheet.define(MetafileImage(MetafileType.WMF, window().to_bytes()))
    sheet.writer.add(smooth())
    for row, mode in enumerate((Mode.BICUBIC, Mode.HIGH_QUALITY_BILINEAR, Mode.HIGH_QUALITY_BICUBIC)):
        y = 32 * row
        sheet.mode(mode)
        whole = (0, 0, *NESTED)
        sheet.image(squares, whole, ((28.4, y + 3.3), (3.6, y + 3.3), (28.4, y + 27.7)))
        sheet.image(squares, whole, ((34.7, y + 27.2), (60.2, y + 27.2), (34.7, y + 3.8)))
        whole = (10, 10, 130, 110)
        sheet.image(placeable, whole, ((66.7, y + 27.2), (92.2, y + 27.2), (66.7, y + 3.8)))
        sheet.image(placeable, whole, ((102.3, y + 2.6), (124.4, y + 9.1), (96.9, y + 21.7)))
    sheet.image(bare, (10, 15, 150, 128), (3.3, 98.5, 26.0, 27.0))
    sheet.image(bare, (0, 0, 1, 1), (35.3, 98.5, 26.0, 27.0), unit=UnitType.INCH)
    return sheet.finished()


def window(origin=(10, 15), extent=(150, 128)):
    dc = Drawing()
    dc.set_map_mode(8)
    dc.set_window_origin(*origin)
    dc.set_window_extent(*extent)
    scene(dc)
    return dc


def windows():
    """Two windows before the drawing, of which the second counts, and one after it.

    A record with another function word sets the extent as well, but not the frame.
    """
    dc = Drawing()
    dc.set_map_mode(8)
    dc.set_window_extent(60, 40)
    dc.set_window_origin(12, 8)
    dc.set_window_extent(140, 120)
    dc.set_window_extent(160, 150)
    dc.records[-1] = replace(dc.records[-1], wire_function=0x050C)
    scene(dc)
    dc.set_window_origin(-20, -30)
    dc.set_window_extent(100, 200)
    dc.brush(BLUE)
    dc.rectangle(40, 60, 70, 90)
    return dc


def late_window():
    """A window whose extent comes after the first shape, with an origin before it and another one after."""
    dc = Drawing()
    dc.set_map_mode(8)
    dc.set_window_origin(4, 7)
    dc.brush(RED)
    dc.rectangle(30, 30, 45, 50)
    dc.set_window_origin(10, 15)
    dc.set_window_extent(150, 128)
    scene(dc)
    return dc


def emf_cases():
    half, best = PixelOffsetMode.HALF, Smoothing.ANTI_ALIAS_8X8
    yield "emfplus-version2-images-nearest", cells(Mode.NEAREST_NEIGHBOR)
    yield "emfplus-version2-images-bilinear", cells(Mode.BILINEAR)
    yield "emfplus-version2-images-bicubic", cells(Mode.BICUBIC, color=opaque, smoothing=best)
    yield "emfplus-version2-images-high-quality-bilinear", cells(Mode.HIGH_QUALITY_BILINEAR, offset=half)
    yield "emfplus-version2-images-high-quality-bicubic", cells(Mode.HIGH_QUALITY_BICUBIC, smoothing=best)
    copy = SetCompositingMode(mode=CompositingMode.SOURCE_COPY)
    gamma = SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED)
    yield "emfplus-version2-images-copied", cells(Mode.BILINEAR, copy)
    yield "emfplus-version2-images-gamma", cells(Mode.HIGH_QUALITY_BILINEAR, gamma)
    yield "emfplus-version2-images-states", states()
    yield "emfplus-version2-images-clips", clips()
    yield "emfplus-version2-images-metafiles", metafiles()


def wmf_cases():
    yield "emfplus-version2-wmf-window", window()
    yield "emfplus-version2-wmf-windows", windows()
    yield "emfplus-version2-wmf-late-window", late_window()
