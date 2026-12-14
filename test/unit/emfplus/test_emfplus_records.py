"""EMF+ record layouts, specified by hand rather than by the encoder."""

import random
import struct
from dataclasses import replace
from uuid import UUID

import pytest

from pillow_wmf.emfplus import (
    RECORD_CLASSES,
    ClipRects,
    Limits,
    PointEncoding,
    Points,
    RecordType,
    ResourceLimitError,
    UnknownRecord,
    decode_record,
    drawing,
    effects,
    fixed,
    interpret_record,
    record_type,
    system,
)
from pillow_wmf.emfplus.constants import CombineMode, CompositingQuality, UnitType

LIMITS = Limits()
IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
IDENTITY_BYTES = "0000803f 00000000 00000000 0000803f 00000000 00000000"
SQUARE = (1.0, 2.0, 3.0, 4.0)
SQUARE_BYTES = "0000803f 00000040 00004040 00008040"
SMALL_SQUARE_BYTES = "0100 0200 0300 0400"
# (1, 2), then (-1, -2) by distances -2 and -4, then (299, 298) by distance 300.
RELATIVE_BYTES = "81 82 fe fc 012c 012c"
RELATIVE = Points(PointEncoding.RELATIVE, 3, bytes.fromhex(RELATIVE_BYTES))

