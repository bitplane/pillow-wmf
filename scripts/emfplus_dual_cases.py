"""Drawings for probe-windows-emfplus-dual.py, a call or a few of a kind in each."""

import ctypes
from functools import partial

SIGNATURES = {
    "DrawPolygon": "pppi",
    "SetImageAttributesColorKeys": "piiuu",
    "StringFormatGetGenericTypographic": "p",
}
WORLD, PIXEL, POINT = 0, 2, 3
RED, GREEN, BLUE, BLACK, WHITE, GLASS = 0xFFFF0000, 0xFF00A000, 0xFF0000FF, 0xFF000000, 0xFFFFFFFF, 0x800000FF
STAR = (64.0, 8.0, 98.0, 112.0, 10.0, 48.0, 118.0, 48.0, 30.0, 112.0)
BEND = (12.0, 20.0, 100.0, 40.0, 30.0, 90.0)
CURVE = (10.5, 60.5, 30.5, 10.5, 60.5, 110.5, 90.5, 20.5)
CASES = {}


def floats(values):
    return (ctypes.c_float * len(values))(*values)


def colors(values):
    return (ctypes.c_uint32 * len(values))(*values)


def case(name, *variants):
    """Add a drawing, or one for each variant of its arguments."""

    def add(draw):
        for number, variant in enumerate(variants or ((),)):
            CASES[f"{name}-{number}" if variants else name] = partial(draw, **dict(variant))
        return draw

    return add


# Brushes and pens


def hatch(gp, style=8, front=RED, back=GREEN):
    return gp.make("CreateHatchBrush", style, front, back)


def linear(gp, first=RED, last=BLUE, line=(0.0, 0.0, 40.0, 0.0), wrap=0):
    return gp.make("CreateLineBrush", floats(line[:2]), floats(line[2:]), first, last, wrap)


def texture(gp, other=WHITE, wrap=0):
    return gp.make("CreateTexture", gp.bitmap(8, 8, lambda x, y: RED if (x ^ y) & 4 else other), wrap)


def radial(gp, middle=GREEN, edge=RED):
    path = gp.make("CreatePath", 0)
    gp("AddPathEllipse", path, 10.0, 10.0, 60.0, 40.0)
    brush = gp.make("CreatePathGradientFromPath", path)
    gp("SetPathGradientCenterColor", brush, middle)
    gp("SetPathGradientSurroundColorsWithCount", brush, colors((edge,)), ctypes.byref(ctypes.c_int(1)))
    return brush


BRUSHES = {
    "hatch": hatch,
    "hatch-glass": partial(hatch, back=GLASS),
    "hatch-clear": partial(hatch, back=0),
    "texture": texture,
    "texture-glass": partial(texture, other=GLASS),
    "linear": linear,
    "linear-upright": partial(linear, line=(0.0, 0.0, 0.0, 40.0)),
    "linear-slanted": partial(linear, line=(0.0, 0.0, 40.0, 30.0)),
    "linear-glass": partial(linear, last=GLASS),
    "radial": radial,
    "radial-glass": partial(radial, edge=GLASS),
}


def turned(gp, g):
    gp("RotateWorldTransform", g, 20.0, 0)


