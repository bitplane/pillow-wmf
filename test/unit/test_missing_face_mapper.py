"""The face GDI's mapper realizes for a family that is missing, at every height, weight and setting.

``missing_face_mapper.json`` holds what the ``missing-styles`` probe's
``mapper.json`` found, as ``scripts/missing_style_cases.py`` compacts it
(``python missing_style_cases.py mapper.json``): the strikes of Windows'
raster faces, the style of the default face realized at each weight, the
heights at which a raster face was realized instead, the faces OUT_TT_ONLY_PRECIS
realized there, the one font OUT_PS_ONLY_PRECIS realized, the realizations
of every weight at some heights, and, from its ``follow-ups.json``, the raster
faces realized for requests with a width, the families realized in every
other charset, and which named faces OUT_PS_ONLY_PRECIS keeps; and, from its
``public-small.json``, what controlled strikes a few pixels high realized,
installed for the session under each raster default's name. No pixels are
kept, nor any metric of a system face but its strikes' heights.

Faces of boxes stand in for the default faces, and raster faces with the
same strikes for Windows' raster ones.
"""

import json
from dataclasses import replace
from functools import cache
from pathlib import Path

import missing_style_cases as cases
import pytest

from pillow_wmf import BitmapFontFace, FontCollection, Recorder, SystemFontCollection, render
from pillow_wmf.font import FontFace
from pillow_wmf.font_weight import simulates_bold
from pillow_wmf.text import (
    DEFAULT_FACES,
    DEFAULT_FONT,
    NATIVE_SUBSTITUTES,
    WINDOWS_RASTER_STRIKES,
    default_face,
    hinted_category,
)
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "test/fonts"
MAPPER = json.loads(Path(__file__).with_name("missing_face_mapper.json").read_text())
SCALE = 1, 1

OUT_TT_ONLY_PRECIS, OUT_PS_ONLY_PRECIS = 7, 10
SETTINGS = [settings for settings in cases.MAPPER_SETTINGS if settings[0] != OUT_PS_ONLY_PRECIS]
# Heights about every strike, at which each setting is checked; the first is checked at every height.
SAMPLED = (0, 2, -2, 3, 4, -4, 11, -11, 12, -12, 13, -13, 14, 15, -15, 25, -25, 32, -32, 37, -37, 46, -40, 100)


@cache
def default_faces():
    faces = []
    for family in DEFAULT_FACES.values():
        for weight in (400, 700):
            faces += [FontFace(cases.face_bytes(family, weight, italic)) for italic in (False, True)]
    for family, strikes in MAPPER["strikes"].items():
        faces += BitmapFontFace.from_bytes(cases.raster_bytes(family, strikes))
    return [*faces, *system_face()]


@pytest.fixture(scope="module")
def collection():
    return FontCollection(default_faces())


def system_face():
    """A stand-in for the System font, of its one strike: a 16-pixel cell, 3 of it leading, at 700."""
    return BitmapFontFace.from_bytes(cases.raster_bytes("System", [[16, 3, 96]], weight=700))


def request(height, weight, italic, hint, precision=4, quality=4, charset=0, *, width=0, face=cases.ABSENT):
    face = face.encode().ljust(32, b"\0")
    fields = {"out_precision": precision, "quality": quality, "pitch_and_family": hint, "width": width}
    return Font(height=height, weight=weight, italic=italic, charset=charset, face_name=face, **fields)


def expected(hint, italic, weight, height, precision=4):
    """The family and style Windows realized, or a raster family, its strike's height and whether it is bold."""
    raster = MAPPER["raster"][f"{hint:#04x}|{italic}"].get(str(height))
    if weight not in (400, 700) and raster and precision != OUT_TT_ONLY_PRECIS:
        family, cell = raster
        return family, cell, weight - 400 > 150
    return DEFAULT_FACES[hinted_category(hint)], MAPPER["styles"][f"{italic}|{weight}"]


def realized(collection, font):
    face = collection.resolve(font, scale=SCALE)
    if isinstance(face, BitmapFontFace):
        strike = face.choose(font, SCALE)[0]
        return face.family, strike.pixel_height, simulates_bold(face.weight, font.weight, outline=False)
    style = " ".join(word for word, used in (("Bold", face.weight >= 700), ("Italic", face.italic)) if used)
    bold = "+bold" if simulates_bold(face.weight, font.weight) else ""
    return face.family, (style or "Regular") + bold