# (record, type and flags, data). The sizes follow from the data.
EXAMPLES = [
    (system.Header(0xDBC01002, 1, 96, 96, dual=True), "0140 0100", "0210c0db 01000000 60000000 60000000"),
    (fixed.EndOfFile(), "0240 0000", ""),
    (system.Comment(b"abc\0", padding_size=1), "0340 0100", "61626300"),
    (fixed.GetDC(), "0440 0000", ""),
    (system.MultiFormatStart((0xDBC01001, 0xDBC01002)), "0540 0000", "02000000 0110c0db 0210c0db"),
    (fixed.MultiFormatSection(), "0640 0000", ""),
    (fixed.MultiFormatEnd(), "0740 0000", ""),
    (system.Object(b"\1\2\3\4", object_id=7, object_type=2), "0840 0702", "01020304"),
    (system.Object(b"\1\2\3\4", 9, object_id=7, object_type=2, continued=True), "0840 0782", "09000000 01020304"),
    (fixed.Clear(0xFF112233), "0940 0000", "332211ff"),
    (drawing.FillRects(5, (SQUARE,)), "0a40 0000", "05000000 01000000" + SQUARE_BYTES),
    (
        drawing.FillRects(0xFF0000FF, ((1, 2, 3, 4), (5, 6, 7, -8)), compressed=True, color_brush=True),
        "0a40 00c0",
        "ff0000ff 02000000" + SMALL_SQUARE_BYTES + "0500 0600 0700 f8ff",
    ),
    (drawing.DrawRects((SQUARE,), pen=3), "0b40 0300", "01000000" + SQUARE_BYTES),
    (drawing.FillPolygon(5, RELATIVE, winding=True), "0c40 0028", "05000000 03000000" + RELATIVE_BYTES),
    (
        drawing.DrawLines(Points.floats([(1, 2), (3, 4)]), pen=3, closed=True),
        "0d40 0320",
        "02000000" + SQUARE_BYTES,
    ),
    (drawing.DrawLines(Points.relative([(1, 2)]), pen=0), "0d40 0008", "01000000 81 82 0000"),
    (drawing.DrawLines(Points.relative([(1, 2)]), pen=0, padding=b"\0\xa5"), "0d40 0008", "01000000 81 82 00a5"),
    (drawing.FillEllipse(5, SQUARE), "0e40 0000", "05000000" + SQUARE_BYTES),
    (drawing.DrawEllipse((1, 2, 3, 4), pen=3, compressed=True), "0f40 0340", SMALL_SQUARE_BYTES),
    (drawing.FillPie(5, 8.0, -1.0, SQUARE), "1040 0000", "05000000 00000041 000080bf" + SQUARE_BYTES),
    (drawing.DrawPie(8.0, -1.0, SQUARE, pen=3), "1140 0300", "00000041 000080bf" + SQUARE_BYTES),
    (
        drawing.DrawArc(8.0, -1.0, (1, 2, 3, 4), pen=3, compressed=True),
        "1240 0340",
        "00000041 000080bf" + SMALL_SQUARE_BYTES,
    ),
    (fixed.FillRegion(0xFF0000FF, region=9, color_brush=True), "1340 0980", "ff0000ff"),
    (fixed.FillPath(5, path=9), "1440 0900", "05000000"),
    (fixed.DrawPath(3, path=9), "1540 0900", "03000000"),
    (
        drawing.FillClosedCurve(5, 0.5, Points.integers([(1, 2), (3, 4)])),
        "1640 0040",
        "05000000 0000003f 02000000" + SMALL_SQUARE_BYTES,
    ),
    (
        drawing.DrawClosedCurve(0.5, Points.integers([(1, 2), (3, 4)]), pen=3),
        "1740 0340",
        "0000003f 02000000" + SMALL_SQUARE_BYTES,
    ),
    (
        drawing.DrawCurve(0.5, 1, 2, Points.floats([(1, 2), (3, 4)]), pen=3),
        "1840 0300",
        "0000003f 01000000 02000000 02000000" + SQUARE_BYTES,
    ),
    (drawing.DrawBeziers(Points.floats([(1, 2), (3, 4)]), pen=3), "1940 0300", "02000000" + SQUARE_BYTES),
    (
        drawing.DrawImage(0xFFFFFFFF, UnitType.PIXEL, SQUARE, (1, 2, 3, 4), image=6, compressed=True),
        "1a40 0640",
        "ffffffff 02000000" + SQUARE_BYTES + SMALL_SQUARE_BYTES,
    ),
    (
        drawing.DrawImagePoints(1, 2, SQUARE, RELATIVE, image=6, effect=True),
        "1b40 0628",
        "01000000 02000000" + SQUARE_BYTES + "03000000" + RELATIVE_BYTES,
    ),
    (
        drawing.DrawString(0xFF0000FF, 8, SQUARE, "Hi!", font=4, color_brush=True),
        "1c40 0480",
        "ff0000ff 08000000 03000000" + SQUARE_BYTES + "4800 6900 2100 0000",
    ),
    (fixed.SetRenderingOrigin(1, -2), "1d40 0000", "01000000 feffffff"),
    (fixed.SetAntiAliasMode(anti_alias=True, mode=4), "1e40 0900", ""),
    (fixed.SetTextRenderingHint(hint=3), "1f40 0300", ""),
    (fixed.SetTextContrast(contrast=1400), "2040 7805", ""),
    (fixed.SetInterpolationMode(mode=7), "2140 0700", ""),
    (fixed.SetPixelOffsetMode(mode=4), "2240 0400", ""),
    (fixed.SetCompositingMode(mode=1), "2340 0100", ""),
    (fixed.SetCompositingQuality(quality=CompositingQuality.GAMMA_CORRECTED), "2440 0300", ""),
    (fixed.Save(3), "2540 0000", "03000000"),
    (fixed.Restore(3), "2640 0000", "03000000"),
    (
        fixed.BeginContainer(SQUARE, (4.0, 3.0, 2.0, 1.0), 3, unit=UnitType.INCH),
        "2740 0400",
        SQUARE_BYTES + "00008040 00004040 00000040 0000803f 03000000",
    ),
    (fixed.BeginContainerNoParams(3), "2840 0000", "03000000"),
    (fixed.EndContainer(3), "2940 0000", "03000000"),
    (fixed.SetWorldTransform(IDENTITY), "2a40 0000", IDENTITY_BYTES),
    (fixed.ResetWorldTransform(), "2b40 0000", ""),
    (fixed.MultiplyWorldTransform(IDENTITY, append=True), "2c40 0020", IDENTITY_BYTES),
    (fixed.TranslateWorldTransform(1.0, 2.0), "2d40 0000", "0000803f 00000040"),
    (fixed.ScaleWorldTransform(1.0, 2.0, append=True), "2e40 0020", "0000803f 00000040"),
    (fixed.RotateWorldTransform(-1.0), "2f40 0000", "000080bf"),
    (fixed.SetPageTransform(1.0, unit=UnitType.POINT), "3040 0300", "0000803f"),
    (fixed.ResetClip(), "3140 0000", ""),
    (fixed.SetClipRect(SQUARE, combine=CombineMode.XOR), "3240 0003", SQUARE_BYTES),
    (fixed.SetClipPath(path=9, combine=CombineMode.UNION, device_units=True), "3340 0922", ""),
    (fixed.SetClipRegion(region=9, combine=CombineMode.COMPLEMENT), "3440 0905", ""),
    (fixed.OffsetClip(1.0, 2.0), "3540 0000", "0000803f 00000040"),
    (
        drawing.DrawDriverString(5, 1, (65,), Points.floats([(1, 2)]), IDENTITY, font=4),
        "3640 0400",
        "05000000 01000000 01000000 01000000 4100 0000803f 00000040" + IDENTITY_BYTES + "0000",
    ),
    (fixed.StrokeFillPath(3, 5, 0xFFFFFFFF, path=9), "3740 0900", "03000000 05000000 ffffffff"),
    (
        system.SerializableObject.create(effects.Tint(120, -50)),
        "3840 0000",
        "00af7710 4828 4144 948944ad4c2d7a2c 08000000 78000000 ceffffff",
    ),
    (
        system.SetTSGraphics(5, 4, 1, 2, (-1, 2), 12, 3, 4, IDENTITY, bytes(range(256)), 2),
        "3940 0000",
        "03000000 05 04 01 02 ffff 0200 0c00 03 04" + IDENTITY_BYTES + bytes(range(256)).hex(),
    ),
    (
        system.SetTSClip(ClipRects(1, bytes.fromhex("8a 94 9e a8"), True)),
        "3a40 0180",
        "8a 94 9e a8",
    ),
    (system.SetTSClip(ClipRects.integers([(1, 2, 3, 4)])), "3a40 0100", "01000000 02000000 03000000 04000000"),
]

