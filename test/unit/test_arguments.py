"""A wrong argument is refused by the call itself, the same way in every context, and changes nothing."""

import inspect
import struct
from dataclasses import dataclass, replace
from fractions import Fraction

import pytest

from pillow_wmf import (
    BitmapData,
    EncodedText,
    FontRequest,
    GlyphIndices,
    PaletteEntries,
    PaletteUpdate,
    PolyText,
    RasterContext,
    Recorder,
    RecordingContext,
    RegionGeometry,
    emf,
    gdi,
    play,
    wmf,
)
from pillow_wmf.gdi import GDI, OPERATION_NAMES, Call, Handle, InvalidOperation

CONTEXTS = {
    "wmf": lambda: Recorder("wmf"),
    "emf": lambda: Recorder("emf"),
    "raster": lambda: RasterContext(32, 32),
    "raster and wmf": lambda: RecordingContext(RasterContext(32, 32), Recorder("wmf")),
    "raster and emf": lambda: RecordingContext(RasterContext(32, 32), Recorder("emf")),
}


class Index:
    """An integer as numpy's are: not an ``int``, but usable as an index."""

    def __init__(self, value):
        self.value = value

    def __index__(self):
        return self.value


@dataclass
class Kind:
    plain: object
    same: tuple  # What else makes the same call as ``plain``.
    wrong: tuple


def integer(low, high):
    return Kind(1, (Index(1), True), ("1", b"1", None, 1.5, 2.0, 1j, [1], Index("1"), low - 1, high + 1, 1 << 70))


def row(*kinds):
    plain = tuple(kind.plain for kind in kinds)

    def each(values):
        return tuple(
            (*plain[:at], value, *plain[at + 1 :]) for at, kind in enumerate(kinds) for value in getattr(kind, values)
        )

    return Kind(plain, (list(plain), *each("same")), (5, None, "xy", b"xy", plain[1:], (*plain, 1), *each("wrong")))


def many(kind):
    plain = (kind.plain,) * 3
    return Kind(
        plain,
        (list(plain), *([kind.plain, value, kind.plain] for value in kind.same)),
        (5, None, "xyz", b"xyz", *([kind.plain, value, kind.plain] for value in kind.wrong)),
    )


def optional(kind):
    return replace(kind, wrong=tuple(value for value in kind.wrong if value is not None))


def thing(plain, *wrong, same=()):
    return Kind(plain, same, (5, None, "x", object(), Handle, *wrong))