def test_windows_raster_strikes_are_those_probed():
    for family, strikes in MAPPER["strikes"].items():
        assert set(WINDOWS_RASTER_STRIKES[family.casefold()]) == {(cell, leading) for cell, leading, _ in strikes}


@pytest.mark.parametrize("settings", SETTINGS, ids=lambda settings: "|".join(map(str, settings)))
def test_a_missing_family_realizes_as_on_windows(collection, settings):
    """A raster face of a height Windows has takes the request, unless its weight is 400 or 700; else the default."""
    precision, quality, charset = settings
    heights = cases.MAPPER_HEIGHTS if settings == SETTINGS[0] else SAMPLED
    wrong = []
    for hint in cases.MAPPER_HINTS:
        for italic in (0, 1):
            for weight in cases.MAPPER_WEIGHTS:
                for height in heights:
                    font = request(height, weight, italic, hint, precision, quality, charset)
                    want = expected(hint, italic, weight, height, precision)
                    if realized(collection, font) != want:
                        wrong.append((hint, italic, weight, height, want, realized(collection, font)))
    assert not wrong


def test_tt_only_weighs_other_faces_where_a_raster_one_would_win(collection):
    """OUT_TT_ONLY_PRECIS rules raster faces out; where one would have won, Windows weighed every installed face.

    The faces it took then, Cascadia Code, Segoe Script and Gabriola, are none
    a collection of the default faces has, which draws the default.
    """
    for row in MAPPER["tt_only"]:
        hint, italic, weight = (int(value, 0) for value in row.split("|"))
        for height in cases.MAPPER_HEIGHTS:
            font = request(height, weight, italic, hint, precision=OUT_TT_ONLY_PRECIS)
            raster = collection.raster_default(replace(font, out_precision=4), SCALE)
            assert (raster is not None) == (str(height) in MAPPER["raster"][f"{hint:#04x}|{italic}"])
            assert realized(collection, font) == expected(hint, italic, weight, height, OUT_TT_ONLY_PRECIS)


@pytest.mark.parametrize("row", sorted(MAPPER["sweep"]))
def test_every_weight_realizes_as_on_windows(collection, row):
    """The weight picks the default face's style by the mapper's penalty, and only 400 and 700 refuse a raster face."""
    hint, italic, height = (int(value, 0) for value in row.split("|"))
    changes = dict(MAPPER["sweep"][row])
    want = None
    for weight in cases.SWEEP_WEIGHTS:
        if weight in changes:
            entry = changes[weight]
            if isinstance(entry, str):
                want = DEFAULT_FACES[hinted_category(hint)], entry
            else:
                family, cell, bold = entry
                want = family, cell, bold == 700
        assert realized(collection, request(height, weight, italic, hint)) == want, weight


def test_without_the_raster_face_the_default_stands_in_and_is_reported():
    faces = [FontFace(cases.face_bytes("Arial", weight)) for weight in (400, 700)]
    collection = FontCollection(faces)
    face = collection.resolve(request(-32, 0, 0, 0x22), scale=SCALE)
    assert face.family == "Arial"
    assert [entry.reason for entry in collection.substitutions] == ["family; Windows draws 'MS Sans Serif'"]
    # Not where Windows draws the default face.
    collection = FontCollection(faces)
    collection.resolve(request(-33, 0, 0, 0x22), scale=SCALE)
    assert [entry.reason for entry in collection.substitutions] == ["family"]


def test_a_host_with_the_raster_face_draws_in_it(tmp_path):
    path = tmp_path / "sserife.fon"
    path.write_bytes(cases.raster_bytes("MS Sans Serif", MAPPER["strikes"]["MS Sans Serif"]))
    fonts = SystemFontCollection(paths=[path])
    face = fonts.resolve(request(-32, 0, 0, 0x22), scale=SCALE)
    assert isinstance(face, BitmapFontFace) and face.family == "MS Sans Serif"
    assert [(entry.selected, entry.reason) for entry in fonts.substitutions] == [("MS Sans Serif", "family")]
    # At 400 Windows draws Arial, which this host lacks.
    assert fonts.resolve(request(-32, 400, 0, 0x22), scale=SCALE).family == "Liberation Sans"


