"""How much a file may cost to read and to draw, apart from what its format and GDI's arithmetic allow.

What is read takes time and memory in proportion to the file, so its size is the
only limit: any number of records, points, objects and saved states is as good
as the bytes they are stored in. What is drawn does not follow from the size. A
few bytes can ask for millions of points and pixels, so each picture has
allowances for those, and they grow with the picture and with the file. A large
file may use as much as the small ones that its bytes could be shared out over.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Limits:
    """How large a file may be, in bytes, once it is unpacked if it is compressed.

    Reading one takes up to about thirty times its size in memory. More than the
    default is only refused so that a caller who takes files from anyone need
    not think of it: give a larger number to read a larger file.
    """

    max_bytes: int = 64 * 1024 * 1024
    # The size of a compressed file before it was unpacked, set by what unpacks it.
    stored_bytes: int | None = field(default=None, kw_only=True, repr=False)

    def __post_init__(self):
        if self.max_bytes < 0:
            raise ValueError("Limits must be nonnegative")

    def stored(self, size: int) -> int:
        """How many bytes of the file these are as it is stored, which is what drawing may cost goes by.

        A few kilobytes can unpack to enough to draw for hours.
        """
        return size if self.stored_bytes is None else min(size, self.stored_bytes)


def largest_bitmap(limit: int, size: int) -> int:
    """The most pixels that a bitmap of this many bytes may have, by the limit for a small one."""
    return limit + limit * size // BITMAP_SHARE


DEFAULT_LIMITS = Limits()
DEFAULT_MAX_BITMAP_PIXELS = 16_777_216
# The bytes of a bitmap that add this once more: by default a pixel for each bit,
# so that only a compressed bitmap can be too large.
BITMAP_SHARE = 1 << 21
DEFAULT_MAX_GEOMETRY_POINTS = 1_000_000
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
# What a painted pixel and a generated point take besides, in the same units, where
# a ``WorkClock`` counts all of them: their time, measured on files that do nothing else.
PAINTED_PIXEL_WORK = 4
POINT_WORK = 800
SAMPLED_PIXEL_WORK = 64
# Pixels one context may visit while painting, overlapping figures included.
# Solid runs cost next to nothing; a filtered source pixel counts several times.
DEFAULT_MAX_PAINTED_PIXELS = 1 << 28
SOLID_RUN = 64
FILTERED_PAINT = 8
# Geometry points that each kashida filling a justified Arabic run counts as.
KASHIDA_WORK = 16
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
# A region's outline is traced over the grid its edges form.
MAX_OUTLINE_CELLS = 1 << 20
# Pixel rows a recording DC scans to find the box of a clip path's region.
MAX_CLIP_PATH_ROWS = 1 << 20
# The clip region of an EMF that is played turned is kept this many pixels beyond
# the surface, for later offsets to move into view.
CLIP_MARGIN = 4096
