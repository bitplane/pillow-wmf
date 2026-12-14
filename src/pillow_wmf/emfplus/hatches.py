"""The pixels of hatch brushes.

A pattern is 8 x 8 pixels of the device, whatever the transform, and starts at
the rendering origin. Three of the diagonal styles soften the edges of their
lines with colours between the two.
"""

from .blending import premultiplied
from .brushes import HatchBrush
from .constants import HatchStyle
from .single import add, f32, truncate_int

# Rows from top to bottom, one byte each, with the leftmost pixel in the highest bit.
PATTERNS = bytes.fromhex(
    """
    ff00000000000000 8080808080808080 8040201008040201 0102040810204080 ff80808080808080
    8142241818244281 8000000008000000 8000080080000800 8800220088002200 8822882288228822
    aa44aa11aa44aa11 aa55aa51aa55aa15 aa55aa55aa55aa55 ee55bb55ee55bb55 77dd77dd77dd77dd
    77ffddff77ffddff effffeffeffffeff fffffff7ffffff7f 8844221188442211 1122448811224488
    cc663399cc663399 3366cc993366cc99 c1e070381c0e0783 83070e1c3870e0c1 8888888888888888
    ff000000ff000000 5555555555555555 ff00ff00ff00ff00 cccccccccccccccc ffff0000ffff0000
    0000884422110000 0000112244880000 f00000000f000000 8080808008080808 8008400210012004
    b130031bd8c00c8d 8142241881422418 001825c0001825c0 0102040818244281 ff808080ff080808
    8854224588142251 aa55aa55f0f0f0f0 0010081000800180 aa00800080008000 8000220008002200
    038448300c020101 ff66ff99ff66ff99 77898f8f7798f8f8 ff888888ff888888 9966669999666699
    f0f0f0f00f0f0f0f 8244281028448201 10387cfe7c381000
    """
)
SOFTENED = (HatchStyle.FORWARD_DIAGONAL, HatchStyle.BACKWARD_DIAGONAL, HatchStyle.DIAGONAL_CROSS)
LINE = 0.9142135381698608  # How much of the first colour the lines of those styles keep.


def _softened(line: int, ground: int) -> int:
    return min(truncate_int(add(f32(f32(line - ground) * LINE), f32(ground))), 255)


def _row(style: int, y: int) -> tuple[int, int]:
    """The pixels of a line in a row of the pattern, and those beside them that are softened. Unknown styles have none."""
    index = 8 * style + (y & 7)
    bits = PATTERNS[index] if 0 <= style < len(PATTERNS) // 8 else 0
    if style not in SOFTENED:
        return bits, 0
    beside = bits << 1 | bits >> 7 | bits >> 1 | bits << 7
    return bits, beside & ~bits & 0xFF


class Hatch:
    """A source of pixels, for a rendering origin in pixels of the target."""

    def __init__(self, brush: HatchBrush, origin: tuple[int, int]):
        line, ground = premultiplied(brush.foreground), premultiplied(brush.background)
        edge = tuple(first + 3 * second >> 2 for first, second in zip(line, ground, strict=True))
        if brush.style in SOFTENED:
            line = tuple(_softened(first, second) for first, second in zip(line, ground, strict=True))
        # From alpha, red, green, blue to the order of a pixel's bytes.
        line, ground, edge = (bytes(color[::-1]) for color in (line, ground, edge))
        self.across, self.down = origin
        self.rows = []
        for y in range(8):
            bits, beside = _row(brush.style, y)
            masks = (0x80 >> x for x in range(8))
            self.rows.append(b"".join(line if bits & mask else edge if beside & mask else ground for mask in masks))

    def run(self, y: int, left: int, right: int) -> tuple[int, bytes]:
        row = self.rows[y - self.down & 7]
        start = left - self.across & 7
        return left, (row * ((right - left >> 3) + 2))[4 * start : 4 * (start + right - left)]