# What the ``face-metrics`` probe's requests without a name took: the pitch
# and family asked for, the height and the weight, then the face.
UNNAMED = [
    (0x00, 15, 400, "Arial"),
    (0x22, 15, 400, "Arial"),
    (0x01, 15, 400, "Courier New"),
    (0x12, 15, 400, "Times New Roman"),
    (0x00, 0, 0, "MS Sans Serif"),
    (0x01, 13, 0, "Courier"),
    (0x01, 15, 0, "Fixedsys"),
    (0x12, 13, 0, "MS Serif"),
]


@pytest.mark.parametrize(("hint", "height", "weight", "family"), UNNAMED)
def test_a_font_without_a_name_takes_the_face_of_a_missing_family(tmp_path, hint, height, weight, family):
    font = request(height, weight, 0, hint, face="")
    fonts = FontCollection(default_faces())
    assert fonts.resolve(font, scale=SCALE).family == family
    assert not fonts.substitutions
    # Nothing is missing on a host with that face; another is reported in its place.
    strikes = MAPPER["strikes"].get(family)
    path = tmp_path / ("face.fon" if strikes else "face.ttf")
    path.write_bytes(cases.raster_bytes(family, strikes) if strikes else cases.face_bytes(family, 400, 0))
    host = SystemFontCollection(paths=[path])
    assert host.resolve(font, scale=SCALE).family == family
    assert not host.substitutions
    host = SystemFontCollection(paths=[])
    selected = host.resolve(font, scale=SCALE).family
    assert [(entry.requested, entry.selected) for entry in host.substitutions] == [(family, selected)]


@pytest.mark.parametrize("quality", [0, 2, 4])
def test_ps_only_realizes_the_system_stock_font(collection, quality):
    """No default face has PostScript outlines: a missing family realizes System, as the stock font, unsimulated."""
    system = MAPPER["ps_only"]
    for hint in cases.MAPPER_HINTS:
        for italic in (0, 1):
            for weight in cases.MAPPER_WEIGHTS:
                for height in SAMPLED:
                    font = collection.realized_request(
                        request(height, weight, italic, hint, OUT_PS_ONLY_PRECIS, quality)
                    )
                    face = collection.resolve(font, scale=SCALE)
                    strike = face.choose(font, SCALE)[0]
                    assert (face.family, strike.pixel_height) == (system["face"], system["height"])
                    assert simulates_bold(face.weight, font.weight, outline=False) is False
                    assert (face.weight, bool(font.italic)) == (system["weight"], bool(system["italic"]))


def test_ps_only_draws_a_missing_family_in_system():
    """Drawn, too: the System face takes the text, and nothing is substituted."""
    recorder = Recorder()
    font = recorder.create_font(request(-32, 400, 1, 0x22, OUT_PS_ONLY_PRECIS))
    recorder.select_object(font)
    recorder.text_out(4, 8, b"AB")
    arial = [FontFace(cases.face_bytes("Arial", weight)) for weight in (400, 700)]
    image = render(recorder.to_bytes(), (64, 32), fonts=FontCollection([*arial, *system_face()]))
    assert image.info["wmf_font_substitutions"] == ()


CONTROLLED = {cases.INSTALLED: "layout.ttf", cases.CFF_FAMILY: "cff.otf"}
CONTROLLED_RASTERS = {cases.RASTER_FAMILY: "raster.fon", cases.VECTOR_FAMILY: "vector.fon"}


@pytest.fixture(scope="module")
def named_collection(collection):
    """The default faces' and raster faces' stand-ins, with the controlled faces the probe installed."""
    faces = [FontFace((FONTS / name).read_bytes()) for name in CONTROLLED.values()]
    for name in CONTROLLED_RASTERS.values():
        faces += BitmapFontFace.from_bytes((FONTS / name).read_bytes())
    return FontCollection([*collection._faces.values(), *faces])


