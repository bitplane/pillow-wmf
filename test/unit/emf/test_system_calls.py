"""What is recorded of the calls that only an EMF holds: colour management, OpenGL, comments, escapes and PolyTextOut.

``system_calls.json.gz`` holds the files that Windows made of the calls, one each, by ``probe-windows-emf-system.py``.
"""

import gzip
import json
import struct
from dataclasses import replace
from pathlib import Path

import pytest
from test_emf_recorder import FONTS, defined_bytes, text_font

from pillow_wmf import RasterContext, RecordingContext, TraceContext
from pillow_wmf import Recorder as WmfRecorder
from pillow_wmf.emf import Metafile, Recorder, UnknownRecord, fixed, system, variable
from pillow_wmf.emf.constants import RecordType
from pillow_wmf.emf.player import play
from pillow_wmf.gdi import UnsupportedOperation
from pillow_wmf.objects import GlyphIndices, PaletteEntries, PolyText

NATIVE = json.loads(gzip.decompress(Path(__file__).with_name("system_calls.json.gz").read_bytes()))
PROFILE = "C:\\emf-system\\own.icc"
ALEF, BET = "\u05d0", "\u05d1"
MIXED = f"A{ALEF}{BET}1B"
PLAIN, SECOND = PolyText(10, 40, "AB"), PolyText(50, 60, "BA")
BOX, FAR = (8, 30, 60, 70), (70, 80, 90, 100)


def color_space(wide=True, kind=0, intent=4, name="", **changes):
    """A LOGCOLORSPACE with the primaries of sRGB."""
    ends = (0x2A3D70A3, 0x15182878, 0x01F3B646, 0x133333BD, 0x26666666, 0x066666A0, 0x0999993A, 0x03D70A3D, 0x3285147A)
    encoded = name.encode("utf-16-le" if wide else "ascii").ljust(520 if wide else 260, b"\0")
    fields = {"signature": 0x50534F43, "version": 0x400, "size": 68 + len(encoded)} | changes
    return struct.pack("<3IiI9i3I", *fields.values(), kind, intent, *ends, 0x20000, 0x20000, 0x20000) + encoded


# PolyTextOut


def poly_text(*texts, before=(), **font):
    def call(dc):
        text_font(dc, **font)
        for name, *arguments in before:
            getattr(dc, name)(*arguments)
        dc.poly_text_out(texts)
        dc.move_to(0, 0)

    return call


def one(text, options=0, rectangle=None, advances=(), at=(10, 40)):
    return PolyText(*at, text, options, rectangle, advances)


