"""EMF+ record types, enumerations and flags, MS-EMFPLUS 2.1.

GDI+ differs from the published values where a comment says so.
"""

from enum import IntEnum, IntFlag
from uuid import UUID

from ..numeric import float32

VERSION_SIGNATURE = 0xDBC01000  # The upper 20 bits of every graphics version, 2.2.2.19
VERSION_1 = VERSION_SIGNATURE | 1
VERSION_1_1 = VERSION_SIGNATURE | 2


class RecordType(IntEnum):
    """MS-EMFPLUS 2.1.1.1."""

    HEADER = 0x4001
    ENDOFFILE = 0x4002
    COMMENT = 0x4003
    GETDC = 0x4004
    MULTIFORMATSTART = 0x4005
    MULTIFORMATSECTION = 0x4006
    MULTIFORMATEND = 0x4007
    OBJECT = 0x4008
    CLEAR = 0x4009
    FILLRECTS = 0x400A
    DRAWRECTS = 0x400B
    FILLPOLYGON = 0x400C
    DRAWLINES = 0x400D
    FILLELLIPSE = 0x400E
    DRAWELLIPSE = 0x400F
    FILLPIE = 0x4010
    DRAWPIE = 0x4011
    DRAWARC = 0x4012
    FILLREGION = 0x4013
    FILLPATH = 0x4014
    DRAWPATH = 0x4015
    FILLCLOSEDCURVE = 0x4016
    DRAWCLOSEDCURVE = 0x4017
    DRAWCURVE = 0x4018
    DRAWBEZIERS = 0x4019
    DRAWIMAGE = 0x401A
    DRAWIMAGEPOINTS = 0x401B
    DRAWSTRING = 0x401C
    SETRENDERINGORIGIN = 0x401D
    SETANTIALIASMODE = 0x401E
    SETTEXTRENDERINGHINT = 0x401F
    SETTEXTCONTRAST = 0x4020
    SETINTERPOLATIONMODE = 0x4021
    SETPIXELOFFSETMODE = 0x4022
    SETCOMPOSITINGMODE = 0x4023
    SETCOMPOSITINGQUALITY = 0x4024
    SAVE = 0x4025
    RESTORE = 0x4026
    BEGINCONTAINER = 0x4027
    BEGINCONTAINERNOPARAMS = 0x4028
    ENDCONTAINER = 0x4029
    SETWORLDTRANSFORM = 0x402A
    RESETWORLDTRANSFORM = 0x402B
    MULTIPLYWORLDTRANSFORM = 0x402C
    TRANSLATEWORLDTRANSFORM = 0x402D
    SCALEWORLDTRANSFORM = 0x402E
    ROTATEWORLDTRANSFORM = 0x402F
    SETPAGETRANSFORM = 0x4030
    RESETCLIP = 0x4031
    SETCLIPRECT = 0x4032
    SETCLIPPATH = 0x4033
    SETCLIPREGION = 0x4034
    OFFSETCLIP = 0x4035
    DRAWDRIVERSTRING = 0x4036
    STROKEFILLPATH = 0x4037
    SERIALIZABLEOBJECT = 0x4038
    SETTSGRAPHICS = 0x4039
    SETTSCLIP = 0x403A


class ObjectType(IntEnum):
    """MS-EMFPLUS 2.1.1.21."""

    INVALID = 0
    BRUSH = 1
    PEN = 2
    PATH = 3
    REGION = 4
    IMAGE = 5
    FONT = 6
    STRING_FORMAT = 7
    IMAGE_ATTRIBUTES = 8
    CUSTOM_LINE_CAP = 9


class BrushType(IntEnum):
    """MS-EMFPLUS 2.1.1.3."""

    SOLID_COLOR = 0
    HATCH_FILL = 1
    TEXTURE_FILL = 2
    PATH_GRADIENT = 3
    LINEAR_GRADIENT = 4


class CombineMode(IntEnum):
    """MS-EMFPLUS 2.1.1.4."""

    REPLACE = 0
    INTERSECT = 1
    UNION = 2
    XOR = 3
    EXCLUDE = 4
    COMPLEMENT = 5


class CompositingMode(IntEnum):
    """MS-EMFPLUS 2.1.1.5."""

    SOURCE_OVER = 0
    SOURCE_COPY = 1


class CompositingQuality(IntEnum):
    """MS-EMFPLUS 2.1.1.6, which publishes every value one too high.

    GDI+ writes and reads the values of its API, and blends with gamma
    correction for ``HIGH_QUALITY`` and ``GAMMA_CORRECTED``.
    """

    DEFAULT = 0
    HIGH_SPEED = 1
    HIGH_QUALITY = 2
    GAMMA_CORRECTED = 3
    ASSUME_LINEAR = 4


