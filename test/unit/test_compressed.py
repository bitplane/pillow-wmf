"""Compressed metafiles, .wmz and .emz: they are what the files inside them are, in every form that gzip has."""

import gzip
import os
import struct
import tracemalloc
import zlib
from io import BytesIO

import pytest
from PIL import Image, UnidentifiedImageError, WmfImagePlugin

import pillow_wmf.plugin
from pillow_wmf import (
    BitmapData,
    FormatError,
    Limits,
    Metafile,
    PlaceableHeader,
    Recorder,
    compressed,
    emf,
    play,
    render,
    unpacking,
)
from pillow_wmf.binary import ResourceLimitError
from pillow_wmf.emfplus import Graphics

EXTRA, NAME, COMMENT, CHECKSUM = 4, 8, 16, 2


def metafile(kind="EMF", placeable=True, count=1):
    recorder = Recorder(kind.lower())
    for index in range(count):
        recorder.rectangle(2 + index % 7, 3 + index % 5, 40, 30)
    if kind == "WMF" and placeable:
        return recorder.to_bytes(placeable=PlaceableHeader(0, 0, 50, 40, 72))
    return recorder.to_bytes()


def member(data, flags=0, level=6, extra=b"AB\x02\0\0\0", name=b"drawing.emf", comment=b"by hand", wrong=()):
    """One member of a gzip file, with the parts of the header that ``flags`` names, and ``wrong`` ones changed."""
    header = b"\x1f\x8b\x08" + bytes([flags]) + b"\1\2\3\4\0\x0b"
    if flags & EXTRA:
        header += struct.pack("<H", len(extra)) + extra
    if flags & NAME:
        header += name + b"\0"
    if flags & COMMENT:
        header += comment + b"\0"
    if flags & CHECKSUM:
        header += struct.pack("<H", (zlib.crc32(header) + ("header" in wrong)) & 0xFFFF)
    checksum = (zlib.crc32(data) + ("checksum" in wrong)) & 0xFFFFFFFF
    trailer = struct.pack("<II", checksum, len(data) + ("size" in wrong))
    return header + zlib.compress(data, level, wbits=-15) + trailer


def unpacked(stream):
    """What a stream holds, and how many bytes that is stored in."""
    contents = unpacking.unpacked(stream, Limits())
    return contents.read(1 << 20), contents.stored


def pieces(data, size):
    return [data[at : at + size] for at in range(0, len(data), size)]


def flushed(data):
    """A stream that begins anew at each byte, with blocks that are empty in between."""
    packer = zlib.compressobj(wbits=-15)
    body = b"".join(packer.compress(bytes([byte])) + packer.flush(zlib.Z_FULL_FLUSH) for byte in data)
    return compressed.PLAIN_HEADER + body + packer.flush() + struct.pack("<II", zlib.crc32(data), len(data))


FORMS = {
    "gzip": gzip.compress,
    "plain": member,
    "stored": lambda data: member(data, level=0),
    "fastest": lambda data: member(data, level=1),
    "smallest": lambda data: member(data, level=9),
    "flushed": flushed,
    "name": lambda data: member(data, NAME),
    "empty name": lambda data: member(data, NAME | COMMENT, name=b"", comment=b""),
    "long texts": lambda data: member(data, NAME | COMMENT, name=b"n" * 10_000, comment=b"c" * 4096),
    "extra": lambda data: member(data, EXTRA),
    "empty extra": lambda data: member(data, EXTRA, extra=b""),
    "longest extra": lambda data: member(data, EXTRA | NAME, extra=bytes(0xFFFF)),
    "checksum": lambda data: member(data, CHECKSUM),
    "text": lambda data: member(data, 1),
    "everything": lambda data: member(data, 31),
    "two members": lambda data: member(data[:50], 31) + member(data[50:], level=0),
    "a member for each byte": lambda data: b"".join(map(member, pieces(data, 1))),
    "empty members": lambda data: member(b"") * 300 + member(data) + member(b""),
    "zeros after it": lambda data: member(data) + bytes(10_000),
    "zeros between": lambda data: member(data[:9]) + bytes(5000) + member(data[9:]) + b"\0",
    "something else after it": lambda data: member(data) + b"\0\0something else",
    "wrong header checksum": lambda data: member(data, 31, wrong=["header"]),
    "wrong checksum": lambda data: member(data[:99], wrong=["checksum"]) + member(data[99:], wrong=["checksum"]),
    "wrong size": lambda data: member(data, wrong=["size"]),
    "no trailer": lambda data: member(data)[:-8],
}
KINDS = {"placeable": ("WMF", True), "WMF": ("WMF", False), "EMF": ("EMF", True)}


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("form", FORMS)
def test_every_form_is_the_file_inside(form, kind):
    format, placeable = KINDS[kind]
    plain = metafile(format, placeable)
    data = FORMS[form](plain)
    with Image.open(BytesIO(data)) as image, Image.open(BytesIO(plain)) as expected:
        assert type(image) is type(expected) and image.format == format
        assert (image.size, image.info) == (expected.size, expected.info)
        image.load(), expected.load()
        assert image == expected
    assert render(data, (60, 50)) == render(plain, (60, 50))
    assert Metafile.from_bytes(data) == Metafile.from_bytes(plain)
    assert Metafile.from_bytes(data).to_bytes() == plain


