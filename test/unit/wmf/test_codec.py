import struct
from dataclasses import replace

import pytest

from pillow_wmf import FormatError, Limits, PlaceableHeader
from pillow_wmf.wmf import RECORD_CLASSES, Metafile, RecordType, UnknownRecord, bitmaps, fixed, variable
from pillow_wmf.wmf.binary import Reader, ResourceLimitError
from pillow_wmf.wmf.objects import BitmapData, Font, Palette, Region, Scan
from pillow_wmf.wmf.records import FixedRecord

# Hand-specified file independent of the writer/schema: header, MoveTo(2,-3), EOF.
MINIMAL_LINE = bytes.fromhex("0100 0900 0003 11000000 0000 05000000 000005000000 1402 fdff 020003000000 0000")
DIB = BitmapData(
    "dib",
    bytes.fromhex("28000000 01000000 01000000 0100 1800 00000000 0400000000000000 00000000 00000000 00000000 0000ff00"),
)


def examples():
    for cls in RECORD_CLASSES.values():
        if issubclass(cls, FixedRecord):
            yield cls(**dict.fromkeys(cls.fields, 0))
    yield variable.Polygon(((1, -2), (3, 4)))
    yield variable.Polyline(((1, -2), (3, 4)))
    yield variable.PolyPolygon((((1, 2), (3, 4)), (), ((5, 6),)))
    yield variable.TextOut(10, -20, b"a\x00b", b"\xa5")
    yield variable.ExtTextOut(1, 2, b"abc", 6, (1, 2, 3, 4), (5, 6, 7), b"\xa5")
    yield variable.CreateFontIndirect(Font(height=-12, face_name=b"Example\0" + bytes(24)))
    yield variable.CreatePalette(Palette(entries=((255, 0, 0, 1),)))
    yield variable.AnimatePalette(Palette(0, ((0, 255, 0, 1),)))
    yield variable.SetPalEntries(Palette(0, ((0, 0, 255, 0),)))
    yield variable.CreateRegion(Region((0, 0, 10, 10), (Scan(0, 10, (0, 10)),)))
    yield variable.CreatePatternBrush(BitmapData("pattern16", bytes(34)))
    yield variable.DibCreatePatternBrush(5, 0, DIB)
    yield variable.Escape(0x7777, b"odd", b"\xa5")
    for cls in (bitmaps.BitBlt, bitmaps.DibBitBlt, bitmaps.StretchBlt, bitmaps.DibStretchBlt):
        yield cls(1, 2, 3, 4, 5, 6, 0x005A0049, reserved=0xABCD)
        source = DIB if cls.bitmap_format == "dib" else BitmapData("bitmap16", bytes(12))
        yield cls(1, 2, 3, 4, 5, 6, 0x00CC0020, source)
    yield bitmaps.SetDibToDev(1, 2, 3, 4, 5, 6, 0, 1, 0, DIB)
    yield bitmaps.StretchDib(1, 2, 3, 4, 5, 6, 7, 8, 0x00CC0020, 0, DIB)


CASES = tuple(examples())


def test_independent_input_and_output():
    parsed = Metafile.from_bytes(MINIMAL_LINE)
    move, eof = parsed.records
    assert isinstance(move, fixed.MoveTo)
    assert (move.x, move.y) == (2, -3)
    assert isinstance(eof, fixed.Eof)
    assert parsed.to_bytes() == MINIMAL_LINE
    assert Metafile.build([fixed.MoveTo(y=-3, x=2)]).to_bytes() == MINIMAL_LINE


def test_inventory_has_every_record_and_test_case():
    assert len(RecordType) == 70
    assert set(RECORD_CLASSES) == set(RecordType)
    assert {case.kind for case in CASES} == set(RecordType)


@pytest.mark.parametrize("record", CASES, ids=lambda record: type(record).__name__)
def test_record_round_trip(record):
    original = Metafile.build([record]).to_bytes()
    parsed = Metafile.from_bytes(original)
    assert type(parsed.records[0]) is type(record)
    assert parsed.records[0].payload() == record.payload()
    assert parsed.to_bytes() == original


@pytest.mark.parametrize("length", range(len(MINIMAL_LINE)))
def test_truncated_file_is_rejected(length):
    with pytest.raises(FormatError):
        Metafile.from_bytes(MINIMAL_LINE[:length])