HEBREW = {"face": "Pillow WMF Bidi"}
EMPTY = one("", at=(50, 60))
POLY_TEXT = {
    "two": poly_text(PLAIN, SECOND),
    "one": poly_text(PLAIN),
    "none": poly_text(),
    "narrow": poly_text(one(b"AB"), one(b"B", at=(50, 60))),
    "advances": poly_text(one("AB", advances=(20, 30)), SECOND),
    "pairs": poly_text(one("AB", 0x2000, None, (20, 5, 30, 6)), SECOND),
    "opaque": poly_text(one("AB", 2, BOX), SECOND),
    "clipped": poly_text(one("AB", 4, BOX), SECOND),
    "both": poly_text(one("AB", 6, (60, 70, 8, 30)), SECOND),
    "unused-box": poly_text(one("AB", 0, BOX), SECOND),
    "empty": poly_text(one(""), SECOND),
    "empty-last": poly_text(PLAIN, EMPTY),
    "all-empty": poly_text(one(""), EMPTY),
    "empty-opaque": poly_text(one("", 2, BOX)),
    "empty-opaque-second": poly_text(PLAIN, one("", 2, FAR)),
    "empty-opaque-first": poly_text(one("", 2, FAR), SECOND),
    "empty-opaque-narrow": poly_text(one(b"", 2, BOX), one(b"B", at=(50, 60))),
    "glyphs": poly_text(one(GlyphIndices((3, 4))), SECOND),
    "glyphs-narrow": poly_text(one(GlyphIndices((3, 4)))),
    "spaces": poly_text(one(" ")),
    "hebrew": poly_text(one(MIXED), SECOND, **HEBREW),
    "hebrew-charset": poly_text(one(MIXED), **HEBREW, charset=177),
    "hebrew-narrow": poly_text(one(b"A\xe0\xe11B"), **HEBREW, charset=177),
    "hebrew-rtl": poly_text(one(MIXED, 0x80), **HEBREW),
    "hebrew-align": poly_text(one(MIXED), before=[("set_text_alignment", 0x100)], **HEBREW),
    "hebrew-advances": poly_text(one(MIXED, advances=(9, 10, 11, 12, 13)), **HEBREW),
    "hebrew-ignored": poly_text(one(MIXED, 0x1000), **HEBREW),
    **{
        f"option-{name}": poly_text(PLAIN, one("BA", options, at=(50, 60)), PLAIN)
        for name, options in {
            "no-rect": 0x100,
            "small": 0x200,
            "numerals": 0x400,
            "local": 0x800,
            "high": 0x10000,
        }.items()
    },
    "position": poly_text(PLAIN, SECOND, before=[("set_text_alignment", 1), ("move_to", 20, 90)]),
    "right": poly_text(PLAIN, SECOND, before=[("set_text_alignment", 2)]),
    "center-baseline": poly_text(PLAIN, SECOND, before=[("set_text_alignment", 6 | 24)]),
    "metric": poly_text(one("AB", at=(100, -100)), before=[("set_map_mode", 2)], height=-40),
    "isotropic": poly_text(PLAIN, SECOND, before=[("set_map_mode", 8)]),
    "advanced": poly_text(PLAIN, SECOND, before=[("set_graphics_mode", 2)]),
    "turned": poly_text(
        PLAIN, SECOND, before=[("set_graphics_mode", 2), ("set_world_transform", 0.5, 0.5, -0.5, 0.5, 40, 5)]
    ),
    "escapement": poly_text(PLAIN, SECOND, escapement=300, orientation=300),
    "opaque-mode": poly_text(PLAIN, SECOND, before=[("set_background_mode", 2)]),
    "path": poly_text(PLAIN, SECOND, before=[("begin_path",)]),
    "opaque-path": poly_text(one("AB", 2, BOX), SECOND, before=[("begin_path",)]),
    "clip": poly_text(PLAIN, SECOND, before=[("intersect_clip_rect", 0, 0, 55, 55)]),
    "clip-first": poly_text(PLAIN, SECOND, before=[("intersect_clip_rect", 45, 45, 99, 99)]),
}

# Colour spaces


def with_space(*steps, data=None):
    """Calls of (name, arguments) with a colour space, "space", that is made first."""

    def call(dc):
        space = dc.create_color_space(color_space() if data is None else data)
        for name, *arguments in steps:
            getattr(dc, name)(*(space if argument == "space" else argument for argument in arguments))

    return call


def with_brushes(dc):
    first, second = dc.create_brush(0, 255, 0), dc.create_brush(0, 0xFF00, 0)
    space = dc.create_color_space(color_space())
    dc.select_object(first)
    dc.set_color_space(space)
    dc.select_object(second)
    dc.delete_object(first)
    dc.delete_object(space)
    dc.select_object(dc.create_brush(0, 0xFF0000, 0))
    dc.set_color_space(dc.create_color_space(color_space(intent=2)))


def replaced(stock):
    """Another object doesn't get the slot of a colour space that is deleted."""

    def call(dc):
        first = dc.create_color_space(color_space())
        dc.set_color_space(first)
        dc.set_color_space(dc.get_stock_object(20) if stock else dc.create_color_space(color_space(intent=2)))
        dc.delete_object(first)
        dc.select_object(dc.create_brush(0, 255, 0))

    return call