def shapes(gp, g, brush, which):
    if which == "rectangle":
        gp("FillRectangle", g, brush, 10.0, 12.0, 50.0, 30.0)
    elif which == "rectangles":
        gp("FillRectangleI", g, brush, 10, 12, 20, 30)
        gp("FillRectanglesI", g, brush, (ctypes.c_int32 * 8)(10, 50, 20, 30, 40, 60, 20, 30), 2)
    elif which == "fraction":
        gp("FillRectangle", g, brush, 10.5, 12.25, 50.5, 30.5)
    elif which == "ellipse":
        gp("FillEllipse", g, brush, 10.0, 12.0, 50.0, 30.0)
    elif which == "polygon":
        gp("FillPolygon", g, brush, floats(STAR), 5, 0)
    elif which == "region":
        gp("FillRegion", g, brush, gp.make("CreateRegionPath", gp.path(("line", STAR))))
    elif which == "turned":
        turned(gp, g)
        gp("FillRectangle", g, brush, 30.0, 12.0, 50.0, 30.0)
    elif which == "clipped":
        gp("SetClipRect", g, 20.0, 20.0, 30.0, 60.0, 0)
        gp("FillRectangle", g, brush, 10.0, 12.0, 50.0, 30.0)
        gp("SetClipPath", g, gp.path(("line", STAR)), 0)
        gp("FillRectangle", g, brush, 10.0, 12.0, 90.0, 80.0)
    elif which == "outside":
        gp("FillRectangle", g, brush, 100.0, 110.0, 50.0, 30.0)
        gp("FillRectangle", g, brush, 200.0, 210.0, 50.0, 30.0)


for name, make in BRUSHES.items():
    for which in (
        "rectangle",
        "rectangles",
        "fraction",
        "ellipse",
        "polygon",
        "region",
        "turned",
        "clipped",
        "outside",
    ):
        CASES[f"brush-{name}-{which}"] = lambda gp, g, make=make, which=which: shapes(gp, g, make(gp), which)
    CASES[f"pen-{name}"] = lambda gp, g, make=make: gp(
        "DrawLines", g, gp.make("CreatePen2", make(gp), 5.0, WORLD), floats(BEND), 3
    )
for color in (0x00FF0000, WHITE, BLACK, GLASS):
    for which in ("rectangle", "rectangles", "fraction", "ellipse", "region", "turned", "clipped", "outside"):
        CASES[f"solid-{color:08x}-{which}"] = lambda gp, g, color=color, which=which: shapes(
            gp, g, gp.solid(color), which
        )


@case("origin", *({"x": x, "y": y} for x, y in ((3, 5), (-1, 9))))
def origin(gp, g, x, y):
    gp("SetRenderingOrigin", g, x, y)
    gp("FillRectangleI", g, hatch(gp), 10, 12, 50, 30)


@case("brush-scaled")
def scaled_brushes(gp, g):
    gp("ScaleWorldTransform", g, 1.5, 1.5, 0)
    for number, name in enumerate(("hatch", "texture", "linear", "radial")):
        gp("FillRectangleI", g, BRUSHES[name](gp), 10, 5 + 20 * number, 50, 15)


@case("levels")
def levels(gp, g):
    """The pattern of every alpha, which GDI+ also shifts from one drawing to the next."""
    for alpha in range(256):
        gp("FillRectangleI", g, gp.solid(alpha << 24), 10, 10, 20, 20)


@case("shifts", *({"alpha": alpha} for alpha in (1, 2, 4, 32, 64)))
def shifts(gp, g, alpha):
    for _ in range(130):
        gp("FillRectangleI", g, gp.solid(alpha << 24), 10, 10, 20, 20)


def styled(gp, color=BLACK, width=6.0, unit=WORLD, join=0, caps=(0, 0, 0), dash=0, mode=0):
    pen = gp.pen(color, width, unit)
    gp("SetPenLineJoin", pen, join)
    gp("SetPenLineCap197819", pen, *caps)
    gp("SetPenDashStyle", pen, dash)
    gp("SetPenMode", pen, mode)
    return pen


@case(
    "joins",
    *({"join": join, "closed": closed} for closed in (False, True) for join in range(4)),
    {"join": 2, "caps": (2, 2, 0)},
    {"join": 2, "caps": (1, 1, 0)},
    {"join": 0, "caps": (1, 1, 0)},
    {"join": 0, "caps": (2, 2, 0)},
    {"join": 0, "caps": (2, 0, 0)},
    {"join": 0, "caps": (3, 3, 0)},
    {"join": 1, "width": 1.0},
    {"join": 2, "width": 1.0, "caps": (2, 2, 0)},
    {"join": 2, "width": 1.5, "caps": (2, 2, 0)},
    {"dash": 1, "width": 1.0},
    {"dash": 1, "width": 0.0},
    {"dash": 1, "join": 2, "caps": (2, 2, 2)},
    {"mode": 1, "closed": True},
    {"mode": 1, "closed": True, "width": 1.0},
    {"mode": 1, "closed": False},
)
def joins(gp, g, closed=False, **style):
    gp("DrawPolygon" if closed else "DrawLines", g, styled(gp, **style), floats(BEND), 3)


