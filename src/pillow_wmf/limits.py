"""Default allocation/work policy, separate from WMF field sizes and GDI arithmetic.

Codec and playback Limits bound input structures and backend bookkeeping.
Raster-specific allowances bound decoded pixels and expanded geometry.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Limits:
    """Allocation/work limits; these are policy, not WMF format limits."""

    max_bytes: int = 64 * 1024 * 1024
    max_records: int = 100_000
    max_points: int = 1_000_000
    max_objects: int = 65_535
    max_saved_states: int = 1024

    def __post_init__(self):
        if any(value < 0 for value in vars(self).values()):
            raise ValueError("Limits must be nonnegative")


DEFAULT_LIMITS = Limits()
DEFAULT_MAX_BITMAP_PIXELS = 16_777_216
DEFAULT_MAX_GEOMETRY_POINTS = 1_000_000
MAX_CURVE_POINTS = 65_536
MAX_FILTER_TAPS = 65_536
# Source pixels one context may read, as a multiple of the largest bitmap it
# accepts, in units of one decoded pixel. Filters charge FILTERED_PIXEL_WORK for
# each pixel they weigh in bulk, and SAMPLED_PIXEL_WORK for each read on its own.
BITMAP_WORK_FACTOR = 64
# What a picture of GDI+ may use beyond that for each of its own pixels, so that
# drawing the whole of a large picture a few times is never too much. Its
# charges are in units of about 10 nanoseconds.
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
# A region's outline is traced over the grid its edges form.
MAX_OUTLINE_CELLS = 1 << 20
# Pixel rows a recording DC scans to find the box of a clip path's region.
MAX_CLIP_PATH_ROWS = 1 << 20
# The clip region of an EMF that is played turned is kept this many pixels beyond
# the surface, for later offsets to move into view.
CLIP_MARGIN = 4096