USE, DELETE, DRAW = ("set_color_space", "space"), ("delete_object", "space"), ("rectangle", 20, 20, 30, 30)
COLOR_SPACES = {
    "made": with_space(),
    "used": with_space(USE, DRAW, DELETE),
    "used-kept": with_space(USE),
    "used-narrow": with_space(USE, DELETE, data=color_space(False)),
    "used-twice": with_space(USE, USE, DRAW),
    "deleted-unused": with_space(DELETE),
    "with-icm": with_space(("set_icm_mode", 2), USE, ("set_text_color", 0x102030), DRAW, ("set_icm_mode", 1), DELETE),
    "saved": with_space(("save_dc",), USE, ("restore_dc", -1), USE, DELETE),
    **{
        name: with_space(USE, DRAW, DELETE, data=color_space(**changes))
        for name, changes in {
            "srgb": {"kind": 0x73524742},
            "windows": {"kind": 0x57696E20},
            "intent": {"intent": 1},
            "bad-kind": {"kind": 1},
            "bad-signature": {"signature": 0},
            "bad-version": {"version": 0x300},
            "bad-size": {"size": 100},
            "profile": {"name": PROFILE},
            "profile-narrow": {"wide": False, "name": PROFILE},
        }.items()
    },
    "stock": lambda dc: dc.set_color_space(dc.get_stock_object(20)),
    "slots": with_brushes,
    "as-object": with_space(("select_object", "space"), USE, DELETE),
    "deleted-replaced": replaced(False),
    "deleted-reset": replaced(True),
    "deleted-as-object": replaced(False),
}


def calls(*steps):
    def call(dc):
        for name, *arguments in steps:
            getattr(dc, name)(*arguments)

    return call


def correct(selected, first=0, count=2, on=True):
    def call(dc):
        palette = dc.create_palette(PaletteEntries(((255, 0, 0, 0), (0, 255, 0, 0))))
        if on:
            dc.set_icm_mode(2)
        if selected:
            dc.select_palette(palette)
        dc.color_correct_palette(palette, first, count)

    return call


ICM = {
    **{f"mode{mode}": calls(("set_icm_mode", mode)) for mode in (0, 1, 2, 3, 4, 5, -1)},
    "modes": calls(*(("set_icm_mode", mode) for mode in (2, 2, 3, 1))),
    "profile": calls(("set_icm_profile", PROFILE), DRAW),
    "profile-narrow": calls(("set_icm_profile", PROFILE.encode())),
    "profile-on": calls(("set_icm_mode", 2), ("set_icm_profile", PROFILE), DRAW),
    "profile-missing": calls(("set_icm_profile", "none.icm")),
    "profile-missing-narrow": calls(("set_icm_profile", b"none.icm")),
    "profile-empty": calls(("set_icm_profile", "")),
    "correct": correct(True),
    "correct-off": correct(True, on=False),
    "correct-unselected": correct(False),
    "correct-range": correct(True, 1, 9),
    "correct-stock": lambda dc: dc.color_correct_palette(dc.get_stock_object(15), 0, 2),
}
ESCAPES = {f"named-{driver}": calls(("named_escape", driver, 19, b"\3\0abc")) for driver in ("own.dll", "none", "")}


PIXEL_FORMAT = struct.pack("<HHI4B", 40, 1, 0x28, 0, 32, 0, 0).ljust(23, b"\0") + b"\x18" + bytes(16)
OPENGL = {
    "bitmap": calls(("set_pixel_format", PIXEL_FORMAT)),
    "gls": calls(("add_gls_record", b"abcdefgh")),
    "gls-bounded": calls(("add_gls_record", b"abcdefgh", (30, 31, 90, 91))),
}

# Comments


def multiformats(*others, output=(0, 0, 128, 128)):
    """The comment that has a picture as an EMF, after its ``others``, each (signature, version, data)."""
    picture = Metafile.build([fixed.Rectangle(40, 40, 60, 60)], bounds=(40, 40, 59, 59), frame=(0, 0, 3387, 3384))
    formats = [*others, (0x464D4520, 0x10000, picture.to_bytes())]
    offset, table, data = 28 + 16 * len(formats), b"", b""
    for signature, version, content in formats:
        table += struct.pack("<4I", signature, version, len(content), offset + len(data))
        data += content
    return struct.pack("<4sI4iI", b"GDIC", 0x40000004, *output, len(formats)) + table + data


def public(kind, data=b""):
    return struct.pack("<4sI", b"GDIC", kind) + data