@case(
    "glass-pen",
    {"width": 6.0},
    {"width": 1.0},
    {"width": 0.0},
    {"width": 3.0, "dash": 1},
    {"width": 6.0, "mode": 1},
    {"width": 6.0, "color": 0x00FF0000},
    {"width": 6.0, "join": 2},
)
def glass_pens(gp, g, color=GLASS, **style):
    pen = styled(gp, color, **style)
    gp("DrawLines", g, pen, floats(BEND), 3)
    gp("DrawRectangles", g, pen, floats((60.0, 60.0, 40.0, 30.0)), 1)
    gp("DrawEllipse", g, pen, 50.5, 20.0, 30.0, 20.0)
    gp("DrawBeziers", g, pen, floats(CURVE), 4)


@case("pen-scaled", *({"scale": scale} for scale in ((2.0, 2.0), (2.0, 1.0), (0.1, 0.1), (-1.0, 1.0))))
def scaled_pens(gp, g, scale):
    gp("TranslateWorldTransform", g, 60.0, 0.0, 0)
    gp("ScaleWorldTransform", g, *scale, 0)
    for pen in (gp.pen(), gp.pen(GLASS), gp.pen(RED, 2.0, POINT), gp.pen(RED, 0.3), gp.pen(RED, 1.4), gp.pen(RED, 1.6)):
        gp("DrawLines", g, pen, floats((1.0, 2.0, 20.0, 30.0, 40.0, 10.0)), 3)


# Clearing and clipping


@case(
    "clear",
    *({"color": color} for color in (RED, GLASS, 0, 0x00FF0000, WHITE)),
    {"color": RED, "before": "turned"},
    {"color": RED, "before": "clipped"},
    {"color": GLASS, "before": "clipped"},
    {"color": RED, "before": "star"},
    {"color": RED, "before": "drawn"},
    {"color": GLASS, "before": "drawn"},
)
def clear(gp, g, color, before=None):
    if before == "turned":
        turned(gp, g)
    elif before == "clipped":
        gp("SetClipRect", g, 20.0, 20.0, 30.0, 60.0, 0)
    elif before == "star":
        gp("SetClipPath", g, gp.path(("line", STAR)), 0)
    elif before == "drawn":
        gp("FillRectangleI", g, gp.solid(GREEN), 30, 30, 50, 50)
    gp("GraphicsClear", g, color)
    gp("FillRectangleI", g, gp.solid(BLUE), 10, 10, 20, 20)


@case(
    "clip",
    {"rect": (20.4, 20.6, 30.3, 30.2)},
    {"rect": (200.0, 200.0, 10.0, 10.0)},
    {"rect": (20.0, 20.0, 0.0, 10.0)},
    {"rect": (-50.0, -50.0, 100.0, 100.0)},
    {"rect": (50.0, 50.0, 1000.0, 1000.0)},
    {"rect": (20.0, 20.0, 10.0, 10.0), "mode": 4},
    {"rect": (20.0, 20.0, 60.0, 60.0), "smooth": 4},
    {"star": 0},
    {"star": 4},
    {"star": 0, "smooth": 4},
    {"star": 0, "turn": True},
    {"rect": (20.0, 20.0, 60.0, 60.0), "turn": True},
)
def clipped(gp, g, rect=None, star=None, mode=0, smooth=0, turn=False):
    """Several drawings, small and big ones, of two colours, one of them transparent."""
    gp("SetSmoothingMode", g, smooth)
    if turn:
        turned(gp, g)
    if rect:
        gp("SetClipRect", g, *rect, mode)
    else:
        gp("SetClipPath", g, gp.path(("line", STAR)), star)
    gp("FillRectangleI", g, gp.solid(RED), 10, 10, 20, 20)
    gp("FillRectangleI", g, gp.solid(GLASS), 0, 0, 128, 128)
    gp("DrawLines", g, gp.pen(BLUE, 1.0), floats(BEND), 3)
    gp("FillEllipse", g, gp.solid(GREEN), -20.0, 30.0, 200.0, 60.0)