def test_a_stream_may_give_less_than_it_is_asked_for():
    class Slow(BytesIO):
        def read(self, size=-1):
            return super().read(min(size, 3) if size >= 0 else 3)

    data = metafile("EMF", count=50)
    assert unpacked(Slow(member(data, 31))) == (data, len(member(data, 31)))


def test_files_are_told_by_what_they_hold(tmp_path):
    for name, format in (("a.emz", "WMF"), ("a.wmz", "EMF"), ("a.emf", "EMF"), ("a", "WMF")):
        (tmp_path / name).write_bytes(member(metafile(format)))
        with Image.open(tmp_path / name) as image:
            assert image.format == format
            assert image.get_format_mimetype() == {"WMF": "image/x-wmz", "EMF": "image/x-emz"}[format]
        with Image.open(tmp_path / name, formats=[format]) as image:
            assert image.format == format
        with pytest.raises(UnidentifiedImageError):
            Image.open(tmp_path / name, formats=[{"WMF": "EMF", "EMF": "WMF"}[format]])


OTHERS = {
    "text": member(b"<svg/>" * 100),
    "nothing": member(b""),
    "a picture": member(b"\x89PNG\r\n\x1a\n" + bytes(100)),
    "a metafile compressed twice": member(member(metafile())),
    "a header alone": member(b"")[:10],
    "a part of a header": member(b"")[:3],
    "a cut name": member(b"", NAME)[:15],
    "damage": member(b"")[:10] + b"\xff" * 100,
    "a flag that has no meaning": member(metafile(), 32),
    "another method": b"\x1f\x8b\x07" + member(metafile())[3:],
}


@pytest.mark.parametrize("other", OTHERS)
def test_other_files_are_left_alone(other):
    with pytest.raises(UnidentifiedImageError):
        Image.open(BytesIO(OTHERS[other]))
    with pytest.raises(FormatError):
        render(OTHERS[other], (9, 9))
    with pytest.raises(FormatError):
        Metafile.from_bytes(OTHERS[other])


def test_other_plugins_get_the_files_that_are_theirs(monkeypatch):
    class Theirs(pillow_wmf.plugin.ImageFile.ImageFile):
        format = "THEIRS"

        def _open(self):
            assert gzip.decompress(self.fp.read()) == b"<svg/>" * 100
            self._size, self._mode = (1, 1), "RGB"

    monkeypatch.setattr(Image, "ID", [*Image.ID, "THEIRS"])
    monkeypatch.setitem(Image.OPEN, "THEIRS", (Theirs, lambda prefix: prefix.startswith(b"\x1f\x8b")))
    with Image.open(BytesIO(OTHERS["text"])) as image:
        assert image.format == "THEIRS"


class Counted(BytesIO):
    furthest = 0

    def read(self, size=-1):
        data = super().read(size)
        self.furthest = max(self.furthest, self.tell())
        return data