NAMES = [type(record).__name__ for record, *_ in EXAMPLES]


def wire(head: str, data: str) -> bytes:
    payload = bytes.fromhex(data)
    return bytes.fromhex(head) + struct.pack("<II", 12 + len(payload), len(payload)) + payload


def decode(data: bytes, limits: Limits = LIMITS):
    kind, flags, size, data_size = struct.unpack_from("<HHII", data)
    assert (size, data_size) == (len(data), len(data) - 12)
    return decode_record(kind, flags, data[12:], limits)


@pytest.mark.parametrize(("record", "head", "data"), EXAMPLES, ids=NAMES)
def test_hand_specified_record(record, head, data):
    expected = wire(head, data)
    assert record.to_bytes() == expected
    assert decode(expected) == record


def test_every_record_type_has_a_class_and_an_example():
    assert set(RECORD_CLASSES) == set(RecordType)
    assert {record_type(record) for record, *_ in EXAMPLES} == set(RecordType)
    assert min(RecordType) == 0x4001
    assert max(RecordType) == 0x403A


@pytest.mark.parametrize(("record", "head", "data"), EXAMPLES, ids=NAMES)
def test_truncated_and_extended_records_are_lossless(record, head, data):
    payload = bytes.fromhex(data)
    kind, flags = struct.unpack("<HH", bytes.fromhex(head))
    for length in range(len(payload)):
        decoded = decode_record(kind, flags, payload[:length], LIMITS)
        assert decoded.to_bytes()[12:] == payload[:length]
        assert decoded.to_bytes()[:4] == bytes.fromhex(head)
    for extra in b"\xa5", b"\0\0\0\0", b"\xa5" * 7:
        decoded = decode_record(kind, flags, payload + extra, LIMITS)
        assert not isinstance(decoded, UnknownRecord)
        assert decoded.to_bytes()[12:] == payload + extra


