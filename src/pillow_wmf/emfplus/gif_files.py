"""GIF files as GDI+ draws them, where that is not Pillow's first frame.

Pillow decodes the indexes of a frame whose codes it reads without fault;
other frames are read as GDI+ reads them, in ``_lines``. The blocks of the
file and the colors that GDI+ gives the indexes are read here.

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
  not reach have the index 0. Codes after an end code are read on, from an
  empty table, while the frame lacks pixels.
- A block of unknown type before the first image, a frame without pixels, a
  code size beyond 8 bits, or a descriptor, color table or code size that the
  file cuts off leave the image undrawn. A later frame of such a code size, or
  cut off so, ends the frames that are drawn. Since EMF+ pads a file with zeros
  to whole words, a code size is cut off only where the file is a whole number
  of words.
- Codes of a code size of 0 are read as if it were 2. Codes of 1 bit are read
  as well, but the frame is all its transparent index, or else 0.
- A code beyond the table counts as the code of the next entry; right after a
  clear code, as the index in its lower bits.
- If the file ends inside a sub-block, the row being decoded ends there, and
  GDI+ reads the bytes after the size of that sub-block as sub-blocks.
- Codes that GDI+ cannot read leave the image undrawn; in a later frame of an
  animation, which shows its first frame only, they do not matter.
"""

import struct
from dataclasses import dataclass

from PIL import Image, ImageFile

from ..limits import FILTERED_PIXEL_WORK
from .decoding import DAMAGED, DamagedImage, EncodedImage, Rows, open_image, rgba
from .pixels import UnreadableImage, check_size

Color = tuple[int, int, int, int]  # Red, green, blue and alpha.
BLACK, EMPTY = (0, 0, 0, 255), (0, 0, 0, 0)
IMAGE, EXTENSION, TRAILER = 0x2C, 0x21, 0x3B
CONTROL = 0xF9
RESTORE_BACKGROUND, RESTORE_PREVIOUS = 2, 3
LARGEST_CODE_SIZE = 8
LONGEST_CODE = 12  # Bits.
TABLE_SIZE = 1 << LONGEST_CODE
BUFFER_WIDTH = 12000  # Rows narrower than this have a buffer of codes as large as for it.


@dataclass(frozen=True)
class Frame:
    box: tuple[int, int, int, int]  # Left, top, right and bottom.
    table: bytes  # The frame's own color table, or else the common one.
    transparent: int | None
    disposal: int
    code_size: int
    interlaced: bool
    blocks: bytes  # The data sub-blocks with their sizes; if the file cuts one short, all the rest of the file.
    cut: bool  # Whether the file ends inside a sub-block.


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
    start = at
    while at < len(data) and data[at]:
        at += data[at] + 1
    if at > len(data):
        return data[start:], len(data), True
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
                raise UnreadableImage("A GIF image that ends in the descriptor of its first frame")
            break  # A later frame whose descriptor the file cuts off is left out.
        left, top, width, height, descriptor = struct.unpack_from("<HHHHB", data, at + 1)
        if not (width and height):
            raise UnreadableImage("A GIF image with a frame without pixels")
        own = _table(data, at + 10, descriptor)
        at += 10 + len(own)
        if at >= len(data):
            if frames:
                break  # A later frame whose code size the file cuts off is left out too.
            raise UnreadableImage("A GIF image that ends before the code size of its first frame")
        code_size = data[at]
        if code_size > LARGEST_CODE_SIZE:
            if frames:
                break  # Windows draws the frames before it.
            raise UnreadableImage(f"A GIF image with codes of {code_size} bits")
        blocks, at, cut = _sub_blocks(data, at + 1)
        disposal, transparent = control or (0, None)
        box = (left, top, left + width, top + height)
        frames.append(Frame(box, own or table, transparent, disposal, code_size, bool(descriptor & 0x40), blocks, cut))
        control = None
    return GifFile(canvas, table, bool(flags & 0x80), background, tuple(frames))


