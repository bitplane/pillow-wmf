"""GIF files as GDI+ draws them, where that is not Pillow's first frame.

Pillow decodes the indexes of each frame; the blocks of the file and the
colors that GDI+ gives the indexes are read here.

- A color index beyond the color table is opaque black, the background color
  too. Without any color table at all, every pixel is black.
- A first frame that does not fill its canvas lies on the transparent color, or
  else on the background color. If the file is no animation, GDI+ then searches
  the nearest color of the palette for every pixel, by the higher four bits of
  each channel; a transparent pixel gets the color nearest to transparent black,
  which is opaque black if the transparent color is bright.
- Several frames without a delay or a loop are no animation, and GDI+ draws all
  of them over each other from the background color, or the transparent color
  of the first frame, on a canvas grown to cover every frame. A frame disposed
  of by restoring the background fills its box with that color again; one
  disposed of by restoring the previous picture puts back what lay under it.
  There is no search for nearest colors then.
- If the codes of a frame stop without their end code, the pixels that they do
  not reach have the index 0.
- A block of unknown type before the first image, a code size beyond 8 bits, or
  a frame without pixels leave the image undrawn. A later frame of such a code
  size, or whose descriptor the file cuts off, ends the frames that are drawn.
  A code size of 0 with data leaves the image undrawn, unless it is in a later
  frame of an animation, which shows its first frame only. Codes of 1 bit, or
  of 0 without data, are not read: their frame has the index 0.
- A code beyond the table counts as the code of the next entry.
- If the file ends inside the data of a frame that is drawn, what GDI+ shows
  depends on what was in memory before, and the image is refused.
"""

import struct
from dataclasses import dataclass

from PIL import Image, ImageFile

from ..gdi import UnsupportedOperation
from .pixels import UnreadableImage

Color = tuple[int, int, int, int]  # Red, green, blue and alpha.
BLACK, EMPTY = (0, 0, 0, 255), (0, 0, 0, 0)
IMAGE, EXTENSION, TRAILER = 0x2C, 0x21, 0x3B
CONTROL = 0xF9
RESTORE_BACKGROUND, RESTORE_PREVIOUS = 2, 3
LARGEST_CODE_SIZE = 8
LONGEST_CODE = 12  # Bits.


@dataclass(frozen=True)
class Frame:
    box: tuple[int, int, int, int]  # Left, top, right and bottom.
    table: bytes  # The frame's own color table, or else the common one.
    transparent: int | None
    disposal: int
    code_size: int | None  # None where the file ends before it.
    interlaced: bool
    blocks: bytes  # The data sub-blocks with their sizes, without one that the file cuts short.
    cut: bool  # Whether the file ends inside the data.


@dataclass(frozen=True)
class GifFile:
    canvas: tuple[int, int]
    table: bytes  # The common color table.
    has_table: bool
    background: int
    frames: tuple[Frame, ...]


def _table(data: bytes, at: int, flags: int) -> bytes:
    return data[at : at + (3 << (flags & 7) + 1)] if flags & 0x80 else b""


def _sub_blocks(data: bytes, at: int) -> tuple[bytes, int, bool]:
    """Sub-blocks from ``at`` with their sizes, the place after their terminator, and whether the file cuts one short.

    The data ends where the file does, as if at a terminator, unless that is inside a sub-block.
    """
    start = last = at
    while at < len(data) and data[at]:
        last = at
        at += data[at] + 1
    if at > len(data):
        return data[start:last], len(data), True
    return data[start:at], at + 1, False


