"""Files of any kind that opens, packed by gzip or by COMPRESS.EXE of MS-DOS and Windows 3."""

import gzip
import os
import random
import time
import tracemalloc
import zlib
from contextlib import suppress
from io import BytesIO
from struct import pack

import pytest
import test_spool
import test_spool_list
import test_wrapped
from PIL import Image, UnidentifiedImageError
from test_spool import METAFILE, shown, spooled
from test_wrapped import CASES, EMF, ENHMETAFILE, FILES, IDS, METAFILEPICT, NT, PLACEABLE, WMF, clp, ole1, pict16

from pillow_wmf import FormatError, Limits, Metafile, Recorder, render, unpacking
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.plugin import EmfImageFile, WmfImageFile
from pillow_wmf.signatures import is_packed

SZDD, SZ, KWAJ = b"SZDD\x88\xf0\x27\x33", b"SZ \x88\xf0\x27\x33\xd1", b"KWAJ\x88\xf0\x27\xd1"


def matches(data, longest):
    """The literals and the matches, as a length and a distance, that a simple packer finds for data."""
    seen, at = {}, 0
    while at < len(data):
        place = seen.get(data[at : at + 3], -4096)
        length = 0
        if at - place < 4096 - 18:
            while length < min(longest, len(data) - at) and data[place + length] == data[at + length]:
                length += 1
        step = length if length >= 3 else 1
        yield (step, at - place) if length >= 3 else data[at]
        for passed in range(at, at + step):
            seen[data[passed : passed + 3]] = passed
        at += step


def lzss(data, start):
    out, group, flags, place = bytearray(), b"", 0, start
    for index, item in enumerate(matches(data, 18)):
        if isinstance(item, int):
            flags |= 1 << index % 8
            group += bytes([item])
            place += 1
        else:
            length, distance = item
            source = (place - distance) % 4096
            group += bytes([source & 255, source >> 4 & 0xF0 | length - 3])
            place += length
        if index % 8 == 7:
            out += bytes([flags]) + group
            group, flags = b"", 0
    return bytes(out + bytes([flags]) + group if group else out)


def szdd(data, size=None):
    return SZDD + b"AF" + pack("<I", len(data) if size is None else size) + lzss(data, 4096 - 16)


def sz(data, size=None):
    return SZ + pack("<I", len(data) if size is None else size) + lzss(data, 4096 - 18)


def kwaj(method, stream, flags=0, fields=b""):
    return KWAJ + pack("<3H", method, 14 + len(fields), flags) + fields + stream