BEGIN = public(2, struct.pack("<4iI", 10, 11, 50, 51, 6) + "own\0\0\0".encode("utf-16-le"))
PLUS = b"EMF+" + struct.pack("<HHII4I", 0x4001, 1, 28, 16, 0xDBC01002, 1, 96, 96)
PLUS_ENDS = b"EMF+" + struct.pack("<HHIII", 0x4009, 0, 16, 4, 0xFF00FF00) + struct.pack("<HHII", 0x4002, 0, 12, 0)
WMF = struct.pack("<3HI3H", 1, 9, 0x300, 12, 0, 3, 0) + struct.pack("<IH", 3, 0)
COMMENTS = {
    "private": (b"note",),
    "private-odd": (b"abcde",),
    "private-empty": (b"",),
    "private-short": (b"ab",),
    "spool": (struct.pack("<I", 0) + b"DNOT" + bytes(8),),
    "begin-group": (BEGIN,),
    "group": (BEGIN, public(3)),
    "end-group": (public(3),),
    "windows-metafile": (public(0x80000001, struct.pack("<4I", 0x300, 0, 0, 24) + WMF),),
    "windows-metafile-bare": (public(0x80000001, bytes(16)),),
    "multiformats": (multiformats(),),
    "multiformats-eps": (multiformats((0x46535045, 1, b"%!PS-Adobe-3.0 EPSF-3.0\n")),),
    "unicode-string": (public(0x40, "own\0".encode("utf-16-le")),),
    "unicode-end": (public(0x80),),
    "public-unknown": (public(0x99, b"abcd"),),
    "public-bare": (b"GDIC",),
    "public-pair": (public(0x40),),
    "plus-dual": (PLUS, PLUS_ENDS),
    "plus": (PLUS[:6] + b"\0\0" + PLUS[8:], PLUS_ENDS),
}


def placed_comments():
    """Comments with a rectangle: that of the formats of a picture counts in the bounds, in logical units."""
    before = {
        "": (),
        "-doubled": (("set_map_mode", 8), ("set_window_extent", 50, 50), ("set_viewport_extent", 100, 100)),
        "-clipped": (("intersect_clip_rect", 0, 0, 64, 64),),
    }
    for place, output in {"far": (90, 110, 140, 150), "reversed": (140, 150, 90, 110), "empty": (3, 3, 3, 3)}.items():
        given = {
            "group": public(2, struct.pack("<4iI", *output, 0)),
            "multiformats": multiformats(output=output),
            "multiformats-none": public(0x40000004, struct.pack("<4iI", *output, 0)),
        }
        for name, data in given.items():
            for state, steps in before.items():
                yield f"{name}-{place}{state}", calls(*steps, ("gdi_comment", data))


CALLS = {
    f"{family} {name}": call
    for family, cases in {
        "poly-text": POLY_TEXT,
        "color-space": COLOR_SPACES,
        "icm": ICM,
        "escape": ESCAPES,
        "pixel-format": OPENGL,
        "comment": {name: calls(*(("gdi_comment", data) for data in given)) for name, given in COMMENTS.items()}
        | dict(placed_comments()),
    }.items()
    for name, call in cases.items()
}


def recorded(call, **options):
    recorder = Recorder(fonts=FONTS, **options)
    recorder.rectangle(5, 5, 20, 20)
    call(recorder)
    recorder.rectangle(100, 100, 120, 120)
    return recorder


def test_every_native_recording_has_a_case():
    assert set(CALLS) == set(NATIVE)


# PolyTextOut counts the ink that reaches out of the first character, and turned text a pixel closer.
INK = {f"poly-text {name}" for name in ("empty", "empty-opaque-first", "glyphs", "glyphs-narrow", "escapement")}


def comparable(name, data):
    """The bytes of a file, without the padding that Windows leaves undefined and what is known to differ."""
    data = bytearray(defined_bytes(data))
    at = 0
    while at < len(data):
        kind, size = struct.unpack_from("<2I", data, at)
        if kind == RecordType.EXTTEXTOUTW and name in INK:
            data[at + 8 : at + 24] = bytes(16)
        if kind == RecordType.CREATECOLORSPACEW and name in ("color-space srgb", "color-space windows"):
            data[at + 80 : at + 600] = bytes(520)  # The path of the profile that Windows has for them.
        at += size
    return data.hex()