@pytest.mark.parametrize("word_count", [0, 1, 2, 0xFFFFFFFF])
def test_invalid_record_length(word_count):
    bad = MINIMAL_LINE[:18] + struct.pack("<I", word_count) + MINIMAL_LINE[22:]
    with pytest.raises(FormatError, match="record size"):
        Metafile.from_bytes(bad)


def test_unknown_and_noncanonical_records_are_preserved():
    source = Metafile.build(
        [
            UnknownRecord(0xABFE, b"\xa5\x00"),
            fixed.MoveTo(y=-1, x=2, wire_function=0xFF14, trailing=b"\xad\xde"),
        ]
    )
    # build computes canonical accounting but ordinary output keeps wire words.
    data = source.to_bytes() + b"file trailer"
    parsed = Metafile.from_bytes(data)
    assert parsed.to_bytes() == data
    assert parsed.records[1].wire_function == 0xFF14
    assert parsed.records[1].trailing == b"\xad\xde"


def test_placeable_checksum_and_stream_size():
    file = Metafile.build([fixed.MoveTo(y=2, x=1)], placeable=PlaceableHeader(-10, -20, 100, 200))
    data = file.to_bytes()
    assert len(data) == file.header.size * 2 + 22
    assert Metafile.from_bytes(data).to_bytes() == data
    corrupted = data[:20] + bytes([data[20] ^ 1]) + data[21:]
    assert Metafile.from_bytes(corrupted).to_bytes() == corrupted
    assert Metafile.from_bytes(corrupted).to_bytes(canonical=True) == data
    assert Metafile.from_bytes(data, validate_checksum=True).to_bytes() == data
    with pytest.raises(FormatError, match="checksum"):
        Metafile.from_bytes(corrupted, validate_checksum=True)
    assert PlaceableHeader(-10, -20, 100, 200).checksum_valid  # One that is worked out when written.


def test_a_placeable_header_without_a_unit_is_kept():
    """It gives the picture no size, but GDI+ loads and draws the file."""
    data = Metafile.build([], placeable=PlaceableHeader(0, 0, 100, 200, 0)).to_bytes()
    read = Metafile.from_bytes(data, validate_checksum=True)
    assert read.placeable.inch == 0
    assert read.to_bytes() == read.to_bytes(canonical=True) == data


@pytest.mark.parametrize("placeable", [None, PlaceableHeader(-10, -20, 100, 200)])
@pytest.mark.parametrize("extra_words", [11, 8196, 0xFFFFFFFF - 17])
@pytest.mark.parametrize("trailing", [b"", b"\xa5\x5a"])
def test_overstated_stream_size_preserves_complete_records_and_metadata(placeable, extra_words, trailing):
    # Native corpus files include both placeable-header accounting errors (+22
    # bytes) and much larger overstatements. Neither implies truncated records.
    prefix = placeable.to_bytes() if placeable else b""
    data = bytearray(prefix + MINIMAL_LINE + trailing)
    struct.pack_into("<I", data, len(prefix) + 6, 17 + extra_words)
    data = bytes(data)
    parsed = Metafile.from_bytes(data)
    assert parsed.records == Metafile.from_bytes(MINIMAL_LINE).records
    assert parsed.header.size == 17 + extra_words
    assert parsed.trailing == trailing
    assert parsed.to_bytes() == data
    assert parsed.to_bytes(canonical=True) == prefix + MINIMAL_LINE + trailing


@pytest.mark.parametrize("length", range(18, len(MINIMAL_LINE)))
def test_overstated_size_does_not_allow_truncated_records_or_missing_eof(length):
    data = bytearray(MINIMAL_LINE[:length])
    struct.pack_into("<I", data, 6, 0xFFFFFFFF)
    with pytest.raises(FormatError):
        Metafile.from_bytes(bytes(data))


@pytest.mark.parametrize("word_count", [0, 9, 11, 12, 16])
def test_understated_size_does_not_override_record_stream_and_eof(word_count):
    data = bytearray(MINIMAL_LINE)
    struct.pack_into("<I", data, 6, word_count)
    parsed = Metafile.from_bytes(bytes(data))
    assert parsed.records == Metafile.from_bytes(MINIMAL_LINE).records
    assert parsed.to_bytes() == bytes(data)