def indexes(frame: Frame) -> Image.Image:
    """The color indexes of a frame in mode L. Raises ``UnreadableImage`` where GDI+'s decoder fails."""
    left, top, right, bottom = frame.box
    size = right - left, bottom - top
    if frame.code_size >= 2 and not frame.cut:
        single = (
            b"GIF89a"
            + struct.pack("<HHBBB", *size, 0, 0, 0)
            + b"\x2c"
            + struct.pack("<HHHHB", 0, 0, *size, 0x40 if frame.interlaced else 0)
            + bytes((frame.code_size,))
            + frame.blocks
            + b"\0\x3b"
        )
        image, failed = _parsed(single)
        if not failed and image is not None and image.size == size:
            return image if image.mode == "L" else Image.frombytes("L", size, image.tobytes())
    rows = _lines(frame.blocks, frame.code_size, *size)
    if frame.code_size == 1:
        # The rows are read, but the frame is all its transparent index, or else 0.
        return Image.new("L", size, frame.transparent or 0)
    if frame.interlaced:
        order = [*range(0, size[1], 8), *range(4, size[1], 8), *range(2, size[1], 4), *range(1, size[1], 2)]
        placed = [b""] * size[1]
        for row, y in zip(rows, order, strict=True):
            placed[y] = row
        rows = placed
    return Image.frombytes("L", size, b"".join(rows))


def _parsed(data: bytes) -> tuple[Image.Image | None, bool]:
    """The indexes of a file of one frame, as far as the decoder reads them, and whether it fails."""
    parser = ImageFile.Parser()
    parser.feed(data)
    image = parser.image
    try:
        parser.close()
    except OSError:
        return image, True
    return image, False


class _Codes:
    """The state of GDI+'s decoder of codes, which reads on from call to call.

    Each entry of ``table`` holds the last index of its string in the lowest
    byte, the length of the string less one from bit 8, and the code of the
    string without its last index from bit 20. The entry after the last one
    that is complete waits for its last index, which is the first index of the
    code that follows.
    """

    def __init__(self, code_size: int) -> None:
        self.size = max(code_size, 2)
        self.clear = 1 << self.size
        self.width = self.size + 1
        self.limit = 1 << self.width  # The entry at which codes grow by a bit.
        self.table = [*range(self.clear), *bytes(TABLE_SIZE + 1 - self.clear)]
        self.next = self.clear + 1
        self.bit = 0  # The first unread bit of the first unread byte.
        self.pending = 0  # The last indexes of a string that did not fit in the row before.

    def expand(self, row: bytearray, at: int, data: bytearray, start: int) -> tuple[int, int]:
        """Indexes from ``row[at]`` to its end, from the codes in ``data[start:]``: the bytes read and indexes written."""
        table, room, written = self.table, len(row) - at, 0
        if self.pending:
            entry, left = table[self.next], self.pending
            while left:
                entry = table[entry >> 20]
                if left <= room:
                    row[at + left - 1] = entry & 0xFF
                    written += 1
                left -= 1
            self.pending -= written
            at += written
        room -= written
        place, end = start, len(data)
        while room:
            bits = self.bit + self.width
            if end - place < 4 and end - place < (bits + 7) >> 3:
                break
            code = int.from_bytes(data[place : place + 4], "little") >> self.bit & (1 << self.width) - 1
            self.bit = bits & 7
            place += bits >> 3
            if code & ~1 == self.clear:
                self.next, self.width = self.clear + 1, self.size + 1
                self.limit = 1 << self.width
                if code != self.clear:
                    break  # The end code. Codes after it are read on the next call.
                continue
            following = self.next
            if following < code:  # A code beyond the table.
                code = code & self.clear - 1 if following == self.clear + 1 else following
            entry = table[code]
            length = entry >> 8 & 0xFFF
            first, step = entry, length
            while step:
                step -= 1
                first = table[first >> 20]
                if step < room:
                    row[at + step] = first & 0xFF
            table[following] = table[following] & ~0xFF | first & 0xFF
            if length < room:
                row[at + length] = table[code] & 0xFF
                at, room, written = at + length + 1, room - length - 1, written + length + 1
            else:
                self.pending = length + 1 - room
                at, written, room = at + room, written + room, 0
            if following < TABLE_SIZE:
                following += 1
                self.next = following
                if following == self.limit and self.width < LONGEST_CODE:
                    self.limit += 1 << self.width
                    self.width += 1
            table[following] = (length + 1) << 8 | code << 20
        return place - start, written