@pytest.mark.parametrize("name", CALLS)
def test_calls_are_recorded_as_by_windows(name):
    data = recorded(CALLS[name], as_windows=True).to_bytes()
    assert comparable(name, data) == comparable(name, bytes.fromhex(NATIVE[name]))


# Files that are played into a recorder

KEPT = {
    RecordType[name]
    for name in [
        "SETICMMODE",
        "SETCOLORSPACE",
        "DELETECOLORSPACE",
        "CREATECOLORSPACE",
        "CREATECOLORSPACEW",
        "SETICMPROFILEA",
        "SETICMPROFILEW",
        "COLORCORRECTPALETTE",
        "NAMEDESCAPE",
        "COMMENT",
    ]
}


def undrawn(metafile):
    return [record.to_bytes() for record in metafile.records if record.kind in KEPT]


def played(metafile, **options):
    recorder = Recorder(fonts=FONTS)
    omissions = play(metafile, recorder, strict=True, **options)
    return recorder.metafile(), [(omission.record_index, omission.reason) for omission in omissions]


FAMILIES = ("color-space", "icm", "escape", "comment private", "comment spool", "comment begin", "comment group")


@pytest.mark.parametrize("name", [name for name in CALLS if name.startswith(FAMILIES)])
def test_what_draws_nothing_is_recorded_again_from_the_files_of_windows(name):
    native = Metafile.from_bytes(bytes.fromhex(NATIVE[name]))
    again, omissions = played(native)
    assert undrawn(again) == undrawn(native)
    assert omissions == []


ICC = b"icc!"
SPACE = color_space()
LOST = {
    "GLSRECORD record": [system.GlsRecord(b"abcdefgh")],
    "GLSBOUNDEDRECORD record": [system.GlsBoundedRecord((1, 1, 9, 9), b"abcdefgh")],
    "PIXELFORMAT record": [system.PixelFormat(PIXEL_FORMAT)],
    "COLORMATCHTOTARGETW record": [system.ColorMatchToTargetW(2, 0, b"")],
    "FORCEUFIMAPPING record": [fixed.ForceUFIMapping(1, 2)],
    "SETLINKEDUFIS record": [system.SetLinkedUFIs(((1, 2),))],
    "DRAWESCAPE record": [system.DrawEscape(19, b"abcd")],
    "EXTESCAPE record": [system.ExtEscape(19, b"abcd")],
    "a record of the unknown type 200": [UnknownRecord(200, b"abcd")],
    "EMF+ records": [variable.Comment(PLUS), variable.Comment(PLUS_ENDS)],
    "a copy of the whole picture as a WMF, in a comment": [variable.Comment(COMMENTS["windows-metafile"][0])],
    "the other formats of a picture in a comment": [variable.Comment(COMMENTS["multiformats-eps"][0])],
    "the colour profile in a SETICMPROFILEW record": [system.SetICMProfileW(0, "a\0".encode("utf-16-le"), ICC)],
    "the colour space and profile of a CREATECOLORSPACEW record": [system.CreateColorSpaceW(1, SPACE, 0, ICC)],
}


@pytest.mark.parametrize("what", LOST)
def test_what_a_recording_lacks_is_reported_and_never_refused(what):
    metafile = Metafile.build([fixed.Rectangle(1, 1, 9, 9), *LOST[what]], frame=(0, 0, 3388, 3383))
    again, omissions = played(metafile)
    assert RecordType.RECTANGLE in [record.kind for record in again.records]
    assert omissions == [(1, f"Not kept in the recording: {what}")]
    both = RecordingContext(RasterContext(16, 16), Recorder())
    assert [omission.reason for omission in play(metafile, both, strict=True)] == [omissions[0][1]]