def test_canonical_output_recalculates_metadata_after_edit():
    file = Metafile.from_bytes(MINIMAL_LINE)
    edited = replace(file, records=(variable.TextOut(1, 2, b"longer text"), fixed.Eof()))
    canonical = edited.to_bytes(canonical=True)
    parsed = Metafile.from_bytes(canonical)
    assert parsed.header.size * 2 == len(canonical)
    assert parsed.header.max_record == len(parsed.records[0].to_bytes()) // 2


def test_only_the_size_of_a_file_is_limited():
    size = len(MINIMAL_LINE)
    assert Metafile.from_bytes(MINIMAL_LINE, limits=Limits(max_bytes=size)).byte_count == size
    with pytest.raises(ResourceLimitError, match="byte limit"):
        Metafile.from_bytes(MINIMAL_LINE, limits=Limits(max_bytes=size - 1))


def assert_opaque(function, payload):
    """The record decodes without effect, round-trips, and hides nothing after it."""
    data = Metafile.build([UnknownRecord(function, payload), fixed.MoveTo(1, 2)]).to_bytes()
    parsed = Metafile.from_bytes(data)
    assert parsed.records[0] == UnknownRecord(function, payload)
    assert (parsed.records[1].y, parsed.records[1].x) == (1, 2)
    assert parsed.to_bytes() == data


@pytest.mark.parametrize("payload", [bytes.fromhex("0000"), bytes.fromhex("0100 0300 feff")])
def test_short_polygon_is_structurally_valid_and_round_trips(payload):
    # Independent wire payloads: empty and one-point polygons are representable
    # records even though they cannot enclose an area.
    data = Metafile.build([UnknownRecord(RecordType.POLYGON, payload)]).to_bytes()
    parsed = Metafile.from_bytes(data)
    assert isinstance(parsed.records[0], variable.Polygon)
    assert parsed.records[0].points == (() if payload == b"\x00\x00" else ((3, -2),))
    assert parsed.to_bytes() == data
    assert parsed.to_bytes(canonical=True) == data


@pytest.mark.parametrize("payload", [bytes.fromhex("ffff"), bytes.fromhex("0100 0300")])
def test_polygon_with_missing_points_has_no_effect(payload):
    assert_opaque(RecordType.POLYGON, payload)


def test_scan_ignores_its_repeated_count_and_an_unpaired_endpoint():
    assert Scan.read(Reader(bytes.fromhex("0200 0000 0100 0000 0100 0400"))) == Scan(0, 1, (0, 1))
    assert Scan.read(Reader(bytes.fromhex("0300 0000 0100 0000 0100 0900 0300"))) == Scan(0, 1, (0, 1))
    with pytest.raises(FormatError, match="endpoint count"):
        Scan.read(Reader(bytes.fromhex("0280 0000 0100 0000 0100 0280")))