class CurveAdjustment(IntEnum):
    """MS-EMFPLUS 2.1.1.7."""

    EXPOSURE = 0
    DENSITY = 1
    CONTRAST = 2
    HIGHLIGHT = 3
    SHADOW = 4
    MIDTONE = 5
    WHITE_SATURATION = 6
    BLACK_SATURATION = 7


class CurveChannel(IntEnum):
    """MS-EMFPLUS 2.1.1.8."""

    ALL = 0
    RED = 1
    GREEN = 2
    BLUE = 3


class CustomLineCapType(IntEnum):
    """MS-EMFPLUS 2.1.1.9."""

    DEFAULT = 0
    ADJUSTABLE_ARROW = 1


class DashCap(IntEnum):
    """MS-EMFPLUS 2.1.1.10."""

    FLAT = 0
    ROUND = 2
    TRIANGLE = 3


class FilterType(IntEnum):
    """MS-EMFPLUS 2.1.1.11."""

    NONE = 0
    POINT = 1
    LINEAR = 2
    TRIANGLE = 3
    BOX = 4
    PYRAMIDAL_QUAD = 6
    GAUSSIAN_QUAD = 7


class HatchStyle(IntEnum):
    """MS-EMFPLUS 2.1.1.13."""

    HORIZONTAL = 0
    VERTICAL = 1
    FORWARD_DIAGONAL = 2
    BACKWARD_DIAGONAL = 3
    LARGE_GRID = 4
    DIAGONAL_CROSS = 5
    PERCENT_05 = 6
    PERCENT_10 = 7
    PERCENT_20 = 8
    PERCENT_25 = 9
    PERCENT_30 = 10
    PERCENT_40 = 11
    PERCENT_50 = 12
    PERCENT_60 = 13
    PERCENT_70 = 14
    PERCENT_75 = 15
    PERCENT_80 = 16
    PERCENT_90 = 17
    LIGHT_DOWNWARD_DIAGONAL = 18
    LIGHT_UPWARD_DIAGONAL = 19
    DARK_DOWNWARD_DIAGONAL = 20
    DARK_UPWARD_DIAGONAL = 21
    WIDE_DOWNWARD_DIAGONAL = 22
    WIDE_UPWARD_DIAGONAL = 23
    LIGHT_VERTICAL = 24
    LIGHT_HORIZONTAL = 25
    NARROW_VERTICAL = 26
    NARROW_HORIZONTAL = 27
    DARK_VERTICAL = 28
    DARK_HORIZONTAL = 29
    DASHED_DOWNWARD_DIAGONAL = 30
    DASHED_UPWARD_DIAGONAL = 31
    DASHED_HORIZONTAL = 32
    DASHED_VERTICAL = 33
    SMALL_CONFETTI = 34
    LARGE_CONFETTI = 35
    ZIG_ZAG = 36
    WAVE = 37
    DIAGONAL_BRICK = 38
    HORIZONTAL_BRICK = 39
    WEAVE = 40
    PLAID = 41
    DIVOT = 42
    DOTTED_GRID = 43
    DOTTED_DIAMOND = 44
    SHINGLE = 45
    TRELLIS = 46
    SPHERE = 47
    SMALL_GRID = 48
    SMALL_CHECKER_BOARD = 49
    LARGE_CHECKER_BOARD = 50
    OUTLINED_DIAMOND = 51
    SOLID_DIAMOND = 52


class HotkeyPrefix(IntEnum):
    """MS-EMFPLUS 2.1.1.14."""

    NONE = 0
    SHOW = 1
    HIDE = 2


class ImageType(IntEnum):
    """MS-EMFPLUS 2.1.1.15."""

    UNKNOWN = 0
    BITMAP = 1
    METAFILE = 2


class BitmapType(IntEnum):
    """MS-EMFPLUS 2.1.1.2."""

    PIXEL = 0
    COMPRESSED = 1


class InterpolationMode(IntEnum):
    """MS-EMFPLUS 2.1.1.16."""

    DEFAULT = 0
    LOW_QUALITY = 1
    HIGH_QUALITY = 2
    BILINEAR = 3
    BICUBIC = 4
    NEAREST_NEIGHBOR = 5
    HIGH_QUALITY_BILINEAR = 6
    HIGH_QUALITY_BICUBIC = 7


class LineCap(IntEnum):
    """MS-EMFPLUS 2.1.1.17."""

    FLAT = 0x00
    SQUARE = 0x01
    ROUND = 0x02
    TRIANGLE = 0x03
    NO_ANCHOR = 0x10
    SQUARE_ANCHOR = 0x11
    ROUND_ANCHOR = 0x12
    DIAMOND_ANCHOR = 0x13
    ARROW_ANCHOR = 0x14
    ANCHOR_MASK = 0xF0
    CUSTOM = 0xFF