def test_too_short_record_stays_opaque():
    record = decode_record(0x402A, 0x1234, bytes(23), LIMITS)
    assert record == UnknownRecord(0x402A, 0x1234, bytes(23))
    assert interpret_record(0x402A, 0, bytes(23), LIMITS) is None
    assert isinstance(decode_record(0x402A, 0, bytes(24), LIMITS), fixed.SetWorldTransform)


def test_unknown_type_stays_opaque_whatever_its_alignment():
    assert decode(UnknownRecord(0x403B, 0xFFFF, b"odd").to_bytes()) == UnknownRecord(0x403B, 0xFFFF, b"odd")


def test_reserved_flags_survive_and_cannot_hide_a_field():
    record = decode_record(0x400D, 0xD703, bytes.fromhex("01000000 0100 0200"), LIMITS)
    assert record.flags == 0xD703
    assert record.reserved_flags == 0x9700
    assert (record.pen, record.closed) == (3, False)
    with pytest.raises(ValueError, match="overlap"):
        replace(record, reserved_flags=0x2000).to_bytes()


def test_relative_bit_overrides_the_integer_bit_and_both_survive():
    payload = bytes.fromhex("01000000 81 82 0000")
    record = decode_record(0x400D, 0x4800, payload, LIMITS)
    assert record.points.coordinates == ((1, 2),)
    assert record.reserved_flags == 0x4000
    assert record.flags == 0x4800


def test_flag_fields_are_range_checked():
    for record in fixed.DrawPath(0, path=256), fixed.SetClipRegion(region=0, combine=16), fixed.DrawPath(0, path=-1):
        with pytest.raises(ValueError, match="flag bits"):
            record.to_bytes()


def test_compressed_rectangles_must_be_small_integers():
    for rect in (0.5, 0, 1, 1), (40000, 0, 1, 1):
        with pytest.raises(ValueError, match="Invalid 4h"):
            drawing.DrawEllipse(rect, pen=0, compressed=True).to_bytes()


def test_random_data_is_lossless():
    source = random.Random(44)
    for kind in [*RecordType, 0x4000, 0x403B, 0x0046]:
        for _ in range(60):
            flags = source.getrandbits(16)
            size = source.choice((0, 3, 4, 8, 16, 28, 40, 64, 301))
            data = bytearray(source.choices((0, 1, 2, 3, 0x40, 0x80, 0xFF, source.getrandbits(8)), k=size))
            for offset in range(0, size - 3, 4):
                if source.random() < 0.5:
                    data[offset : offset + 4] = struct.pack("<I", source.randrange(5))
            record = decode_record(kind, flags, bytes(data), LIMITS)
            assert record.to_bytes() == struct.pack("<HHII", kind, flags, 12 + size, size) + data


def test_signalling_nan_is_interpreted_and_lossless():
    data = bytes.fromhex("0100807f")
    decoded = decode_record(0x402F, 0, data, LIMITS)
    interpreted = interpret_record(0x402F, 0, data, LIMITS)
    assert decoded.to_bytes()[12:] == data
    assert interpreted.angle != interpreted.angle


COUNTED = [
    (0x400A, 0, "00000000 {}", 16),
    (0x400A, 0x4000, "00000000 {}", 8),
    (0x400B, 0, "{}", 16),
    (0x400C, 0, "00000000 {}", 8),
    (0x400D, 0x4000, "{}", 4),
    (0x400D, 0x0800, "{}", 2),
    (0x4016, 0, "00000000 00000000 {}", 8),
    (0x4017, 0, "00000000 {}", 8),
    (0x4018, 0, "00000000 00000000 00000000 {}", 8),
    (0x4019, 0, "{}", 8),
    (0x401B, 0, "00000000" * 6 + "{}", 8),
    (0x4036, 0, "00000000 00000000 00000000 {}", 10),
    (0x4005, 0, "{}", 4),
]