def parse(data: bytes) -> GifFile:
    """The blocks of a file. Raises ``UnreadableImage`` where GDI+ draws nothing."""
    canvas = struct.unpack_from("<HH", data, 6)
    flags, background = data[10], data[11]
    table = _table(data, 13, flags)
    at, frames, control = 13 + len(table), [], None
    while at < len(data) and data[at] != TRAILER:
        kind = data[at]
        if kind == EXTENSION and at + 1 < len(data):
            label = data[at + 1]
            content, at, _ = _sub_blocks(data, at + 2)
            if label == CONTROL and len(content) >= 5:
                packed, _, index = struct.unpack_from("<BHB", content, 1)
                control = (packed >> 2 & 7, index if packed & 1 else None)
            continue
        if kind != IMAGE:
            if not frames:
                raise UnreadableImage("A GIF image with a block of unknown type before its image")
            break
        if at + 10 > len(data):
            if not frames:
                frames.append(Frame((0, 0, 0, 0), table, None, 0, None, False, b"", True))
            break  # A later frame whose descriptor the file cuts off is left out.
        left, top, width, height, descriptor = struct.unpack_from("<HHHHB", data, at + 1)
        if not (width and height):
            raise UnreadableImage("A GIF image with a frame without pixels")
        own = _table(data, at + 10, descriptor)
        at += 10 + len(own)
        code_size = data[at] if at < len(data) else None
        if code_size is not None and code_size > LARGEST_CODE_SIZE:
            if frames:
                break  # Windows draws the frames before it.
            raise UnreadableImage(f"A GIF image with codes of {code_size} bits")
        blocks, at, cut = _sub_blocks(data, at + 1)
        if code_size == 0 and blocks and not frames:
            raise UnreadableImage("A GIF image with a code size of 0")
        disposal, transparent = control or (0, None)
        box = (left, top, left + width, top + height)
        frames.append(Frame(box, own or table, transparent, disposal, code_size, bool(descriptor & 0x40), blocks, cut))
        control = None
    return GifFile(canvas, table, bool(flags & 0x80), background, tuple(frames))


def indexes(frame: Frame) -> Image.Image:
    """The color indexes of a frame in mode L, with 0 where its codes do not reach."""
    left, top, right, bottom = frame.box
    size = right - left, bottom - top
    if frame.code_size is None or frame.code_size < 2:
        return Image.new("L", size)
    interlaced = frame.interlaced and not frame.cut
    single = (
        b"GIF89a"
        + struct.pack("<HHBBB", *size, 0, 0, 0)
        + b"\x2c"
        + struct.pack("<HHHHB", 0, 0, *size, 0x40 if interlaced else 0)
        + bytes((frame.code_size,))
        + frame.blocks
        + b"\0\x3b"
    )
    image, failed = _decoded(single)
    if failed:
        # A code beyond the table counts as the next one, which repeats the first index of the code before.
        within = _within_table(frame.blocks, frame.code_size)
        if within != frame.blocks:
            image, failed = _decoded(single.replace(frame.blocks, within, 1))
    if image is None or image.size != size:
        raise UnsupportedOperation("a damaged GIF image")
    if image.mode != "L":
        image = Image.frombytes("L", image.size, image.tobytes())
    if frame.cut:
        image = _cut(image, frame.interlaced)
    return image


def _cut(image: Image.Image, interlaced: bool) -> Image.Image:
    """Rows of a frame whose file ends inside its data: each one row later, in the order they are decoded."""
    width, height = image.size
    rows = [bytes(width), *(image.tobytes()[y * width : (y + 1) * width] for y in range(height - 1))]
    if interlaced:
        order = [*range(0, height, 8), *range(4, height, 8), *range(2, height, 4), *range(1, height, 2)]
        placed = [bytes(width)] * height
        for row, y in zip(rows, order, strict=True):
            placed[y] = row
        rows = placed
    return Image.frombytes("L", image.size, b"".join(rows))


def _decoded(data: bytes) -> tuple[Image.Image | None, bool]:
    """The indexes of a file of one frame, as far as the decoder reads them, and whether it fails."""
    parser = ImageFile.Parser()
    parser.feed(data)
    image = parser.image
    try:
        parser.close()
    except OSError:
        return image, True
    return image, False