class LineJoin(IntEnum):
    """MS-EMFPLUS 2.1.1.18."""

    MITER = 0
    BEVEL = 1
    ROUND = 2
    MITER_CLIPPED = 3


class LineStyle(IntEnum):
    """MS-EMFPLUS 2.1.1.19."""

    SOLID = 0
    DASH = 1
    DOT = 2
    DASH_DOT = 3
    DASH_DOT_DOT = 4
    CUSTOM = 5


class MetafileType(IntEnum):
    """MS-EMFPLUS 2.1.1.20."""

    WMF = 1
    WMF_PLACEABLE = 2
    EMF = 3
    EMF_PLUS_ONLY = 4
    EMF_PLUS_DUAL = 5


class PathPointType(IntEnum):
    """MS-EMFPLUS 2.1.1.22: the low three bits of a path point's type byte."""

    START = 0
    LINE = 1
    BEZIER = 3


class PenAlignment(IntEnum):
    """MS-EMFPLUS 2.1.1.23."""

    CENTER = 0
    INSET = 1
    LEFT = 2
    OUTSET = 3
    RIGHT = 4


class PixelFormat(IntEnum):
    """MS-EMFPLUS 2.1.1.24. The low bytes index GDI+'s table and give the bits per pixel."""

    UNDEFINED = 0x00000000
    INDEXED_1BPP = 0x00030101
    INDEXED_4BPP = 0x00030402
    INDEXED_8BPP = 0x00030803
    GRAYSCALE_16BPP = 0x00101004
    RGB555_16BPP = 0x00021005
    RGB565_16BPP = 0x00021006
    ARGB1555_16BPP = 0x00061007
    RGB_24BPP = 0x00021808
    RGB_32BPP = 0x00022009
    ARGB_32BPP = 0x0026200A
    PARGB_32BPP = 0x000E200B
    RGB_48BPP = 0x0010300C
    ARGB_64BPP = 0x0034400D
    PARGB_64BPP = 0x001C400E  # Published as 0x001A400E, which GDI+ rejects.
    CMYK_32BPP = 0x0000200F  # Known to GDI+, not published.


class PixelOffsetMode(IntEnum):
    """MS-EMFPLUS 2.1.1.25."""

    DEFAULT = 0
    HIGH_SPEED = 1
    HIGH_QUALITY = 2
    NONE = 3
    HALF = 4


class RegionNodeType(IntEnum):
    """MS-EMFPLUS 2.1.1.26. Types without ``REGION_LEAF`` combine the next two nodes."""

    AND = 0x00000001
    OR = 0x00000002
    XOR = 0x00000003
    EXCLUDE = 0x00000004
    COMPLEMENT = 0x00000005
    RECT = 0x10000000
    PATH = 0x10000001
    EMPTY = 0x10000002
    INFINITE = 0x10000003


class SmoothingMode(IntEnum):
    """MS-EMFPLUS 2.1.1.27."""

    DEFAULT = 0
    HIGH_SPEED = 1
    HIGH_QUALITY = 2
    NONE = 3
    ANTI_ALIAS_8X4 = 4
    ANTI_ALIAS_8X8 = 5


class StringAlignment(IntEnum):
    """MS-EMFPLUS 2.1.1.28."""

    NEAR = 0
    CENTER = 1
    FAR = 2


class DigitSubstitution(IntEnum):
    """MS-EMFPLUS 2.1.1.29."""

    USER = 0
    NONE = 1
    NATIONAL = 2
    TRADITIONAL = 3


class StringTrimming(IntEnum):
    """MS-EMFPLUS 2.1.1.30."""

    NONE = 0
    CHARACTER = 1
    WORD = 2
    ELLIPSIS_CHARACTER = 3
    ELLIPSIS_WORD = 4
    ELLIPSIS_PATH = 5


class TextRenderingHint(IntEnum):
    """MS-EMFPLUS 2.1.1.31."""

    SYSTEM_DEFAULT = 0
    SINGLE_BIT_PER_PIXEL_GRID_FIT = 1
    SINGLE_BIT_PER_PIXEL = 2
    ANTIALIAS_GRID_FIT = 3
    ANTIALIAS = 4
    CLEAR_TYPE_GRID_FIT = 5


class UnitType(IntEnum):
    """MS-EMFPLUS 2.1.1.32."""

    WORLD = 0
    DISPLAY = 1
    PIXEL = 2
    POINT = 3
    INCH = 4
    DOCUMENT = 5
    MILLIMETER = 6


PER_INCH = {UnitType.POINT: 72.0, UnitType.INCH: 1.0, UnitType.DOCUMENT: 300.0, UnitType.MILLIMETER: float32(25.4)}


class WrapMode(IntEnum):
    """MS-EMFPLUS 2.1.1.33."""

    TILE = 0
    TILE_FLIP_X = 1
    TILE_FLIP_Y = 2
    TILE_FLIP_XY = 3
    CLAMP = 4