INT, DWORD = integer(-(1 << 31), (1 << 31) - 1), integer(0, (1 << 32) - 1)
WORD, BYTE = integer(0, 0xFFFF), integer(0, 0xFF)
FLOAT = Kind(1.0, (Index(1), Fraction(1)), ("1", b"1", None, 1j, [1.0], 10**400))
POINT = row(INT, INT)
RECTANGLE = row(INT, INT, INT, INT)
BITMAP = thing(BitmapData("dib", struct.pack("<IiiHHIIiiII", 40, 1, 1, 1, 24, 0, 0, 0, 0, 0, 0) + bytes(4)), b"x")
HANDLE = thing(Handle("brush", 0, object()))
REGION = RegionGeometry(((0, 0, 5, 5),))
PALETTE = PaletteEntries(((1, 2, 3, 0),))
FONT = FontRequest(height=1, italic=1)
POLY_TEXT = PolyText(1, 1, b"ab")
CHARACTERS = Kind(b"ab", (bytearray(b"ab"), EncodedText(b"ab")), (5, None, ["a"], object()))
# By the type a call declares. One that isn't here needs its own examples.
KINDS = {
    "int": INT,
    "DWORD": DWORD,
    "int | DWORD": integer(-(1 << 31), (1 << 32) - 1),
    "WORD": WORD,
    "SHORT": integer(-(1 << 15), (1 << 15) - 1),
    "float": FLOAT,
    "float | None": optional(FLOAT),
    "bytes": Kind(b"ab", (bytearray(b"ab"), memoryview(b"ab")), (5, None, "ab", [1, 2])),
    "str": Kind("a", (), (5, None, b"a", ["a"])),
    "str | bytes": Kind(b"a", (bytearray(b"a"), memoryview(b"a")), (5, None, ["a"], object())),
    "tuple[int, ...]": many(INT),
    "tuple[int, int] | None": optional(POINT),
    "tuple[int, int, int, int] | None": optional(RECTANGLE),
    "tuple[tuple[int, int], ...]": many(POINT),
    "tuple[tuple[int, int], tuple[int, int], tuple[int, int]]": row(POINT, POINT, POINT),
    "tuple[tuple[tuple[int, int], ...], ...]": many(many(POINT)),
    "tuple[tuple[int, int, WORD, WORD, WORD, WORD], ...]": many(row(INT, INT, WORD, WORD, WORD, WORD)),
    "tuple[tuple[DWORD, ...], ...]": many(many(DWORD)),
    "Handle": HANDLE,
    "Handle | None": optional(HANDLE),
    "BitmapData": BITMAP,
    "BitmapData | None": optional(BITMAP),
    "EncodedText | UnicodeText | str | bytes": CHARACTERS,
    "EncodedText | UnicodeText | GlyphIndices | str | bytes": CHARACTERS,
    "tuple[PolyText, ...]": many(
        thing(
            POLY_TEXT,
            replace(POLY_TEXT, x=1.5),
            replace(POLY_TEXT, text=5),
            replace(POLY_TEXT, advances=(1, "2")),
            same=(replace(POLY_TEXT, x=Index(1)), replace(POLY_TEXT, text=bytearray(b"ab"))),
        )
    ),
    "FontRequest | FormatFont": thing(
        FONT,
        replace(FONT, height=1.5),
        replace(FONT, weight="bold"),
        replace(FONT, charset=256),
        same=(replace(FONT, height=Index(1)), replace(FONT, italic=True)),
    ),
    "PaletteEntries | None": optional(thing(PALETTE, REGION, PaletteEntries(((1, 2, 3.5, 0),)))),
    "PaletteUpdate": thing(PaletteUpdate(0, PALETTE.entries), PALETTE, PaletteUpdate(1.5, PALETTE.entries)),
    "RegionGeometry | RegionOutline | None": optional(
        thing(
            REGION,
            [(0, 0, 5, 5)],
            RegionGeometry(((0.5, 0, 5, 5),)),
            same=(RegionGeometry([(0, 0, Index(5), 5)]),),
        )
    ),
}


def kinds(name):
    parameters = inspect.signature(getattr(GDI, name)).parameters
    return {key: KINDS[parameter.annotation] for key, parameter in parameters.items() if key != "self"}


def content(context):
    if isinstance(context, RecordingContext):
        return content(context.drawing), content(context.recorder)
    return context.image.tobytes() if isinstance(context, RasterContext) else context.to_bytes()


@pytest.mark.parametrize("name", sorted(OPERATION_NAMES))
@pytest.mark.parametrize("context", CONTEXTS)
def test_a_wrong_argument_is_refused_by_the_call_and_changes_nothing(context, name):
    context, declared = CONTEXTS[context](), kinds(name)
    before = content(context)
    for parameter, kind in declared.items():
        for value in kind.wrong:
            arguments = {key: other.plain for key, other in declared.items()} | {parameter: value}
            with pytest.raises((TypeError, ValueError)) as caught:
                getattr(context, name)(**arguments)
            assert str(caught.value).startswith(f"{name}: {parameter}"), value
    assert content(context) == before
    context.rectangle(1, 1, 9, 9)
    assert content(context) != before


@pytest.mark.parametrize("name", sorted(OPERATION_NAMES))
def test_integers_and_sequences_of_other_types_make_the_same_call(name):
    declared = kinds(name)
    plain = {key: kind.plain for key, kind in declared.items()}
    call = Call.make(name, **plain)
    for parameter, kind in declared.items():
        for value in kind.same:
            assert repr(Call.make(name, **plain | {parameter: value})) == repr(call)


@pytest.mark.parametrize("context", CONTEXTS)
@pytest.mark.parametrize(
    "name, arguments, message",
    [
        ("rectangle", (1.5, 2, 30, 40), "rectangle: left must be an integer, not float"),
        ("rectangle", ("1", 2, 30, 40), "rectangle: left must be an integer, not str"),
        ("polygon", ([1, 2, 3, 4],), r"polygon: points\[0\] must be a sequence, not int"),
        ("create_pen", (0, 1, "red"), "create_pen: color must be an integer, not str"),
        ("create_region", ([(0, 0, 5, 5)],), "create_region: region must be RegionGeometry or RegionOutline, not list"),
    ],
)
def test_the_message_says_what_is_wrong_where(context, name, arguments, message):
    with pytest.raises(TypeError, match=message):
        getattr(CONTEXTS[context](), name)(*arguments)