@case("far")
def far(gp, g):
    """Where sixteenths of a pixel no longer fit, and where whole pixels don't."""
    for x in (2046.0, 2050.0, 40000.0):
        gp("FillRectangle", g, gp.solid(RED), 0.0, 0.0, x, 5.0)
        gp("FillRectangle", g, gp.solid(GLASS), 0.0, 10.0, x, 5.0)
        gp("FillEllipse", g, gp.solid(RED), 0.0, 0.0, x, 50.0)
        gp("DrawLines", g, gp.pen(), floats((0.0, 0.0, x, 10.0)), 2)
        gp("DrawLines", g, gp.pen(GLASS), floats((0.0, 0.0, x, 10.0)), 2)


# Text

TEXT = "Dual files, AVo."


@case(
    "text",
    {},
    {"size": 9.5, "unit": POINT},
    {"size": 30.25},
    {"size": 7.0},
    {"style": 1},
    {"style": 2},
    {"style": 4},
    {"style": 8},
    {"color": GLASS},
    {"color": 0x00FF0000},
    {"color": WHITE},
    *({"hint": hint} for hint in range(1, 6)),
    {"scale": (2.0, 2.0)},
    {"scale": (1.5, 1.0)},
    {"scale": (-1.0, 1.0)},
    {"turn": 30.0},
    {"turn": 90.0},
    {"align": 1},
    {"align": 2},
    {"flags": 2},
    {"flags": 1},
    {"flags": 0x1000},
    {"box": (8.0, 20.0, 50.0, 60.0)},
    {"box": (8.0, 20.0, 40.0, 14.0)},
    {"box": (8.0, 20.0, 50.0, 20.0), "hint": 3},
    {"clip": (20.0, 20.0, 20.0, 10.0)},
    {"brush": "hatch"},
    {"brush": "linear"},
    {"brush": "texture"},
    {"string": "a\tb\u00e9\u20acz"},
    {"string": "two\nlines"},
    {"string": "&Keys &a", "flags": 0},
    {"at": (8.3, 20.7, 0.0, 0.0)},
    {"at": (8.3, 20.7, 0.0, 0.0), "hint": 4},
    {"smooth": 4},
    {"family": "Pillow WMF Kerning"},
    {"typographic": True},
    {"size": 300.0},
)
def string(
    gp,
    g,
    size=14.0,
    unit=PIXEL,
    style=0,
    color=BLACK,
    hint=None,
    scale=None,
    turn=None,
    align=0,
    flags=None,
    box=None,
    clip=None,
    brush=None,
    string=TEXT,
    at=(8.0, 20.0, 0.0, 0.0),
    smooth=0,
    family="Liberation Sans",
    typographic=False,
):
    gp("SetSmoothingMode", g, smooth)
    if hint is not None:
        gp("SetTextRenderingHint", g, hint)
    if turn or scale:
        gp("TranslateWorldTransform", g, 40.0, 10.0, 0)
    if turn:
        gp("RotateWorldTransform", g, turn, 0)
    if scale:
        gp("ScaleWorldTransform", g, *scale, 0)
    if clip:
        gp("SetClipRect", g, *clip, 0)
    font = gp.make("CreateFont", gp.make("CreateFontFamilyFromName", family, None), size, style, unit)
    layout = None
    if flags is not None or align:
        layout = gp.make("CreateStringFormat", flags or 0, 0)
        gp("SetStringFormatAlign", layout, align)
    if typographic:
        layout = gp.make("StringFormatGetGenericTypographic")
    ink = BRUSHES[brush](gp) if brush else gp.solid(color)
    gp("DrawString", g, string, -1, font, floats(box or at), layout, ink)