@pytest.mark.parametrize("face", sorted(MAPPER["ps_named"]))
def test_ps_only_keeps_only_a_postscript_family(named_collection, face):
    """OUT_PS_ONLY_PRECIS realizes a family by name only where it has PostScript outlines.

    TrueType, raster and vector families, installed or default, realize
    the System stock font as a missing one does, with or without a CFF face
    installed. Only the CFF face realizes as at any other precision.
    """
    kept = MAPPER["ps_named"][face] == "kept"
    for hint in cases.PS_ONLY_HINTS:
        for weight in cases.PS_ONLY_WEIGHTS:
            for height in cases.PS_ONLY_HEIGHTS:
                for charset in (0, 1):
                    font = request(height, weight, 1, hint, OUT_PS_ONLY_PRECIS, charset=charset, face=face)
                    realized_font = named_collection.realized_request(font)
                    assert realized_font is (font if kept else DEFAULT_FONT)
    if kept:
        resolved = named_collection.resolve(request(-32, 0, 0, 0x22, OUT_PS_ONLY_PRECIS, face=face))
        assert resolved.family == face and not resolved.truetype


def averaged_collection():
    """Default faces' stand-ins, and raster faces with Windows' strikes but averages of their own, each different."""
    faces, averages = [], iter(range(20, 1000))
    for family in DEFAULT_FACES.values():
        faces += [FontFace(cases.face_bytes(family, weight)) for weight in (400, 700)]
    for family, strikes in MAPPER["strikes"].items():
        widths = [next(averages) for _ in strikes]
        faces += BitmapFontFace.from_bytes(cases.raster_bytes(family, strikes, averages=widths))
    return FontCollection(faces)


@pytest.mark.parametrize("row", [f"{hint:#04x}|{height}" for hint, heights in cases.WIDTH_ROWS for height in heights])
def test_a_width_takes_only_a_strike_that_wide_on_average(row):
    """With a width, a raster default takes the request only where a strike as high as the height rule asks
    is as wide on average; the first face the hints name that has one. Any other width takes the default face."""
    collection = averaged_collection()
    hint, height = (int(value, 0) for value in row.split("|"))
    raster = MAPPER["raster"][f"{hint:#04x}|0"].get(str(height))
    families = {"sans": ("MS Sans Serif", "Small Fonts"), "serif": ("MS Serif",), "mono": ("Fixedsys", "Courier")}
    averages = {
        font.average_width
        for family in families[hinted_category(hint)]
        for face in collection._faces.values()
        if isinstance(face, BitmapFontFace) and face.family == family
        for font in face.strikes
    }
    for weight in (0, 400, 600):
        default = DEFAULT_FACES[hinted_category(hint)], MAPPER["styles"][f"0|{weight}"]
        found = set()
        for width in (*sorted(averages), 1, 19, 1000):
            for signed in (width, -width):
                got = realized(collection, request(height, weight, 0, hint, width=signed))
                if got != default:
                    assert weight != 400 and got[2] == (weight == 600)
                    found.add(tuple(got[:2]))
        assert realized(collection, request(height, weight, 0, hint)) == (
            default if raster is None or weight == 400 else (*raster, weight == 600)
        )
        want = set() if weight == 400 else {tuple(entry) for entry in MAPPER["widths"].get(row, [])}
        assert found == want


def test_a_width_without_the_raster_face_leaves_windows_choice_unknown():
    """Windows' strikes' average widths are not kept: where the collection lacks the raster face, a request
    with a width is reported only as the family's substitution."""
    faces = [FontFace(cases.face_bytes("Arial", weight)) for weight in (400, 700)]
    collection = FontCollection(faces)
    collection.resolve(request(-32, 0, 0, 0x22, width=16), scale=SCALE)
    assert [entry.reason for entry in collection.substitutions] == ["family"]
    # A supplied raster face of the default's name has its own average widths.
    rasters = BitmapFontFace.from_bytes(cases.raster_bytes("MS Sans Serif", [[37, 5, 96]], averages=[16]))
    collection = FontCollection([*faces, *rasters])
    assert collection.resolve(request(-32, 0, 0, 0x22, width=16), scale=SCALE).family == "MS Sans Serif"
    assert collection.resolve(request(-32, 0, 0, 0x22, width=17), scale=SCALE).family == "Arial"