def _lines(stream: bytes, code_size: int, width: int, height: int) -> list[bytes]:
    """The rows of a frame in the order they are decoded, from the sub-blocks in ``stream`` and what follows them.

    GDI+ reads sub-blocks into a buffer of codes whenever fewer than three bytes
    of codes are left in it, until it holds enough or a terminator or the end
    of the file comes. A sub-block that the file cuts short ends the row being
    decoded with zeros, and its size is read; the next reading takes its bytes
    as sub-blocks. Where codes run out, the rest of the row is zeros. Codes
    are read until the row is full or an end code comes; if that end code is
    the first code read and ends inside its first byte, with more than two
    bytes of codes left, GDI+ fails.
    """
    codes, data, start, place, ended, rows = _Codes(code_size), bytearray(), 0, 0, False, []
    enough = max(width, BUFFER_WIDTH) // 3 * 2 - 256
    for _ in range(height):
        row, at = bytearray(width), 0
        while at < width:
            if not ended and len(data) - start < 3:
                del data[:start]
                start = 0
                cut = False
                while len(data) < enough:
                    if place >= len(stream) or not stream[place]:
                        ended = True
                        break
                    size = stream[place]
                    place += 1
                    if len(stream) - place < size:
                        cut = True
                        break
                    data += stream[place : place + size]
                    place += size
                if cut:
                    break
            if start == len(data):
                break
            read, written = codes.expand(row, at, data, start)
            if not (read or written):
                if len(data) - start > 2:
                    raise UnreadableImage("Windows does not draw a GIF image whose codes it cannot read")
                break
            start, at = start + read, at + written
        rows.append(bytes(row))
    return rows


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


def read_gif(data: bytes, limit: int) -> EncodedImage:
    image = open_image(data, "GIF")
    check_size(*image.size, limit)
    gif = parse(data)
    if not all(gif.canvas):
        raise UnreadableImage(f"Windows does not draw a GIF image of {gif.canvas[0]}x{gif.canvas[1]} pixels")
    several = _several_frames(image, len(gif.frames))
    # An animation shows its first frame. Without delay or loop, GDI+ draws all frames over each other.
    animated = several and bool(image.info.get("duration") or "loop" in image.info)
    canvas = gif.canvas  # One still frame is cut off at its edges.
    if several:
        canvas = covering(gif.frames[:1] if animated else gif.frames, canvas)
    # The first frame is decoded in whole, also beyond the canvas.
    check_size(*covering(gif.frames[:1], canvas), limit)
    frames = len(gif.frames) if several and not animated else 1

    def rows() -> Rows:
        try:
            if several and not animated:
                return rgba(all_frames(gif))
            first = gif.frames[0]
            whole = (0, 0, *gif.canvas)
            plain = first.code_size >= 2 and not first.cut
            if (
                plain
                and first.box == whole
                and first.table
                and image.size == gif.canvas
                and image.tile
                and image.tile[0][1] == whole
            ):
                try:
                    return rgba(image)
                except DamagedImage:
                    pass  # Codes without their end, for instance.
            return rgba(one_frame(gif, animated=animated))
        except UnreadableImage:
            raise
        except DAMAGED as error:
            raise ValueError(f"GIF decoding failed where no file is known to reach: {error}") from error

    return EncodedImage(canvas, rows, work=frames * FILTERED_PIXEL_WORK)


def _several_frames(image: Image.Image, frames: int) -> bool:
    """Whether Pillow finds a second frame; where it cannot read on, whether ``frames`` that GDI+ reads are several."""
    try:
        return getattr(image, "is_animated", False)
    except DAMAGED:
        return frames > 1