def bit_bytes(bits):
    bits += "0" * (-len(bits) % 8)
    return int("1" + bits, 2).to_bytes(len(bits) // 8 + 1, "big")[1:]


SYMBOLS = 16, 16, 32, 64, 256


def written_lengths(lengths, kind):
    """The lengths of the codes of symbols, in one of the four forms."""
    if kind == 0:
        return ""
    if kind == 3:
        return "".join(f"{length:04b}" for length in lengths)
    bits = f"{lengths[0]:04b}"
    for before, length in zip(lengths, lengths[1:], strict=False):
        if kind == 1:
            bits += {0: "0", 1: "10"}.get(length - before, f"11{length:04b}")
        else:
            bits += {-1: "00", 0: "01", 1: "10"}.get(length - before, f"11{length:04b}")
    return bits


def codes(lengths):
    found, code, before = {}, 0, 0
    for length, symbol in sorted((length, symbol) for symbol, length in enumerate(lengths)):
        code <<= length - before
        found[symbol] = f"{code:0{length}b}"
        code, before = code + 1, length
    return found


def huffman(data, kind=0):
    """KWAJ's method 3. Codes of a single length are the only ones for form 0; the others get some shorter ones."""
    tables = []
    for count in SYMBOLS:
        size = count.bit_length() - 1
        # Half of the first quarter, each a bit shorter, and as many of the last one, each a bit longer.
        eighth = count // 8
        lengths = [size - 1] * eighth + [size] * (count - 3 * eighth) + [size + 1] * (2 * eighth)
        tables.append([size] * count if kind == 0 else lengths)
    bits = f"{kind:04b}" * 5 + "0000" + "".join(written_lengths(lengths, kind) for lengths in tables)
    first, after_run, runs, distances, literals = map(codes, tables)
    lengths, run = first, []

    def flushed():
        nonlocal lengths, run
        out = ""
        while run:
            part, run = run[:32], run[32:]
            out += first[0] + runs[len(part) - 1] + "".join(literals[byte] for byte in part)
            lengths = first if len(part) == 32 else after_run
        return out

    pieces = []
    for item in matches(data, 17):
        if isinstance(item, int):
            run.append(item)
            continue
        pieces.append(flushed())
        length, distance = item
        pieces.append(lengths[length - 2] + distances[distance >> 6] + f"{distance & 63:06b}")
        lengths = first
    return kwaj(3, bit_bytes(bits + "".join(pieces) + flushed()))


def mszip(data, block=1 << 15):
    out, before = b"", b""
    for at in range(0, len(data), block):
        packer = zlib.compressobj(9, zlib.DEFLATED, -15, zdict=before)
        content = packer.compress(data[at : at + block]) + packer.flush()
        out += pack("<H", len(content) + 2) + b"CK" + content
        before = data[: at + block][-(1 << 15) :]
    return kwaj(4, out + bytes(2))


FIELDS = pack("<IHH3s", 99, 0, 3, b"any") + b"LOGO\0WM_\0" + pack("<H", 4) + b"text"
PACKED = {
    "gzip": gzip.compress,
    "SZDD": szdd,
    "SZDD of a size that lies": lambda data: szdd(data, 0xFFFFFFFF),
    "SZDD of no size": lambda data: szdd(data, 0),
    "SZ": sz,
    "KWAJ stored": lambda data: kwaj(0, data),
    "KWAJ with every field": lambda data: kwaj(0, data, 63, FIELDS),
    "KWAJ inverted": lambda data: kwaj(1, bytes(byte ^ 0xFF for byte in data)),
    "KWAJ LZSS": lambda data: kwaj(2, lzss(data, 4096 - 18)),
    "KWAJ MSZIP": mszip,
    "KWAJ MSZIP in small blocks": lambda data: mszip(data, 50),
    **{f"KWAJ Huffman {kind}": lambda data, kind=kind: huffman(data, kind) for kind in range(4)},
}
BY_COMPRESS = {name: packer for name, packer in PACKED.items() if name != "gzip"}


def unpacked(data, limits=None):
    return unpacking.unpacked(BytesIO(data), limits or Limits()).read(1 << 30 if limits else 1 << 20)


def test_streams_made_by_hand():
    """By the description of the formats, apart from the packers of these tests."""
    for start, header in ((0xFF0, SZDD + b"A\0" + bytes(4)), (0xFEE, SZ + bytes(4)), (0xFEE, kwaj(2, b""))):
        place = pack("<H", start & 0xFF | (start & 0xF00) << 4)
        # A literal, three more of it, the eight spaces at the start of the window, two literals.
        stream = b"\x19A" + place + b"\0\5BC"
        assert unpacked(header + stream) == b"AAAA" + b" " * 8 + b"BC"
        # From the place that is written next, which has the oldest byte.
        assert unpacked(header + b"\0" + place) == b"   "
    # Codes of a single length: two literals, then a match of three at a distance of two in the code for after a run,
    # then in the other code one of 17 before the start.
    bits = "0000" * 6 + "0000 00001 01010111 01001101" + "0001 000000 000010" + "1111 000001 000000"
    assert unpacked(kwaj(3, bit_bytes(bits.replace(" ", "")))) == b"WMWMW" + b" " * 17
    stored = b"\1" + pack("<HH", 3, 0xFFFC) + b"abc"
    assert unpacked(kwaj(4, pack("<H", 10) + b"CK" + stored + bytes(2) + b"more")) == b"abc"


@pytest.mark.parametrize("packer", PACKED)
def test_everything_comes_out_again(packer):
    noise = random.Random(703)
    words = b"".join(
        noise.choice([b"metafile ", b"window", b"\r\n", b" " * 30, noise.randbytes(5)]) for _ in range(9000)
    )
    for data in (words, noise.randbytes(20_000), b"\0" * 50_000, b"abc" * 9000, b"ab"):
        # The bits after the last may stand for more.
        assert unpacked(PACKED[packer](data)).startswith(data)


@pytest.mark.parametrize("packer", ["SZDD", "KWAJ Huffman 3"])
def test_a_stream_may_give_less_than_it_is_asked_for(packer):
    class Slow(BytesIO):
        def read(self, size=-1):
            return super().read(min(size, 3) if size >= 0 else 3)

    assert unpacking.unpacked(Slow(PACKED[packer](EMF)), Limits()).read(len(EMF)) == EMF


@pytest.mark.parametrize("file", FILES)
@pytest.mark.parametrize("packer", BY_COMPRESS)
def test_a_packed_metafile_is_the_one_inside(packer, file):
    plain, data = FILES[file], PACKED[packer](FILES[file])
    with Image.open(BytesIO(data)) as image, Image.open(BytesIO(plain)) as expected:
        assert (image.format, image.size, image.info) == (expected.format, expected.size, expected.info)
        # Unlike with gzip, there is no type for these.
        assert image.get_format_mimetype() == expected.get_format_mimetype()
        assert shown(image) == shown(expected)
    assert render(data, (60, 50)) == render(plain, (60, 50))
    assert Metafile.from_bytes(data) == Metafile.from_bytes(plain)


@pytest.mark.parametrize("packer", ["gzip", "SZDD", "KWAJ MSZIP"])
@pytest.mark.parametrize(("name", "file", "wrap"), CASES, ids=IDS)
def test_whatever_is_around_a_metafile_may_be_packed(name, file, wrap, packer):
    wrapped = wrap(FILES[file])
    data = PACKED[packer](wrapped)
    with Image.open(BytesIO(data)) as image, Image.open(BytesIO(wrapped)) as expected:
        assert (image.format, image.size, image.info) == (expected.format, expected.size, expected.info)
        assert image.get_format_mimetype() == expected.get_format_mimetype()
        image.load(size=(80, 60)), expected.load(size=(80, 60))
        assert image.tobytes() == expected.tobytes()
    assert render(data, (80, 60)) == render(wrapped, (80, 60))
    assert Metafile.from_bytes(data) == Metafile.from_bytes(FILES[file])


@pytest.mark.parametrize("packer", PACKED)
def test_a_packed_spool_file_has_its_pages(packer):
    data = PACKED[packer](test_spool.FILE)
    with Image.open(BytesIO(data)) as image, Image.open(BytesIO(test_spool.FILE)) as expected:
        assert (image.format, image.n_frames) == ("EMF", 3)
        for page in (0, 2, 1):
            image.seek(page), expected.seek(page)
            assert (image.size, image.info) == (expected.size, expected.info)
            assert shown(image) == shown(expected)
        with pytest.raises(EOFError):
            image.seek(3)
    for page, plain in enumerate(test_spool.PAGES):
        assert render(data, (30, 30), page=page) == render(plain, (30, 30))
    with pytest.raises(EOFError):
        render(data, (9, 9), page=3)
    assert Metafile.from_bytes(data) == Metafile.from_bytes(test_spool.PAGES[0])


def test_a_packed_spool_file_of_one_page_closes(tmp_path):
    path = tmp_path / "a.spl"
    path.write_bytes(gzip.compress(spooled(test_spool.printed(EMF))))
    with Image.open(path) as image:
        image.load()
        assert image.fp is None
        assert (image.n_frames, image.is_animated, image.tell()) == (1, False, 0)
        image.seek(0)
        with pytest.raises(EOFError):
            image.seek(1)


def test_a_packed_list_finds_its_pages_beside_it(tmp_path):
    """The pages themselves are in files of their own, so the list has to be a file too."""
    for name, page in zip(test_spool_list.NAMES, test_spool_list.PAGES, strict=True):
        (tmp_path / name).write_bytes(page)
    for name, packer in PACKED.items():
        data = packer(test_spool_list.FILE)
        path = tmp_path / "D0001.SPL"
        path.write_bytes(data)
        if name.startswith("KWAJ Huffman"):
            continue  # Whether the last bits add a byte, which no list has, is up to the packer.
        with Image.open(path) as image:
            assert image.n_frames == 3, name
            image.seek(1)
            assert shown(image) == test_spool_list.alone(test_spool_list.PAGES[1])
        with pytest.raises(OSError, match="only a file on disk has beside it"):
            Image.open(BytesIO(data))


OTHERS = {
    "text": b"<svg/>" * 100,
    "nothing": b"",
    "a clipboard file with a picture of another kind": clp(NT, (8, bytes(60))),
    "a metafile packed twice": gzip.compress(WMF),
    "an icon": b"\0\0\1\0\1\0\x10\x10\0\0\1\0\x18\0" + bytes(900),
}


@pytest.mark.parametrize("other", OTHERS)
@pytest.mark.parametrize("packer", PACKED)
def test_other_files_are_left_alone(packer, other):
    data = PACKED[packer](OTHERS[other])
    assert test_wrapped.is_refused(data)
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(data))