@pytest.mark.parametrize(("kind", "flags", "prefix", "size"), COUNTED)
def test_counts_must_fit_the_record_and_the_limits(kind, flags, prefix, size):
    items = b"\x81" * (4 * size)
    limits = Limits(max_points=3)
    for count in 5 + 3 // size, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF:
        data = bytes.fromhex(prefix.format(struct.pack("<I", count).hex())) + items
        assert isinstance(decode_record(kind, flags, data, limits), UnknownRecord), count
    data = bytes.fromhex(prefix.format("04000000")) + items
    assert not isinstance(decode_record(kind, flags, data, LIMITS), UnknownRecord)
    with pytest.raises(ResourceLimitError, match=RecordType(kind).name):
        decode_record(kind, flags, data, limits)


def test_string_lengths_count_code_units_and_cannot_exceed_the_record():
    prefix = bytes(8) + struct.pack("<I", 2) + bytes(16)
    for text, units in (("\U0001f600", "3dd8 00de"), ("\ud83d\ud83d", "3dd8 3dd8"), ("\0a", "0000 6100")):
        record = decode_record(0x401C, 0, prefix + bytes.fromhex(units), LIMITS)
        assert record.text == text
        assert record.to_bytes()[40:] == bytes.fromhex(units)
    assert isinstance(decode_record(0x401C, 0, bytes(8) + b"\xff" * 4 + bytes(16), LIMITS), UnknownRecord)


def test_driver_string_keeps_odd_padding_after_the_matrix():
    record = drawing.DrawDriverString(1, 0, (7,), Points.floats([(1, 2)]), IDENTITY, font=0, padding=b"\xa5\x5a")
    assert record.to_bytes()[-2:] == b"\xa5\x5a"
    assert decode(record.to_bytes()) == record


def test_driver_string_matrix_flag_is_any_nonzero_value():
    data = bytes.fromhex("00000000 00000000 07000000 00000000") + struct.pack("<6f", *IDENTITY)
    record = decode_record(0x4036, 0, data, LIMITS)
    assert (record.matrix, record.matrix_present) == (IDENTITY, 7)
    with pytest.raises(ValueError, match="contradicts"):
        replace(record, matrix_present=0).to_bytes()
    with pytest.raises(ValueError, match="one float position"):
        replace(record, glyphs=(1,)).to_bytes()


def test_comment_flags_count_the_padding():
    record = system.Comment.create(b"hello")
    assert record.to_bytes() == wire("0340 0300", "68656c6c6f 000000")
    assert record.private == b"hello"
    assert system.Comment(b"x", padding_size=3).private == b""


def test_effect_with_a_declared_size_beyond_the_record():
    guid = UUID("633c80a4-1843-482b-9ef2-be2834c5fdd4")
    data = guid.bytes_le + struct.pack("<If", 8, 2.5)
    record = decode_record(0x4038, 0, data, LIMITS)
    assert (record.guid, record.buffer_size, record.data) == (guid, 8, data[20:])
    assert record.effect() is None
    assert record.to_bytes()[12:] == data
    record = decode_record(0x4038, 0, data + bytes(8), LIMITS)
    assert record.effect() == effects.Blur(2.5, 0)
    assert record.trailing == bytes(4)


def test_terminal_server_graphics_without_a_palette():
    record = system.SetTSGraphics(0, 0, 0, 0, (0, 0), 0, 0, 0, IDENTITY)
    assert len(record.to_bytes()) == 12 + 40
    assert decode(record.to_bytes()) == record
    with pytest.raises(ValueError, match="256 bytes"):
        replace(record, palette=bytes(255)).to_bytes()
    with pytest.raises(ValueError, match="Bit 0"):
        replace(record, state_flags=1).to_bytes()
    # A palette flag without the palette.
    assert isinstance(decode_record(0x4039, 0, b"\1" + bytes(39), LIMITS), UnknownRecord)


def test_mutable_inputs_are_copied():
    points = [[1, 2], [3, 4]]
    record = drawing.FillRects(0, [[1, 2, 3, 4]], compressed=True)
    assert record.rects == ((1, 2, 3, 4),)
    assert Points.integers(points).coordinates == ((1, 2), (3, 4))