def _within_table(blocks: bytes, code_size: int) -> bytes:
    """Sub-blocks of codes in which each code beyond the table is that of the next entry; else ``blocks``."""
    codes, at = bytearray(), 0
    while at < len(blocks):
        codes += blocks[at + 1 : at + 1 + blocks[at]]
        at += blocks[at] + 1
    size = len(codes)
    codes += bytes(2)
    clear = 1 << code_size
    width, following, previous, position, changed = code_size + 1, clear + 2, False, 0, False
    while position + width <= 8 * size:
        start, shift, mask = position // 8, position % 8, (1 << width) - 1
        word = int.from_bytes(codes[start : start + 3], "little")
        code = word >> shift & mask
        if code == clear:
            width, following, previous = code_size + 1, clear + 2, False
        elif code == clear + 1:
            break
        else:
            if previous and code > following:
                word = word & ~(mask << shift) | following << shift
                codes[start : start + 3] = word.to_bytes(3, "little")
                changed = True
            if previous and following < 1 << LONGEST_CODE:
                following += 1
                if following == 1 << width and width < LONGEST_CODE:
                    width += 1
            previous = True
        position += width
    if not changed:
        return blocks
    data = bytes(codes[:size])
    return b"".join(bytes((len(data[at : at + 255]),)) + data[at : at + 255] for at in range(0, len(data), 255))


def _colors(frame: Frame) -> list[Color]:
    """The color of each of the 256 indexes."""
    colors = [(*color, 255) for color in struct.iter_unpack("3B", frame.table[: len(frame.table) // 3 * 3])]
    if frame.transparent is not None:
        colors += [BLACK] * (frame.transparent + 1 - len(colors))
        colors[frame.transparent] = (*colors[frame.transparent][:3], 0)
    return colors + [BLACK] * (256 - len(colors))


def _nearest(palette: list[Color], wanted: Color) -> Color:
    """The first of the nearest colors, where alpha counts as a fourth channel."""
    return min(palette, key=lambda color: sum((a - b) ** 2 for a, b in zip(color, wanted, strict=True)))


def _painted(image: Image.Image, colors: list[Color]) -> Image.Image:
    return Image.merge("RGBA", [image.point(channel) for channel in zip(*colors, strict=True)])


def first_color(gif: GifFile) -> Color:
    """What lies under the first frame: its transparent color, or else the background color."""
    first = gif.frames[0]
    if first.transparent is not None:
        return _colors(first)[first.transparent]
    if not gif.has_table:
        return EMPTY
    common = [(*color, 255) for color in struct.iter_unpack("3B", gif.table)]
    return common[gif.background] if gif.background < len(common) else BLACK


def one_frame(gif: GifFile, *, animated: bool) -> Image.Image:
    """The first frame on its canvas, which an animation makes large enough for it."""
    frame = gif.frames[0]
    palette = _colors(frame)
    table = len(frame.table) // 3
    if frame.transparent is not None:
        table = max(table, frame.transparent + 1)
    background = first_color(gif)
    colors = [color if color[3] else background for color in palette]
    canvas = gif.canvas
    if animated:
        canvas = covering((frame,), canvas)
    elif frame.box != (0, 0, *canvas):
        used = palette[:table] or [BLACK]

        def settled(color: Color) -> Color:
            return _nearest(used, (*(level // 16 * 17 for level in color[:3]), 255) if color[3] else EMPTY)

        colors, background = [settled(color) for color in colors], settled(background)
    result = Image.new("RGBA", canvas, background)
    result.paste(_painted(indexes(frame), colors), frame.box[:2])
    return result


def covering(frames: tuple[Frame, ...], canvas: tuple[int, int]) -> tuple[int, int]:
    """``canvas`` grown to cover ``frames``."""
    return max(canvas[0], *(frame.box[2] for frame in frames)), max(canvas[1], *(frame.box[3] for frame in frames))


def all_frames(gif: GifFile) -> Image.Image:
    """Every frame over the others, as GDI+ draws several frames that are no animation."""
    background = first_color(gif)
    result = Image.new("RGBA", covering(gif.frames, gif.canvas), background)
    for frame in gif.frames:
        under = result.copy() if frame.disposal == RESTORE_PREVIOUS else None
        found = indexes(frame)
        colors = _colors(frame)
        mask = found.point([0 if index == frame.transparent else 255 for index in range(256)])
        result.paste(_painted(found, colors), frame.box[:2], mask)
        if frame.disposal == RESTORE_BACKGROUND:
            result.paste(background, frame.box)
        elif under is not None:
            result = under
    return result