def test_only_a_whole_header_counts():
    good = [szdd(WMF)[:16], sz(WMF)[:16], *(kwaj(method, WMF)[:16] for method in range(5))]
    assert all(map(is_packed, good))
    others = [
        SZDD + b"B" + szdd(WMF)[9:],
        SZDD[:7] + b"\0" + szdd(WMF)[8:],
        kwaj(5, WMF),
        KWAJ + pack("<3H", 0, 13, 0) + WMF,
        SZDD,
        SZDD + b"A",
        SZ,
        KWAJ,
    ]
    assert not any(is_packed(other[:16]) for other in others)
    for other in others:
        assert test_wrapped.is_refused(other)


@pytest.mark.parametrize("packer", PACKED)
def test_damaged_and_cut_files_give_the_usual_errors(packer):
    noise = random.Random(4)
    data = PACKED[packer](clp(NT, (1, b"text\0"), (METAFILEPICT, pict16(WMF))))
    damaged = [data[:end] for end in range(0, len(data), 5)]
    for _ in range(150):
        at = noise.randrange(len(data))
        damaged.append(data[:at] + noise.randbytes(3) + data[at + 3 :])
    for file in damaged:
        test_wrapped.opened(file)
        with suppress(FormatError, UnsupportedOperation):
            render(file, (9, 9))


