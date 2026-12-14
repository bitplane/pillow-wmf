"""Bounded RLE4/RLE8 command decoding in bottom-up storage coordinates."""


def decode_rle(data, width, height, depth, *, clip_spans=None):
    """Decode storage rows, optionally clipped during the native scan transfer.

    ``clip_spans(y)`` supplies disjoint half-open intervals in storage coordinates.
    Encoded RLE4 runs restart at their high nibble after left clipping; absolute
    runs retain their source phase. Clipping an already decoded bitmap differs.

    As natively, pixels a run or delta places past the right edge are dropped
    without wrapping, and the stream ends at an end-of-bitmap command, the
    row past the top, a truncated command or the end of the data.
    """
    if depth not in (4, 8) or width <= 0 or height <= 0:
        raise ValueError("RLE requires positive dimensions and 4/8-bit pixels")
    output = bytearray(width * height)
    coverage = bytearray(width * height)
    x = y = cursor = 0

    def take(count):
        nonlocal cursor
        if cursor + count > len(data):
            return None
        value = data[cursor : cursor + count]
        cursor += count
        return value

    while (command := take(2)) is not None:
        count, value = command
        encoded = bool(count)
        if count:
            if depth == 8:
                values = bytes((value,)) * count
            else:
                pair = bytes((value >> 4, value & 15))
                values = (pair * ((count + 1) // 2))[:count]
        elif value == 0:
            x, y = 0, y + 1
            if y >= height:
                break
            continue
        elif value == 1:
            break
        elif value == 2:
            if (delta := take(2)) is None:
                break
            x, y = x + delta[0], y + delta[1]
            if y >= height:
                break
            continue
        else:
            count = value
            size = (count * depth + 7) // 8
            if (literal := take((size + 1) & ~1)) is None:
                break
            if depth == 8:
                values = literal[:count]
            else:
                values = bytes(nibble for byte in literal for nibble in (byte >> 4, byte & 15))[:count]
        spans = ((0, width),) if clip_spans is None else clip_spans(y)
        for left, right in spans:
            left, right = max(x, left), min(x + count, right)
            if left >= right:
                continue
            source_offset = 0 if encoded else left - x
            start, stop = y * width + left, y * width + right
            output[start:stop] = values[source_offset : source_offset + right - left]
            coverage[start:stop] = b"\1" * (right - left)
        x += count
    return output, coverage


def truncate_rle(data, depth, rows):
    """The commands of an RLE stream that fall in its first ``rows`` lines, ended there.

    Native band transfers decode a compressed DIB's stream into the band's
    own lines and stop once it leaves them.
    """
    cursor, y = 0, 0
    while cursor + 2 <= len(data):
        count, value = data[cursor], data[cursor + 1]
        if count or value > 2:
            size = 2 if count else 2 + (((value * depth + 7) // 8 + 1) & ~1)
        elif value == 0:
            y += 1
            size = 2
        elif value == 1:
            return data[: cursor + 2]
        else:
            if cursor + 4 > len(data):
                break
            y += data[cursor + 3]
            size = 4
        if y >= rows:
            return data[:cursor] + b"\0\1"
        cursor += size
    return data