def test_missing_eof():
    data = bytearray(MINIMAL_LINE[:-6])
    struct.pack_into("<I", data, 6, len(data) // 2)
    with pytest.raises(FormatError, match="Missing EOF"):
        Metafile.from_bytes(bytes(data))


@pytest.mark.parametrize("bad", ["0000 0000 0201", "0200 0000 0201", "0200 0000 0000", "0000 0000 1b04 0102"])
def test_records_may_end_at_one_too_small_for_its_header(bad):
    end = len(MINIMAL_LINE) - 6
    data = MINIMAL_LINE[:end] + bytes.fromhex(bad) + bytes.fromhex("0000 0000 0000")
    with pytest.raises(FormatError, match=f"Invalid record size at byte {end}"):
        Metafile.from_bytes(data)
    metafile = Metafile.from_bytes(data, stop_at_invalid_size=True)
    assert metafile.stopped_at == end
    assert tuple(metafile.records) == tuple(Metafile.from_bytes(MINIMAL_LINE).records)[:-1]
    assert metafile.to_bytes() == data
    assert isinstance(Metafile.from_bytes(metafile.to_bytes(canonical=True)).records[-1], fixed.Eof)


@pytest.mark.parametrize("bad", ["0100 0000 0201", "0200 0000 0201", "00100000 0201", "ffffffff 0201"])
def test_a_file_without_an_end_is_refused(bad):
    data = MINIMAL_LINE[:-6] + bytes.fromhex(bad)
    with pytest.raises(FormatError, match="Invalid record size"):
        Metafile.from_bytes(data, stop_at_invalid_size=True)


@pytest.mark.parametrize(
    "record", [fixed.MoveTo(32768, 0), UnknownRecord(0xFFFF, b"x"), variable.TextOut(0, 0, b"x", b"")]
)
def test_writer_rejects_unrepresentable_fields(record):
    with pytest.raises(ValueError):
        record.to_bytes()


def test_opaque_payloads_are_not_claimed_as_decoded_bitmaps():
    record = variable.DibCreatePatternBrush(5, 0, BitmapData("dib", b"\x00\x00"))
    parsed = Metafile.from_bytes(Metafile.build([record]).to_bytes())
    assert parsed.records[0].bitmap == BitmapData("dib", b"\x00\x00")


@pytest.mark.parametrize(
    ("record", "hex_bytes"),
    [
        (fixed.CreatePenIndirect(4, -2, 0, 0x00332211), "08000000 fa02 0400 feff 0000 11223300"),
        (fixed.CreateBrushIndirect(2, 0x00332211, 4), "07000000 fc02 0200 11223300 0400"),
        (fixed.Rectangle(bottom=4, right=3, top=2, left=1), "07000000 1b04 0400 0300 0200 0100"),
        (fixed.ScaleWindowExt(4, 3, 2, 1), "07000000 1004 0400 0300 0200 0100"),
        (variable.TextOut(1, -2, b"abc"), "08000000 2105 0300 61626300 feff 0100"),
        (variable.Polygon(((1, -2), (3, -4))), "08000000 2403 0200 0100 feff 0300 fcff"),
        (variable.Escape(0x7777, b"abc"), "07000000 2606 7777 0300 61626300"),
    ],
)
def test_independent_record_layouts(record, hex_bytes):
    assert record.to_bytes() == bytes.fromhex(hex_bytes)
    file = Metafile.build([record])
    # Substitute literal record bytes, rather than round-tripping our encoder.
    data = file.header.to_bytes() + bytes.fromhex(hex_bytes) + bytes.fromhex("03000000 0000")
    assert Metafile.from_bytes(data).records[0].payload() == record.payload()


@pytest.mark.parametrize(
    ("function", "payload"),
    [
        (0x0214, b""),  # MoveTo with no coordinates.
        (0x0521, bytes.fromhex("ffff")),  # Negative text length.
        (0x0521, bytes.fromhex("0300 6162")),  # Text overruns record.
        (0x0A32, bytes.fromhex("0000 0000 0000 0200")),  # Missing opaque rectangle.
        (0x0538, bytes.fromhex("0200 0100")),  # Missing polygon count.
        (0x0626, bytes.fromhex("7777 ffff")),  # Escape exceeds envelope.
        (0x06FF, bytes(22)),  # No room for a scan.
    ],
)
def test_malformed_payloads_have_no_effect(function, payload):
    assert_opaque(function, payload)


@pytest.mark.parametrize("cls", [cls for cls in RECORD_CLASSES.values() if issubclass(cls, FixedRecord) and cls.fields])
def test_fixed_records_cannot_consume_the_next_record(cls):
    payload = cls(**dict.fromkeys(cls.fields, 0)).payload()[:-2]
    if cls is fixed.SetLayout:  # Playback needs only the layout word.
        data = Metafile.build([UnknownRecord(cls.kind, payload)]).to_bytes()
        parsed = Metafile.from_bytes(data)
        assert parsed.records[0] == fixed.SetLayout(0, None, wire_function=int(cls.kind))
        assert parsed.to_bytes() == data
    else:
        assert_opaque(cls.kind, payload)


@pytest.mark.parametrize(
    ("payload", "text"),
    [
        ("0200 4142 0900 0900 0300 0400", b"AB"),  # Words between the text and its position.
        ("0300 4142 0300 0400", b"AB\x03"),  # Text running into its position.
        ("0000 0400", b""),  # The count doubles as y.
    ],
)
def test_text_position_is_the_last_two_words(payload, text):
    payload = bytes.fromhex(payload)
    data = Metafile.build([UnknownRecord(0x0521, payload)]).to_bytes()
    record = Metafile.from_bytes(data).records[0]
    assert (record.text, record.y, record.x) == (text, 3 if text else 0, 4)
    assert Metafile.from_bytes(data).to_bytes() == data


def region_payload(*scan, size=34, count=1, kind=6, extra=b""):
    return (
        struct.pack("<HhIHHh4h", 0, kind, 0, size, count, 2, 0, 0, 9, 9) + struct.pack(f"<{len(scan)}H", *scan) + extra
    )


@pytest.mark.parametrize(
    ("payload", "scans"),
    [
        (region_payload(2, 1, 5, 1, 5, 2, kind=5), (Scan(1, 5, (1, 5)),)),
        (region_payload(2, 1, 5, 1, 5, 9), (Scan(1, 5, (1, 5)),)),
        (region_payload(3, 1, 5, 1, 5, 7, 3), (Scan(1, 5, (1, 5)),)),
        (region_payload(count=0, extra=bytes(12)), (Scan(0, 0, ()),)),  # An empty region.
    ],
)
def test_irregular_regions_that_playback_accepts(payload, scans):
    data = Metafile.build([UnknownRecord(RecordType.CREATEREGION, payload)]).to_bytes()
    parsed = Metafile.from_bytes(data)
    assert parsed.records[0].region.scans == scans
    assert parsed.to_bytes() == data


@pytest.mark.parametrize(
    "payload",
    [
        region_payload(2, 1, 5, 1, 5, 2, size=23),  # The size must exceed the scans by 12 bytes.
        region_payload(2, 1, 5, 1, 5, 2, count=2),
        region_payload(count=0, extra=bytes(10)),
    ],
)
def test_regions_that_playback_refuses(payload):
    assert_opaque(RecordType.CREATEREGION, payload)


@pytest.mark.parametrize(
    ("function", "cls"),
    [(0x0022, bitmaps.StretchBlt), (0x0540, bitmaps.DibStretchBlt), (0x0137, variable.AnimatePalette)],
)
def test_inexact_function_words_play_as_the_paired_record(function, cls):
    record = next(case for case in CASES if type(case) is cls and getattr(case, "source", True))
    data = Metafile.build([UnknownRecord(function, record.payload())]).to_bytes()
    parsed = Metafile.from_bytes(data)
    assert type(parsed.records[0]) is cls
    assert parsed.records[0].payload() == record.payload()
    assert parsed.to_bytes() == data


BLITS = (bitmaps.BitBlt, bitmaps.DibBitBlt, bitmaps.StretchBlt, bitmaps.DibStretchBlt)


@pytest.mark.parametrize("cls", BLITS)
@pytest.mark.parametrize("trailing", [b"", b"\x01\x02", bytes(range(8))])
def test_sourceless_blit_trailing_words_survive_canonical_output(cls, trailing):
    # Readers infer a missing source from the function word's size byte.
    record = cls(1, 2, 3, 4, 5, 6, 0x00F00021, reserved=0xABCD, trailing=trailing)
    if trailing and not cls.stretch:
        # Counting the extra words would turn the function word into a stretch.
        with pytest.raises(ValueError, match="change type"):
            record.to_bytes()
        return
    built = Metafile.build([record])
    for data in (built.to_bytes(), built.to_bytes(canonical=True), Metafile.from_bytes(built.to_bytes()).to_bytes()):
        parsed = Metafile.from_bytes(data).records[0]
        assert parsed.source is None
        assert replace(parsed, wire_function=None) == record
        assert parsed.wire_function >> 8 == len(record.payload() + trailing) // 2
    if not trailing:
        assert record.function() == int(cls.kind)


@pytest.mark.parametrize("cls", BLITS)
def test_blit_function_word_cannot_misstate_source_presence(cls):
    words = 9 + 2 * cls.stretch
    with pytest.raises(ValueError, match="too long"):
        cls(1, 2, 3, 4, 5, 6, 0x00F00021, trailing=bytes(2 * (256 - words))).to_bytes()
    with pytest.raises(ValueError, match="source presence"):
        cls(1, 2, 3, 4, 5, 6, 0x00F00021, wire_function=int(cls.kind), trailing=b"\0\0").to_bytes()
    source = DIB if cls.bitmap_format == "dib" else BitmapData("bitmap16", bytes(12))
    sourced = cls(1, 2, 3, 4, 5, 6, 0x00CC0020, source)
    size = len(sourced.payload()) // 2
    with pytest.raises(ValueError, match="source presence|record type"):
        replace(sourced, wire_function=size << 8 | int(cls.kind) & 0xFF).to_bytes()
    assert Metafile.from_bytes(Metafile.build([sourced]).to_bytes(canonical=True)).records[0].source == source