@pytest.mark.parametrize("start", [b"", metafile("EMF"), metafile("WMF")])
def test_opening_reads_and_unpacks_only_the_headers(monkeypatch, start):
    sizes = []
    original = compressed.inflated

    def inflated(inflater, piece):
        for content in original(inflater, piece):
            sizes.append(len(content))
            yield content
        return inflater.eof

    monkeypatch.setattr(compressed, "inflated", inflated)
    stream = Counted(member(start + os.urandom(1 << 20)))
    if start:
        Image.open(stream).close()
    else:
        with pytest.raises(UnidentifiedImageError):
            Image.open(stream)
    assert stream.furthest <= 2 * compressed.PIECE
    assert 0 < max(sizes) <= compressed.STEP


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("level", [0, 9])
def test_a_cut_file_is_as_good_as_what_is_left_of_the_one_inside(kind, level):
    plain = metafile(*KINDS[kind], count=20)
    data = member(plain, level=level)

    def picture(data):
        try:
            with Image.open(BytesIO(data)) as image:
                image.load()
                return image.size, image.tobytes()
        except OSError as error:
            return type(error)

    drawn = set()
    for end in range(len(data)):
        inside = zlib.decompressobj(-15).decompress(data[10:end])
        drawn.add(picture(data[:end]))
        assert picture(data[:end]) == picture(inside)
    assert picture(plain) in drawn and UnidentifiedImageError in drawn


def test_what_comes_before_the_damage_counts():
    plain = metafile("EMF", count=500)
    at = len(member(plain, level=0)) // 2
    packer = zlib.compressobj(wbits=-15)
    head = packer.compress(plain[:at]) + packer.flush(zlib.Z_FULL_FLUSH)
    # A block of the kind that doesn't exist.
    data = compressed.PLAIN_HEADER + head + b"\x07" + bytes(100)
    assert unpacked(BytesIO(data))[0] == plain[:at]
    left = Metafile.from_bytes(data, stop_at_invalid_size=True)
    assert left == Metafile.from_bytes(plain[:at], stop_at_invalid_size=True) and len(left.records) > 200


@pytest.mark.parametrize("kind", ["WMF", "EMF"])
def test_the_limit_is_for_the_unpacked_bytes(kind):
    plain = metafile(kind, count=1000)
    data = member(plain[:100]) + member(plain[100:])
    assert len(data) < len(plain) // 10
    enough, short = Limits(max_bytes=len(plain)), Limits(max_bytes=len(plain) - 1)
    with Image.open(BytesIO(data)) as image:
        with pytest.raises(OSError, match="File byte limit"):
            image.load(limits=short)
        image.load(limits=enough)
    assert render(data, (9, 9), limits=enough) == render(plain, (9, 9))
    assert Metafile.from_bytes(data, limits=enough) == Metafile.from_bytes(plain)
    for read in (Metafile.from_bytes, lambda data, limits: render(data, (9, 9), limits=limits)):
        with pytest.raises(ResourceLimitError, match="File byte limit"):
            read(data, limits=short)


def test_no_more_is_unpacked_than_the_limit():
    data = member(metafile("EMF") + bytes(1 << 28))
    tracemalloc.start()
    with pytest.raises(ResourceLimitError):
        render(data, (9, 9), limits=Limits(max_bytes=1 << 20))
    assert tracemalloc.get_traced_memory()[1] < 1 << 23
    tracemalloc.stop()


@pytest.mark.parametrize("kind", ["WMF", "EMF"])
def test_drawing_may_cost_what_the_file_is_worth_as_it_is_stored(kind):
    class Canvas(Graphics):
        def extend_limits(self, size):
            sizes.append(size)

    plain = metafile(kind, count=1000)
    data = member(plain[:99], NAME) + member(plain[99:])
    without_placeable = len(plain) - (22 if kind == "WMF" else 0)
    for source, size in ((plain, len(plain)), (data, len(data)), (data + bytes(500), len(data))):
        read, sizes = Metafile.from_bytes(source), []
        assert read.byte_count == size
        # GDI+ reads the bytes of a WMF again.
        play(read, Canvas(10, 10), strict=True)
        assert sizes == [min(size, without_placeable)]


