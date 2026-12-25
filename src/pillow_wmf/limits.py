"""How much a file may cost to read and to draw, apart from what its format and GDI's arithmetic allow.

What is read takes time and memory in proportion to the file, so its size is the
only limit: any number of records, points, objects and saved states is as good
as the bytes they are stored in. What is drawn does not follow from the size. A
few bytes can ask for millions of points and pixels, so each picture has
allowances for those, and they grow with the picture and with the file. A large
file may use as much as the small ones that its bytes could be shared out over.
"""

from dataclasses import KW_ONLY, dataclass

DEFAULT_MAX_BITMAP_PIXELS = 16_777_216
DEFAULT_MAX_GEOMETRY_POINTS = 1_000_000
DEFAULT_MAX_PAINTED_PIXELS = 1 << 28


@dataclass(frozen=True)
class Limits:
    """What a file may cost to read and to draw.

    They don't bound the time. Whoever takes files from anyone should lower them, and draw in a process of its own with
    a time-out and a memory limit.

    ``max_bytes`` is how large the file may be, once it is unpacked if it is
    compressed. Give a larger number to read a larger file. Its records are read
    as they are drawn, so the largest of them says how much memory it takes: a
    plain line of a million points takes about 40 MB, and a smooth, wide or
    curved one of GDI+ up to about 400 MB. Of a spool file it is how large each
    page may be, and how much memory its fonts may take together.

    A few kinds of records take hundreds of times their size, such as text of
    millions of characters. What one of those takes may be 16 times ``max_bytes``,
    or 1 GB if that is more, and so may all that saved states keep. The styles of
    variable fonts in a spool file that would take more than that, or too long to
    make, are drawn with the default design.

    The others are what a small file may use on a small picture, and grow with
    the sizes of both, that of a compressed file as it is stored.
    ``max_bitmap_pixels`` is how large a bitmap in the file may be,
    ``max_geometry_points`` how many points its curves and wide lines may take,
    and ``max_painted_pixels`` how many pixels it may visit, those that it paints
    twice counted twice.

    A file that needs more raises ``ResourceLimitError``.
    """

    max_bytes: int = 64 * 1024 * 1024
    _: KW_ONLY
    max_bitmap_pixels: int = DEFAULT_MAX_BITMAP_PIXELS
    max_geometry_points: int = DEFAULT_MAX_GEOMETRY_POINTS
    max_painted_pixels: int = DEFAULT_MAX_PAINTED_PIXELS

    def __post_init__(self) -> None:
        if min(vars(self).values()) < 0:
            raise ValueError("Limits must be nonnegative")

    @property
    def memory(self) -> int:
        """How many bytes one record may take, or whatever else is far larger than its part of the file."""
        return max(MAX_MEMORY, MEMORY_SHARE * self.max_bytes)

    def compressed(self, stored: int) -> "Limits":
        """The same limits for a file that is stored in this many bytes and larger once it is unpacked."""
        return _CompressedLimits(**vars(self) | {"stored_bytes": stored})

    def stored(self, size: int) -> int:
        """How many bytes of the file these are as it is stored, which is what drawing may cost goes by."""
        return size


@dataclass(frozen=True)
class _CompressedLimits(Limits):
    """Those of a compressed file: a few kilobytes can unpack to enough to draw for hours."""

    stored_bytes: int = 0

    def stored(self, size: int) -> int:
        return min(size, self.stored_bytes)


def largest_bitmap(limit: int, size: int) -> int:
    """The most pixels that a bitmap of this many bytes may have, by the limit for a small one."""
    return limit + limit * size // BITMAP_SHARE