def test_floats_stay_floats_where_a_call_takes_them():
    arguments = Call.make("angle_arc", x=1, y=1, radius=5, start=0.25, sweep=Fraction(5, 2)).kwargs
    assert (arguments["start"], arguments["sweep"]) == (0.25, 2.5)


def test_an_object_without_a_fault_is_passed_on_itself():
    assert Call.make("create_region", region=REGION).kwargs["region"] is REGION
    assert Call.make("create_font", font=FONT).kwargs["font"] is FONT


def test_glyph_indices_are_words():
    with pytest.raises((TypeError, ValueError)):
        RasterContext(9, 9).ext_text_out(1, 1, GlyphIndices((1, 0x10000)), 0)


@pytest.mark.parametrize("context", CONTEXTS)
def test_a_call_that_was_not_made_is_checked_too(context):
    context = CONTEXTS[context]()
    rectangle = {"left": 1, "top": 1, "right": 9.5, "bottom": 9}
    with pytest.raises(TypeError, match="rectangle: right"):
        context.invoke(Call("rectangle", tuple(rectangle.items())))
    with pytest.raises(TypeError):
        context.invoke(Call("text_out", (("x", 1), ("y", 1))))
    context.rectangle(1, 1, 9, 9)


@pytest.mark.parametrize("scales", [(1.0, None), (None, 1.0)])
@pytest.mark.parametrize("context", ["raster", "raster and emf"])
def test_font_scales_are_given_together(context, scales):
    context = CONTEXTS[context]()
    with pytest.raises(InvalidOperation):
        context.set_font_xform(*scales)
    context.set_font_xform(1.0, 1.0)
    context.set_font_xform(None, None)


def test_a_wmf_has_a_transfer_without_a_bitmap_only_if_the_operation_needs_none():
    # Playback takes the one that Windows writes for a truncated record, so that by default there is another.
    for as_windows, name in ((True, "StretchDib"), (False, "PatBlt")):
        recorder = Recorder("wmf", as_windows=as_windows)
        recorder.stretch_dib(0, 0, 8, 8, 0, 0, 8, 8, 0xCC0020, 0, None)
        assert not recorder.records
        recorder.stretch_dib(0, 0, 8, 8, 0, 0, 8, 8, 0xF00021, 0, None)
        assert [type(record).__name__ for record in recorder.records] == [name]


@pytest.mark.parametrize("reader, kind", [(wmf, "wmf"), (emf, "emf")])
@pytest.mark.parametrize("target", CONTEXTS)
def test_the_records_of_a_file_are_not_checked(monkeypatch, reader, kind, target):
    recorder = Recorder(kind)
    recorder.polygon(((1, 1), (20, 5), (9, 30)))
    metafile, target = reader.Metafile.from_bytes(recorder.to_bytes()), CONTEXTS[target]()

    def refuse(value):
        raise TypeError

    monkeypatch.setitem(gdi.CHECKS, "polygon", {"points": refuse})
    before = content(target)
    play(metafile, target)
    assert content(target) != before
    with pytest.raises(TypeError):
        target.polygon(((1, 1), (20, 5), (9, 30)))


@pytest.mark.parametrize("context", CONTEXTS)
@pytest.mark.parametrize(
    "arguments, error, message",
    [
        ((("x", 1),), TypeError, "missing a required argument: 'y'"),
        ((("x", 1), ("z", 1)), TypeError, "missing a required argument: 'y'"),
        ((("x", 1), ("y", 1), ("z", 1)), TypeError, "got an unexpected keyword argument 'z'"),
        ((("x", 1), ("y", 1), ("x", 1)), ValueError, "Duplicate call arguments"),
    ],
)
def test_a_call_with_other_arguments_than_its_own_is_refused(context, arguments, error, message):
    context = CONTEXTS[context]()
    with pytest.raises(error, match=message):
        context.invoke(Call("line_to", arguments))