# Each a little that unpacks to 40 MB or more, as far as the method can.
LONG_BLOCK = zlib.compress(bytes(1 << 25), 9, wbits=-15)
BOMBS = {
    "gzip": gzip.compress(EMF + bytes(1 << 26)),
    "SZDD": SZDD + b"A\0" + bytes(4) + lzss(EMF, 4096 - 16) + b"\0" + (b"\0\xef" * 8 + b"\0") * 300_000,
    "KWAJ Huffman": kwaj(3, bit_bytes("0000" * 6) + b"\xf0\0" * 2_400_000),
    "KWAJ MSZIP": kwaj(4, mszip(EMF)[14:-2] + (pack("<H", len(LONG_BLOCK) + 2) + b"CK" + LONG_BLOCK) * 2),
}


@pytest.mark.parametrize("bomb", BOMBS)
def test_no_more_is_unpacked_than_the_limit(bomb):
    stream = unpacking.unpacked(BytesIO(BOMBS[bomb]), Limits(max_bytes=1 << 20))
    tracemalloc.start()
    with pytest.raises(ResourceLimitError, match="File byte limit"):
        stream.read(1 << 40)
    assert tracemalloc.get_traced_memory()[1] < 1 << 22
    tracemalloc.stop()
    # What is within the limit can be read all the same.
    stream.seek(0)
    assert len(stream.read(1 << 20)) == 1 << 20
    with pytest.raises(FormatError):
        render(BOMBS[bomb], (9, 9), limits=Limits(max_bytes=1 << 20))
    with suppress(UnidentifiedImageError):
        Image.open(BytesIO(BOMBS[bomb])).close()


@pytest.mark.parametrize("wrap", [bytes, pict16, lambda data: clp(NT, (METAFILEPICT, data)), ole1, None])
def test_the_limit_is_for_all_that_is_unpacked(wrap):
    plain = spooled(test_spool.record(METAFILE, EMF)) if wrap is None else wrap(PLACEABLE)
    for packer in (gzip.compress, szdd):
        data = packer(plain)
        enough, short = Limits(max_bytes=len(plain)), Limits(max_bytes=len(plain) - 1)
        assert render(data, (9, 9), limits=enough) == render(plain, (9, 9))
        Metafile.from_bytes(data, limits=enough)
        for read in (Metafile.from_bytes, lambda data, limits: render(data, (9, 9), limits=limits)):
            with pytest.raises(ResourceLimitError, match="File byte limit"):
                read(data, limits=short)
        with Image.open(BytesIO(data)) as image:
            with pytest.raises(OSError, match="File byte limit"):
                image.load(limits=short)
            image.load(limits=enough)