REGION_LEAF = 0x10000000


class PointFlag(IntFlag):
    """The bits of a record's or path's flags that say how its points are stored."""

    INTEGER = 0x4000
    RELATIVE = 0x0800  # Takes precedence over INTEGER.


class PathFlag(IntFlag):
    """Path flags besides the point bits, 2.2.1.6.

    GDI+ gives the run-length types a bit of their own, where the
    specification ties them to relative points, and keeps the fill mode in a
    bit the specification leaves out.
    """

    RUN_LENGTH_TYPES = 0x1000
    WINDING = 0x2000


class PathPointFlag(IntFlag):
    """MS-EMFPLUS 2.1.2.6, as bits of the whole type byte."""

    DASH_MODE = 0x10
    MARKER = 0x20
    CLOSE = 0x80


class BrushFlag(IntFlag):
    """MS-EMFPLUS 2.1.2.1."""

    PATH = 0x001
    TRANSFORM = 0x002
    PRESET_COLORS = 0x004
    BLEND_FACTORS_H = 0x008
    BLEND_FACTORS_V = 0x010
    FOCUS_SCALES = 0x040
    GAMMA_CORRECTED = 0x080
    DO_NOT_TRANSFORM = 0x100


class PenFlag(IntFlag):
    """MS-EMFPLUS 2.1.2.7."""

    TRANSFORM = 0x0001
    START_CAP = 0x0002
    END_CAP = 0x0004
    JOIN = 0x0008
    MITER_LIMIT = 0x0010
    LINE_STYLE = 0x0020
    DASH_CAP = 0x0040
    DASH_OFFSET = 0x0080
    DASH_PATTERN = 0x0100
    ALIGNMENT = 0x0200
    COMPOUND = 0x0400
    CUSTOM_START_CAP = 0x0800
    CUSTOM_END_CAP = 0x1000


class CustomLineCapFlag(IntFlag):
    """MS-EMFPLUS 2.1.2.2."""

    FILL_PATH = 1
    LINE_PATH = 2


class DriverStringOption(IntFlag):
    """MS-EMFPLUS 2.1.2.3."""

    CMAP_LOOKUP = 1
    VERTICAL = 2
    REALIZED_ADVANCE = 4
    LIMIT_SUBPIXEL = 8


class FontStyle(IntFlag):
    """MS-EMFPLUS 2.1.2.4."""

    BOLD = 1
    ITALIC = 2
    UNDERLINE = 4
    STRIKEOUT = 8


class PaletteStyle(IntFlag):
    """MS-EMFPLUS 2.1.2.5."""

    HAS_ALPHA = 1
    GRAY_SCALE = 2
    HALFTONE = 4


class StringFormatFlag(IntFlag):
    """MS-EMFPLUS 2.1.2.8."""

    DIRECTION_RIGHT_TO_LEFT = 0x00000001
    DIRECTION_VERTICAL = 0x00000002
    NO_FIT_BLACK_BOX = 0x00000004
    DISPLAY_FORMAT_CONTROL = 0x00000020
    NO_FONT_FALLBACK = 0x00000400
    MEASURE_TRAILING_SPACES = 0x00000800
    NO_WRAP = 0x00001000
    LINE_LIMIT = 0x00002000
    NO_CLIP = 0x00004000
    BYPASS_GDI = 0x80000000


BLUR_EFFECT = UUID("633c80a4-1843-482b-9ef2-be2834c5fdd4")
SHARPEN_EFFECT = UUID("63cbf3ee-c526-402c-8f71-62c540bf5142")
COLOR_MATRIX_EFFECT = UUID("718f2615-7933-40e3-a511-5f68fe14dd74")
COLOR_LOOKUP_TABLE_EFFECT = UUID("a7ce72a9-0f7f-40d7-b3cc-d0c02d5c3212")
BRIGHTNESS_CONTRAST_EFFECT = UUID("d3a1dbe1-8ec4-4c17-9f4c-ea97ad1c343d")
HUE_SATURATION_LIGHTNESS_EFFECT = UUID("8b2dd6c3-eb07-4d87-a5f0-7108e26a9c5f")
LEVELS_EFFECT = UUID("99c354ec-2a31-4f3a-8c34-17a803b33a25")
TINT_EFFECT = UUID("1077af00-2848-4441-9489-44ad4c2d7a2c")
COLOR_BALANCE_EFFECT = UUID("537e597d-251e-48da-9664-29ca496b70f8")
RED_EYE_CORRECTION_EFFECT = UUID("74d29d05-69a4-4266-9549-3cc52836b632")
COLOR_CURVE_EFFECT = UUID("dd6a0022-58e4-4a67-9d9b-d48eb881a53d")