@case(
    "glyphs",
    {"options": 1},
    {"options": 5},
    {"options": 9},
    {"options": 0},
    {"options": 1, "steps": ((10.0, 40.0), (20.5, 40.0), (31.2, 40.0), (39.7, 40.0), (52.0, 40.0))},
    {"options": 1, "steps": ((10.0, 40.0), (20.0, 42.0), (30.0, 44.0), (40.0, 46.0), (50.0, 46.0))},
    {"options": 1, "steps": ((50.0, 40.0), (40.0, 40.0), (30.0, 40.0), (35.0, 40.0), (35.0, 40.0))},
    {"options": 1, "matrix": (1.0, 0.0, 0.0, 2.0, 0.0, 0.0)},
    {"options": 1, "matrix": (0.8, 0.6, -0.6, 0.8, 0.0, 0.0)},
    {"options": 1, "color": GLASS},
    {"options": 1, "hint": 3},
    {"options": 1, "hint": 4},
    {"options": 1, "turn": True},
    {"options": 3},
)
def glyphs(gp, g, options, steps=None, matrix=None, color=BLACK, hint=0, turn=False):
    gp("SetTextRenderingHint", g, hint)
    if turn:
        turned(gp, g)
    font = gp.make("CreateFont", gp.make("CreateFontFamilyFromName", "Liberation Sans", None), 14.0, 0, PIXEL)
    steps = steps or tuple((20.0 + 11 * number, 40.0) for number in range(5))
    characters = (ctypes.c_uint16 * 5)(*map(ord, "Drive"))
    places = floats([value for step in steps for value in step])
    shape = gp.matrix(*matrix) if matrix else None
    gp("DrawDriverString", g, characters, 5, font, gp.solid(color), places, options, shape)


@case("text-many")
def texts(gp, g):
    """Which fonts are kept from one text to the next."""
    family = gp.make("CreateFontFamilyFromName", "Liberation Sans", None)
    first, second = (gp.make("CreateFont", family, size, 0, PIXEL) for size in (12.0, 18.0))
    for number, (font, color) in enumerate(
        ((first, BLACK), (first, BLACK), (second, BLACK), (first, RED), (first, BLACK))
    ):
        gp(
            "DrawString",
            g,
            f"no. {number}",
            -1,
            font,
            floats((5.0, 5.0 + 20 * number, 0.0, 0.0)),
            None,
            gp.solid(color),
        )
        if number == 3:
            gp("FillRectangleI", g, gp.solid(GREEN), 60, 60, 10, 10)


# Images

FORMATS = {
    "1": (0x30101, lambda x, y: x >> 1 & 1),
    "4": (0x30402, lambda x, y: x ^ y),
    "8": (0x30803, lambda x, y: x * 16 + y),
    "555": (0x21005, lambda x, y: x << 11 | y << 1),
    "565": (0x21006, lambda x, y: x << 12 | y << 2),
    "24": (0x21808, lambda x, y: x << 20 | y << 12 | 128),
    "32": (0x22009, lambda x, y: x << 20 | y << 12 | 128),
    "argb": (0x26200A, lambda x, y: 0xFF000000 | x << 20 | y << 12 | 128),
    "glass": (0x26200A, lambda x, y: (x * 17) << 24 | 0xFF00),
    "holes": (0x26200A, lambda x, y: (0 if (x ^ y) & 4 else 0xFF000000) | x << 20 | 0x80),
    "pargb": (0xE200B, lambda x, y: 0xFF000000 | x << 20 | y << 12 | 128),
    "two": (0x26200A, lambda x, y: RED if x & 2 else BLUE),
    "few": (0x26200A, lambda x, y: 0xFF000000 | (x & 6) << 20 | y & 4),
    "many": (0x26200A, lambda x, y: 0xFF000000 | x << 19 | y << 12 | (x * y) & 255),
}