def host_weighed(charset, hint, weight):
    """Where Windows weighed every installed face for a missing family, rather than naming a default: FF_ROMAN
    in the East Asian, Johab and Thai charsets, fixed pitch in the Thai one and FF_MODERN in the Johab one, and
    FIXED_PITCH at 600 in the other charsets that name no face of their own, where a monospaced face of that weight
    is installed. A collection draws the named default there."""
    return (
        hint == 0x12
        and charset in (128, 129, 130, 134, 222)
        or (charset, hint) in ((222, 0x01), (222, 0x31), (130, 0x31))
        or (hint, weight) == (0x01, 600)
        and charset not in NATIVE_SUBSTITUTES
    )


def charset_groups():
    for ranges, row in MAPPER["charsets"].items():
        charsets = []
        for part in ranges.split(","):
            first, _, last = part.partition("-")
            charsets += range(int(first), int(last or first) + 1)
        yield pytest.param(charsets, row, id=ranges)


@pytest.mark.parametrize(("charsets", "row"), list(charset_groups()))
def test_no_raster_default_outside_the_ansi_charsets(collection, charsets, row):
    """In every charset but ANSI and DEFAULT a missing family realizes the charset's default, never a raster face."""
    assert not {0, 1} & set(charsets)
    for charset in charsets:
        for hint in cases.CHARSET_HINTS:
            for weight in cases.CHARSET_WEIGHTS:
                family = row[f"{hint:#04x}|{weight}"]
                if not host_weighed(charset, hint, weight):
                    assert family == default_face(charset, hint)
                else:
                    assert family != default_face(charset, hint)
                for height in cases.CHARSET_HEIGHTS:
                    assert collection.raster_default(request(height, weight, 0, hint, charset=charset), SCALE) is None


@cache
def raster_stand_in(family, strikes):
    return tuple(BitmapFontFace.from_bytes(cases.raster_bytes(family, [list(strike) for strike in strikes])))


def public_rows():
    """Each pass's rows: the controlled strikes installed beside the system's, or in place of the default's own."""
    for pass_name in cases.PUBLIC_PASSES:
        for family in cases.SMALL_FACES:
            strikes = [(cell, leading) for cell, leading in cases.SMALL_STRIKES]
            if pass_name == "withdrawn":
                strikes.append(("none", "none"))
            for cell, leading in strikes:
                yield f"{pass_name}|{family}|{cell}|{leading}"


@pytest.mark.parametrize("row", list(public_rows()))
def test_every_raster_default_takes_a_2_pixel_request_in_a_3_pixel_strike(collection, row):
    """Installed for the session, a controlled strike under a raster default's name is weighed with the system's.

    Under every raster default a request 2 pixels high, of the cell or of
    the character, takes a strike 3 pixels high where none is 2 pixels high,
    and no other height takes a strike one pixel off: a 1-pixel request does
    not take a 2-pixel strike, nor a 3-pixel request a 4-pixel one. Within a
    face the strike of the exact height wins, and of strikes that cost the
    same, the system's, listed first.
    """
    pass_name, family, cell, leading = row.split("|")
    faces = [face for face in collection._faces.values() if isinstance(face, FontFace)]
    for name, strikes in MAPPER["strikes"].items():
        if pass_name == "withdrawn" and name == family:
            strikes = MAPPER["public_remaining"][name]
        strikes = [tuple(strike) for strike in strikes]
        if name == family and cell != "none":
            strikes.append((int(cell), int(leading), 96))
        if strikes:
            faces += raster_stand_in(name, tuple(strikes))
    fonts = FontCollection(faces)
    hint = cases.SMALL_FACES[family]
    want = {}
    for name, entries in MAPPER["public_rows"].get(row, {}).items():
        for entry in entries.split():
            height, strike = entry.split(":")
            cell_height, internal = strike.split("/")
            want[int(height)] = name, int(cell_height), int(internal)
    for height in cases.SMALL_HEIGHTS:
        font = request(height, 0, 0, hint)
        face = fonts.resolve(font, scale=SCALE)
        got = face.family
        if isinstance(face, BitmapFontFace):
            strike = face.choose(font, SCALE)[0]
            got = face.family, strike.pixel_height, strike.internal_leading
        assert got == want.get(height, DEFAULT_FACES[hinted_category(hint)]), height