def test_a_small_file_does_not_get_the_allowance_of_the_large_one_inside():
    recorder = Recorder("emf")
    for _ in range(2000):
        recorder.pat_blt(0, 0, 100, 100, rop=0x00550009)
    plain = recorder.to_bytes()
    size, options = (100, 100), {"limits": Limits(max_painted_pixels=2_000_000)}
    render(plain, size, **options)
    for playback in ("gdi", "gdi+"):
        with pytest.raises(ResourceLimitError, match="Painted pixel limit"):
            render(member(plain), size, playback=playback, **options)


@pytest.mark.parametrize("data", [b"", b"abc", bytes(100_000), os.urandom(5000)])
def test_what_is_packed_unpacks(data):
    packed = compressed.packed(data)
    assert gzip.decompress(packed) == data == unpacked(BytesIO(packed))[0]
    assert packed[:10] == b"\x1f\x8b\x08\0\0\0\0\0\0\xff"


SAVED = [
    ("a.wmz", {}, "WMF", True),
    ("a.emz", {}, "EMF", True),
    ("a.EMZ", {}, "EMF", True),
    ("a.emz", {"format": "WMF"}, "WMF", True),
    ("a.wmz", {"format": "EMF"}, "EMF", True),
    ("a.emf", {}, "EMF", False),
    ("a.dat", {"format": "EMF"}, "EMF", False),
    ("a.wmf", {"compressed": True}, "WMF", True),
    ("a.dat", {"format": "WMF", "compressed": True}, "WMF", True),
    ("a.emz", {"compressed": False}, "EMF", False),
]


@pytest.mark.parametrize("stream", ["path", "bytes", "file"])
@pytest.mark.parametrize(("name", "options", "format", "is_compressed"), SAVED)
def test_the_name_or_an_option_says_whether_a_file_is_compressed(
    tmp_path, stream, name, options, format, is_compressed
):
    path = tmp_path / name
    picture = Image.linear_gradient("L").resize((30, 20))
    if stream == "file":
        with path.open("wb") as file:
            picture.save(file, **options)
    else:
        picture.save(path if stream == "path" else os.fsencode(path), **options)
    data = path.read_bytes()
    assert data.startswith(b"\x1f\x8b") == is_compressed
    plain = BytesIO()
    picture.save(plain, format)
    assert (gzip.decompress(data) if is_compressed else data) == plain.getvalue()
    with Image.open(path) as image:
        assert image.format == format
        assert image.convert("L").tobytes() == picture.tobytes()


@pytest.mark.parametrize("format", ["WMF", "EMF"])
def test_a_stream_without_a_name_is_compressed_when_asked_for(format):
    picture = Image.new("RGB", (30, 20), (1, 2, 3))
    saved = {}
    for option in (None, False, True):
        stream = BytesIO()
        picture.save(stream, format, compressed=option)
        saved[option] = stream.getvalue()
    assert saved[None] == saved[False] == gzip.decompress(saved[True])


def test_an_opened_file_is_saved_over_itself(tmp_path):
    path = tmp_path / "a.emz"
    path.write_bytes(member(metafile("EMF"), NAME))
    with Image.open(path) as image:
        before = image.convert("RGB").tobytes()
        image.save(path)
    with Image.open(path) as image:
        assert image.convert("RGB").tobytes() == before
    # As for a plain file, it is written by the format alone where there is no name.
    stream = BytesIO()
    with Image.open(path) as image:
        image.save(stream, image.format)
    assert emf.accepts(stream.getvalue())


def test_a_handler_of_the_application_gets_the_name(monkeypatch, tmp_path):
    class Handler:
        def save(self, image, stream, filename):
            stream.write(os.path.basename(os.fsencode(filename)))

    monkeypatch.setattr(WmfImagePlugin.WmfStubImageFile, "_handler", Handler())
    Image.new("L", (3, 3)).save(tmp_path / "a.emz")
    assert (tmp_path / "a.emz").read_bytes() == b"a.emz"


def test_a_picture_that_compresses_well_draws():
    recorder = Recorder("emf")
    source = BitmapData.from_image(Image.new("RGB", (2000, 1500), (9, 8, 7)))
    recorder.stretch_dib(0, 0, 400, 300, 0, 0, 2000, 1500, source=source, color_usage=0, rop=0x00CC0020)
    plain = recorder.to_bytes()
    data = member(plain, level=9)
    assert len(data) < len(plain) // 500
    assert render(data, (400, 300)) == render(plain, (400, 300))