@pytest.mark.parametrize("what", ["a record of the unknown type 200", "EMF+ records"])
def test_windows_copies_what_no_call_makes_wherever_the_picture_is_placed(what):
    metafile = Metafile.build([fixed.Rectangle(1, 1, 9, 9), *LOST[what]], frame=(0, 0, 3388, 3383))
    alone, beside = Recorder(as_windows=True), Recorder(as_windows=True)
    for target, recorder in (alone, alone), (RecordingContext(RasterContext(16, 16), beside), beside):
        assert play(metafile, target, strict=True, rect=(20, 20, 40, 60)) == ()
        assert [record for record in recorder.metafile().records if record in LOST[what]] == LOST[what]


def test_windows_copies_the_records_of_a_picture_of_emf_plus_alone():
    header = PLUS[:6] + struct.pack("<H", 0) + PLUS[8:]
    comments = [variable.Comment(header), variable.Comment(PLUS_ENDS)]
    metafile = Metafile.build(comments, frame=(0, 0, 3388, 3383))
    assert play(metafile, recorder := Recorder(as_windows=True), strict=True) == ()
    assert [record for record in recorder.metafile().records if record in comments] == comments


@pytest.mark.parametrize("what", LOST)
@pytest.mark.parametrize("target", [lambda: RasterContext(16, 16), TraceContext])
def test_a_target_that_only_draws_lacks_nothing(what, target):
    metafile = Metafile.build([fixed.Rectangle(1, 1, 9, 9), *LOST[what]], frame=(0, 0, 3388, 3383))
    assert play(metafile, target(), strict=True) == ()


def test_what_an_embedded_picture_loses_is_reported_too():
    picture = Metafile.build([system.GlsRecord(b"abcdefgh")], bounds=(4, 4, 9, 9), frame=(0, 0, 3387, 3384))
    data = struct.pack("<4sI4iI", b"GDIC", 0x40000004, 0, 0, 128, 128, 1)
    data += struct.pack("<4I", 0x464D4520, 0x10000, len(picture.to_bytes()), 44) + picture.to_bytes()
    _, omissions = played(Metafile.build([variable.Comment(data)], frame=(0, 0, 3388, 3383)))
    assert omissions == [(0, "Embedded metafile: Not kept in the recording: GLSRECORD record")]


# Without ``as_windows``


def test_the_texts_of_a_call_are_recorded_to_draw_the_same():
    """Hebrew stays in its order, which a text by itself does not, and a rejected text ends the call."""
    recorder, image = Recorder(fonts=FONTS), RasterContext(128, 128, fonts=FONTS)
    for dc in (recorder, image):
        poly_text(one(MIXED), SECOND, one("BA", 0x100, at=(20, 90)), PLAIN, **HEBREW)(dc)
    metafile = recorder.metafile(frame=(0, 0, 3388, 3383))
    assert [r.kind for r in metafile.records].count(RecordType.EXTTEXTOUTW) == 2
    drawn = RasterContext(128, 128, fonts=FONTS)
    play(metafile, drawn, rect=(0, 0, 128, 128))
    assert drawn.image.tobytes() == image.image.tobytes()
    assert image.image.getcolors() != RasterContext(128, 128).image.getcolors()


@pytest.mark.parametrize("name", [name for name in CALLS if not name.startswith(("poly-text", "comment"))])
def test_the_calls_draw_what_the_files_of_windows_do(name):
    direct, image = RasterContext(128, 128), RasterContext(128, 128)
    direct.rectangle(5, 5, 20, 20)
    CALLS[name](direct)
    direct.rectangle(100, 100, 120, 120)
    metafile = Metafile.from_bytes(bytes.fromhex(NATIVE[name]))
    metafile = replace(metafile, header=replace(metafile.header, frame=(0, 0, 3388, 3383)))
    assert play(metafile, image, rect=(0, 0, 128, 128), strict=True) == ()
    assert image.image.tobytes() == direct.image.tobytes()


def test_a_wmf_holds_none_of_it():
    recorder = WmfRecorder("wmf")
    for name, *arguments in (
        ("set_icm_mode", 2),
        ("set_icm_profile", "a.icm"),
        ("create_color_space", SPACE),
        ("set_pixel_format", PIXEL_FORMAT),
        ("add_gls_record", b"abcd"),
        ("named_escape", "a.dll", 1),
    ):
        with pytest.raises(UnsupportedOperation):
            getattr(recorder, name)(*arguments)