DEFAULT_LIMITS = Limits()
# The bytes of a bitmap that add this once more: by default a pixel for each bit,
# so that only a compressed bitmap can be too large.
BITMAP_SHARE = 1 << 21
# The memory that one record may take while it is drawn, or all saved states together, and
# how many times the largest file if that is more.
MAX_MEMORY = 1 << 30
MEMORY_SHARE = 16
# What the parts of some records take, as measured on records that are full of nothing else. A character
# is one whose text is laid out and a glyph one that has its position. A path point is one of a DC's path,
# a widened one of the outlines that WidenPath makes, and a saved state is counted without its clip.
CHARACTER_BYTES = 1 << 10
GLYPH_BYTES = 1 << 8
PATH_POINT_BYTES = 160
WIDENED_POINT_BYTES = 256
SAVED_STATE_BYTES = 1 << 10
POLYGON_BYTES = 1 << 9
POLY_DRAW_BYTES = 192
VERTEX_BYTES = 1 << 9
RECTANGLE_BYTES = 1 << 9
PLUS_RECTANGLE_BYTES = 1 << 8
REGION_NODE_BYTES = 160
PEN_NUMBER_BYTES = 128
DASH_POINT_BYTES = 32
# The pixels of a picture that add its allowances for points and painted pixels
# once more, so that covering a large one takes no greater part of them than
# covering a small one.
PICTURE_SHARE = 1 << 20
# The bytes of a file that add them once more. The shortest records that draw the
# most, dotted lines from edge to edge, take less than half of what this gives them.
FILE_SHARE = 1 << 14
# The same for the points that one record makes, which are in memory at the same time.
RECORD_SHARE = 1 << 16
# The bytes that the clips of saved states may take for each of those points.
KEPT_BYTES = 160
# The points and runs of outlines that a picture keeps to draw them again, of up to about 150 bytes each.
KEPT_POINTS = 1 << 17
KEPT_ENTRY = 8  # What each outline takes besides them.
MAX_CURVE_POINTS = 65_536
MAX_FILTER_TAPS = 65_536
# Source pixels one context may read, as a multiple of the largest bitmap it
# accepts, in units of one decoded pixel. Filters charge FILTERED_PIXEL_WORK for
# each pixel they weigh in bulk, and SAMPLED_PIXEL_WORK for each read on its own.
# A unit is about 10 nanoseconds.
BITMAP_WORK_FACTOR = 64
# What a picture may use beyond that for each of its own pixels, however small the
# bitmaps have to be, so that drawing all of a large one a few times is never too much.
CANVAS_WORK = 1024
FILTERED_PIXEL_WORK = 4
# Pixels up to which a bitmap with a colour table becomes RGB at once. A larger one stays as it is stored.
LARGE_BITMAP = 1 << 20
# What a painted pixel and a generated point take besides, in the same units, where
# a ``WorkClock`` counts all of them: their time, measured on files that do nothing else.
PAINTED_PIXEL_WORK = 4
POINT_WORK = 800
SAMPLED_PIXEL_WORK = 64
# What a painted pixel counts as: this many of a solid run count as one, fewer if they are mixed
# with what is there. Finding and starting a run takes longer than most of them.
SOLID_RUN = 64
MIXED_RUN = 16
RUN_WORK = 12
# A run that a flood fill finds, with its search for others next to it.
FLOOD_WORK = 48
# An edge of a polygon on each row that it passes.
EDGE_WORK = 4
# An edge on all the rows where the order of the edges is the same, to find what they cover.
BOX_EDGE_WORK = 160
# A filtered source pixel takes several times as much.
FILTERED_PAINT = 8
# Geometry points that each kashida filling a justified Arabic run counts as.
KASHIDA_WORK = 16
# The same for each glyph that a font adds to those of the characters.
ADDED_GLYPH_WORK = 4
# Samples of a row up to which a scaled transfer keeps their places, to read
# whole rows at once.
MAX_GATHERED_SAMPLES = 1 << 18
# Pixels of each stage of a HALFTONE filter that are kept for the next rows.
MAX_HALFTONE_CACHE = 1 << 15
# Of a metafile that is read and played within another, whatever it draws, and of each of its bytes and records.
METAFILE_WORK = 50_000
METAFILE_BYTE_WORK = 1
METAFILE_RECORD_WORK = 2000
# The memory that metafiles within each other may take while they play, apart from
# their bytes, and what each takes, with its handle table.
MAX_EMBEDDED_BYTES = 1 << 29
PLAYER_BYTES = 1 << 14
SLOT_BYTES = 8
# The same for a file with EMF+ records while a metafile that it has as an image
# plays, and how many copies of that one it keeps: in the comment and as the object.
IMAGE_PLAYER_BYTES = 1 << 17
IMAGE_COPIES = 2
# How many times its own bytes a file may take for these besides.
IMAGE_SHARE = 8 * IMAGE_COPIES
# A region's outline is traced over the grid its edges form.
MAX_OUTLINE_CELLS = 1 << 20
# Pixel rows of polygons that become the rectangles of a region all at once.
MAX_REGION_ROWS = 1 << 20
# An outline in the clip that has no more rows than this becomes pixels, all of
# them, once the clip moves. Taller ones are scanned again for each move.
MOVED_OUTLINE_ROWS = 10_000