def picture(gp, kind, width=16, height=16):
    code, pixel = FORMATS[kind]
    bits = code >> 8 & 255
    stride = (width * bits + 31) // 32 * 4
    rows = []
    for y in range(height):
        row = 0
        if bits >= 8:
            for x in reversed(range(width)):
                row = row << bits | pixel(x, y)
            rows.append(row.to_bytes(stride, "little"))
        else:
            for x in range(width):
                row = row << bits | pixel(x, y)
            rows.append((row << stride * 8 - width * bits).to_bytes(stride, "big"))
    data = b"".join(rows)
    buffer = gp.keep(ctypes.create_string_buffer(data, len(data)))
    image = gp.make("CreateBitmapFromScan0", width, height, stride, code, buffer)
    if bits <= 8:
        palette = [0xFF000000 | index * (0xFFFFFF // ((1 << bits) - 1)) for index in range(1 << bits)]
        gp("SetImagePalette", image, colors((0, len(palette), *palette)))
    return image


def placed(gp, g, image, target, source=(0.0, 0.0, 16.0, 16.0), attributes=None):
    gp("DrawImageRectRect", g, image, *target, *source, PIXEL, attributes, None, None)


@case(
    "image",
    *({"kind": kind} for kind in FORMATS),
    *({"kind": kind, "target": (10.0, 12.0, 40.0, 30.0)} for kind in FORMATS),
    *({"kind": "many", "target": (10.0, 12.0, 40.0, 30.0), "interpolation": mode} for mode in range(1, 8)),
    {"kind": "many", "target": (10.0, 12.0, 8.0, 7.0)},
    {"kind": "many", "target": (10.0, 12.0, 8.0, 7.0), "interpolation": 5},
    {"kind": "many", "target": (10.5, 12.25, 16.0, 16.0)},
    {"kind": "many", "target": (10.0, 12.0, 40.5, 30.7)},
    {"kind": "many", "target": (60.0, 12.0, -40.0, 30.0)},
    {"kind": "many", "target": (10.0, 60.0, 40.0, -30.0)},
    {"kind": "many", "source": (4.0, 2.0, 16.0, 16.0)},
    {"kind": "many", "source": (4.0, 2.0, 8.0, 8.0)},
    {"kind": "many", "source": (-0.5, -0.5, 16.0, 16.0), "target": (10.0, 12.0, 40.0, 30.0)},
    {"kind": "many", "target": (-5.0, 12.0, 16.0, 16.0)},
    {"kind": "many", "target": (200.0, 12.0, 16.0, 16.0)},
    {"kind": "many", "target": (100.0, 100.0, 60.0, 60.0)},
    {"kind": "many", "turn": True},
    {"kind": "glass", "turn": True},
    {"kind": "many", "clip": (15.0, 15.0, 5.0, 5.0)},
    {"kind": "glass", "clip": (15.0, 15.0, 5.0, 5.0)},
    {"kind": "many", "target": (10.0, 12.0, 40.0, 30.0), "clip": (15.0, 15.0, 5.0, 5.0)},
    {"kind": "many", "key": True},
    {"kind": "24", "scale": 2.0},
    {"kind": "24", "scale": 6.0},
)
def image(
    gp,
    g,
    kind,
    target=(10.0, 12.0, 16.0, 16.0),
    interpolation=None,
    turn=False,
    clip=None,
    key=False,
    scale=None,
    **more,
):
    if interpolation is not None:
        gp("SetInterpolationMode", g, interpolation)
    if turn:
        turned(gp, g)
        gp("TranslateWorldTransform", g, 20.0, 0.0, 0)
    if scale:
        gp("ScaleWorldTransform", g, scale, scale, 0)
    if clip:
        gp("SetClipRect", g, *clip, 0)
    if key:
        more["attributes"] = gp.make("CreateImageAttributes")
        gp("SetImageAttributesColorKeys", more["attributes"], 0, 1, 0xFF000000, 0xFF404040)
    placed(gp, g, picture(gp, kind), target, **more)
