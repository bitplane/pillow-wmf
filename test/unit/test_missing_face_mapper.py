"""The face GDI's mapper realizes for a family that is missing, at every height, weight and setting.

``missing_face_mapper.json`` holds what the ``missing-styles`` probe's
``mapper.json`` found, as ``scripts/missing_style_cases.py`` compacts it
(``python missing_style_cases.py mapper.json``): the strikes of Windows'
raster faces, the style of the default face realized at each weight, the
heights at which a raster face was realized instead, the faces OUT_TT_ONLY_PRECIS
realized there, the one font OUT_PS_ONLY_PRECIS realized, and the
realizations of every weight at some heights. No pixels are kept.

Faces of boxes stand in for the default faces, and raster faces with the
same strikes for Windows' raster ones.
"""

import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from pillow_wmf import BitmapFontFace, FontCollection, Recorder, SystemFontCollection, render
from pillow_wmf.font import FontFace, simulates_bold
from pillow_wmf.text import DEFAULT_FACES, WINDOWS_RASTER_STRIKES, hinted_category
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
MAPPER = json.loads(Path(__file__).with_name("missing_face_mapper.json").read_text())
SCALE = 1, 1
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import missing_style_cases as cases
finally:
    sys.path.remove(str(ROOT / "scripts"))
OUT_TT_ONLY_PRECIS, OUT_PS_ONLY_PRECIS = 7, 10
SETTINGS = [settings for settings in cases.MAPPER_SETTINGS if settings[0] != OUT_PS_ONLY_PRECIS]
# Heights about every strike, at which each setting is checked; the first is checked at every height.
SAMPLED = (0, 2, -2, 3, 4, -4, 11, -11, 12, -12, 13, -13, 14, 15, -15, 25, -25, 32, -32, 37, -37, 46, -40, 100)


@pytest.fixture(scope="module")
def collection():
    faces = []
    for family in DEFAULT_FACES.values():
        for weight in (400, 700):
            faces += [FontFace(cases.face_bytes(family, weight, italic)) for italic in (False, True)]
    for family, strikes in MAPPER["strikes"].items():
        faces += BitmapFontFace.from_bytes(cases.raster_bytes(family, strikes))
    return FontCollection([*faces, *system_face()])


def system_face():
    """A stand-in for the System font, of its one strike: a 16-pixel cell, 3 of it leading, at 700."""
    return BitmapFontFace.from_bytes(cases.raster_bytes("System", [[16, 3, 96]], weight=700))


def request(height, weight, italic, hint, precision=4, quality=4, charset=0):
    face = cases.ABSENT.encode().ljust(32, b"\0")
    fields = {"out_precision": precision, "quality": quality, "pitch_and_family": hint}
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
    # The family is present: precision alone does not make it System.
    collection = FontCollection([*arial, *system_face()])
    named = replace(request(-32, 400, 1, 0x22, OUT_PS_ONLY_PRECIS), face_name=b"Arial".ljust(32, b"\0"))
    assert collection.realized_request(named) is named
