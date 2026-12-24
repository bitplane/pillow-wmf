"""Bounded RLE4/RLE8 command decoding in bottom-up storage coordinates."""


def rle_commands(data, depth):
    """Each whole command of a stream, as (start, end, first byte, second byte).

    The stream ends before literal pixels that are not all there, or a delta without its offsets. The byte that pads
    literal pixels may be missing, and the command's end then lies one byte past the data's.
    """
    at = 0
    while at + 2 <= len(data):
        count, value = data[at], data[at + 1]
        end = at + 2
        if not count and value > 1:
            end += 2 if value == 2 else (value * depth + 7) // 8
            if end > len(data):
                return
            end += (end - at) % 2
        yield at, end, count, value
        at = end


def decode_rle(data, width, height, depth, *, clip_spans=None, whole_bytes=False):
    """Decode storage rows, optionally clipped during the native scan transfer.

    ``clip_spans(y)`` supplies disjoint half-open intervals in storage coordinates.
    Encoded RLE4 runs restart at their high nibble after left clipping; absolute
    runs retain their source phase. Clipping an already decoded bitmap differs.

    As natively, pixels a run or delta places past the right edge are dropped
    without wrapping, and the stream ends at an end-of-bitmap command, the
    row past the top, a truncated command or the end of the data.

    With ``whole_bytes``, RLE4 pixels are stored in pairs. One that has no other
    to its right, or only some past the edge, is lost if the data ends in its
    row, unless that is in a delta.
    """
    if depth not in (4, 8) or width <= 0 or height <= 0:
        raise ValueError("RLE requires positive dimensions and 4/8-bit pixels")
    output = bytearray(width * height)
    coverage = bytearray(width * height)
    x = y = end = 0
    unpaired = None
    for at, end, count, value in rle_commands(data, depth):
        encoded = bool(count)
        if count:
            if depth == 8:
                values = bytes((value,)) * count
            else:
                pair = bytes((value >> 4, value & 15))
                values = (pair * ((count + 1) // 2))[:count]
        elif value == 1:
            break
        elif value in (0, 2):
            x, y = (x + data[at + 2], y + data[at + 3]) if value else (0, y + 1)
            unpaired = None
            if y >= height:
                break
            continue
        else:
            count, values = value, data[at + 2 : end]
            if depth == 4:
                values = bytes(nibble for byte in values for nibble in (byte >> 4, byte & 15))
            values = values[:count]
        spans = ((0, width),) if clip_spans is None else clip_spans(y)
        for left, right in spans:
            left, right = max(x, left), min(x + count, right)
            if left >= right:
                continue
            source_offset = 0 if encoded else left - x
            start, stop = y * width + left, y * width + right
            output[start:stop] = values[source_offset : source_offset + right - left]
            coverage[start:stop] = b"\1" * (right - left)
        if x < width:
            last = min(x + count, width) - 1
            unpaired = None if last % 2 else y * width + last
        x += count
    else:
        if whole_bytes and depth == 4 and unpaired is not None and not data.startswith(b"\0\2", end):
            output[unpaired] = coverage[unpaired] = 0
    return output, coverage


def truncate_rle(data, depth, rows):
    """The commands of an RLE stream that fall in its first ``rows`` lines, ended there.

    Native band transfers decode a compressed DIB's stream into the band's
    own lines and stop once it leaves them.
    """
    y = 0
    for at, end, count, value in rle_commands(data, depth):
        if count or value > 2:
            continue
        if value == 1:
            return data[:end]
        y += data[at + 3] if value else 1
        if y >= rows:
            return data[:at] + b"\0\1"
    return data