def test_what_comes_before_a_metafile_counts_for_the_limit(monkeypatch):
    data = gzip.compress(clp(NT, (8, bytes(1 << 21)), (METAFILEPICT, pict16(WMF))))
    with pytest.raises(ResourceLimitError, match="File byte limit"):
        render(data, (9, 9), limits=Limits(max_bytes=1 << 21))
    assert render(data, (9, 9)) == render(WMF, (9, 9))
    # ``Image.open`` takes no limits, so it uses the default ones.
    monkeypatch.setattr("pillow_wmf.wrapped.read.__defaults__", (Limits(max_bytes=1 << 21),))
    for plugin in (WmfImageFile, EmfImageFile):
        with pytest.raises(SyntaxError):
            plugin(BytesIO(data))


def test_pages_past_the_limit_are_not_taken_for_missing(monkeypatch):
    monkeypatch.setattr("pillow_wmf.wrapped.spooled.__defaults__", (Limits(max_bytes=len(test_spool.FILE) - 1),))
    with Image.open(BytesIO(gzip.compress(test_spool.FILE))) as image:
        for act in (lambda: image.n_frames, lambda: image.seek(1)):
            with pytest.raises(OSError, match="File byte limit"):
                act()
        # Those for drawing count from then on.
        image.load(limits=Limits())
        assert image.n_frames == 3
        image.seek(2)
        assert shown(image) == test_spool.alone(test_spool.PAGES[2])


class Counted(BytesIO):
    furthest = 0

    def read(self, size=-1):
        data = super().read(size)
        self.furthest = max(self.furthest, self.tell())
        return data


def test_a_description_is_read_within_the_limit(monkeypatch):
    stream = BytesIO()
    Image.new("L", (3, 3)).save(stream, "EMF", description=("Program", "Title"))
    for plain in stream.getvalue(), spooled(test_spool.record(METAFILE, stream.getvalue())):
        for limit, names in (len(plain), ("Program", "Title")), (plain.index(stream.getvalue()) + 120, None):
            for function in "read", "spooled":
                monkeypatch.setattr(f"pillow_wmf.wrapped.{function}.__defaults__", (Limits(max_bytes=limit),))
            with Image.open(BytesIO(gzip.compress(plain))) as image:
                assert image.info.get("description") == names
                image.load(limits=Limits())


def test_opening_unpacks_only_the_start():
    long = EMF + os.urandom(1 << 20)
    for plain in (
        long,
        spooled(test_spool.record(METAFILE, long)),
        clp(NT, (ENHMETAFILE, long)),
        ole1(PLACEABLE + long),
    ):
        for packer in (gzip.compress, lambda data: kwaj(1, bytes(byte ^ 0xFF for byte in data))):
            stream = Counted(packer(plain))
            Image.open(stream).close()
            assert stream.furthest < 1 << 14


def test_drawing_may_cost_what_the_file_is_worth_as_it_is_stored():
    recorder = Recorder("emf")
    for _ in range(2000):
        recorder.pat_blt(0, 0, 100, 100, rop=0x00550009)
    plain = recorder.to_bytes()
    limits = Limits(max_painted_pixels=2_000_000)
    for wrap in (bytes, lambda data: clp(NT, (ENHMETAFILE, data)), lambda data: spooled(test_spool.record(1, data))):
        render(wrap(plain), (100, 100), limits=limits)
        for packer in (gzip.compress, mszip):
            with pytest.raises(ResourceLimitError, match="Painted pixel limit"):
                render(packer(wrap(plain)), (100, 100), limits=limits)


@pytest.mark.parametrize("packer", ["SZDD", "KWAJ Huffman 1"])
def test_unpacking_a_megabyte_does_not_take_long(packer):
    recorder, noise = Recorder("wmf"), random.Random(1)
    for _ in range(75_000):
        recorder.rectangle(*(noise.randrange(1000) for _ in range(4)))
    plain = recorder.to_bytes()
    data = PACKED[packer](plain)
    start = time.process_time()
    assert unpacked(data, Limits())[: len(plain)] == plain
    # It takes a tenth of this or so.
    assert len(plain) > 1_000_000 and time.process_time() - start < 5
