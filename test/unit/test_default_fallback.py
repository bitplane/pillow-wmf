"""Text the language pack does not find in a raster or vector face, against native GDI.

``default_fallback.json`` holds what ``probe-windows-default-fallback.py`` and
the ``raster-default`` probe observed for the faces of
``scripts/default_fallback_cases.py`` and ``raster_font.DEFAULT_FAMILIES``
on a 1:1 MM_ANISOTROPIC DC: each run's GetTextExtentExPointW extents
(``partial``), and the faces and LOGFONT heights a metafile DC recorded the
language pack creating for it. Native GDI draws such text in Microsoft Sans
Serif, whose pixels are not kept: Liberation Sans stands in for it here, and
that is reported.
"""

import json
import sys
from pathlib import Path

import pytest

from pillow_wmf import FontCollection, FontFace, FontSubstitution, RasterContext
from pillow_wmf.bitmap_font import BitmapFontFace, is_control
from pillow_wmf.objects import UnicodeText
from pillow_wmf.text import substitutions_drawn
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("default_fallback.json").read_text())["cases"]
STAND_IN = ("Microsoft Sans Serif", "Liberation Sans")
# In runs with a control character the language pack draws OEM and symbol
# faces' own letters in the system face too; those runs are not covered here.
UNCOVERED = {name for name in NATIVE if name.startswith(("fallback-oem-", "fallback-symbol-")) and "control" in name}


@pytest.fixture(scope="module")
def fonts():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import default_fallback_cases  # noqa: PLC0415 - needs the scripts directory
        import raster_font  # noqa: PLC0415

        modules = default_fallback_cases.modules() | raster_font.default_modules()
    finally:
        sys.path.remove(str(ROOT / "scripts"))
    faces = {name: BitmapFontFace.from_bytes(data)[0] for name, data in modules.items()}
    return faces


def collection(faces, **options):
    return FontCollection(list(faces.values()), **options)


def request(face, fields):
    return Font(face_name=face.family.encode(), weight=400, **fields)


def measure(fonts, face, case):
    dc = RasterContext(320, 96, fonts=fonts)
    dc.set_map_mode(8)
    dc.select_object(dc.create_font(request(face, case["font"])))
    advances = dc.measure_text({"x": 16, "y": 24, "text": UnicodeText(case["text"])})[1]
    return list(advances)


def steps(partial):
    return [after - before for before, after in zip((0, *partial), partial, strict=False)]


@pytest.mark.parametrize("name", sorted(set(NATIVE) - UNCOVERED))
def test_cells_take_the_fallback_where_native_does(fonts, name):
    """A cell the font draws advances as natively; one native GDI draws in the system face takes the stand-in.

    Control characters the font lacks are left out: natively the system face
    draws them too, but here the font's default character does.
    """
    case = NATIVE[name]
    face = fonts[case["module"]]
    faces = collection(fonts)
    with substitutions_drawn() as substitutions:
        ours = measure(faces, face, case)
    strike = faces.realize(request(face, case["font"]), face, (1, 1)).primary
    native = steps(case["partial"])
    fallback = False
    for character, own, mine in zip(case["text"], native, ours, strict=True):
        if is_control(character):
            continue
        font = strike.shape(character, 1 << 20, raw=True)[0].advance
        assert (own == font) == (mine == font), (character, own, mine, font)
        fallback |= own != font
    assert {(s.requested, s.selected) for s in substitutions} == ({STAND_IN} if fallback else set())


@pytest.mark.parametrize(
    "name,height",
    [
        ("fallback-anchor-cell-14-control", 14),
        ("fallback-anchor-cell-28-control", 28),
        # PROOF_QUALITY keeps the 14 pixel strike: from the request's 28 the
        # ratio to its ascent and descent is under three quarters, so 21.
        ("fallback-anchor-cell-28-proof-control", 21),
        ("fallback-vector-cell-40-control", 40),
        ("fallback-vector-cell-20-control", 20),
    ],
)
def test_the_fallback_is_microsoft_sans_serif_sized_by_the_request(fonts, name, height):
    case = NATIVE[name]
    assert case["pack_faces"] == ["Microsoft Sans Serif"] and height in case["pack_heights"]
    face = fonts[case["module"]]
    faces = collection(fonts)
    run = faces.realize(request(face, case["font"]), face, (1, 1))
    assert not faces.substitutions
    fallback = run.missing_fallback().primary
    assert faces.substitutions == [FontSubstitution(*STAND_IN, "bundled font")]
    sans = FontFace.bundled_sans().realize(Font(height=height, weight=400), (1, 1))
    assert fallback.font.size.y_ppem == sans.font.size.y_ppem


def test_a_supplied_face_draws_the_text_unreported(fonts):
    face = fonts["fallback-anchor.fon"]
    link = FontFace.from_path(ROOT / "test/fonts/dbcs.ttf")
    faces = collection(fonts | {"link": link}, aliases={"Microsoft Sans Serif": link.family})
    run = faces.realize(request(face, {"height": 14}), face, (1, 1))
    glyphs = run.shape("BA\x01B", 1 << 20)
    assert glyphs[1] == run.missing_fallback().primary.glyph("A", 1 << 20)
    assert glyphs[0] == run.primary.glyph("B", 1 << 20)
    assert not faces.substitutions


def test_a_link_stands_in_for_the_system_face(fonts):
    face = fonts["fallback-anchor.fon"]
    link = FontFace.from_path(ROOT / "test/fonts/dbcs.ttf")
    faces = collection(fonts | {"link": link}, fallbacks={face.family: [link.family]})
    run = faces.realize(request(face, {"height": 14}), face, (1, 1))
    assert run.shape("BA\x01B", 1 << 20)[1] == run.missing_fallback().primary.glyph("A", 1 << 20)
    assert run.missing_fallback().primary.font.family_name == link.family.encode()
    assert not faces.substitutions


def test_glyph_indices_and_runs_past_the_language_pack_keep_the_font(fonts):
    """Native GDI draws the default character's code from the font by glyph index, with character extra or
    explicit vertical advances, as it does for a run the language pack never sees."""
    face = fonts["fallback-anchor.fon"]
    faces = collection(fonts)
    run = faces.realize(request(face, {"height": 14}), face, (1, 1))
    assert run.glyph_index(0x41, 1 << 20) == run.primary.glyph("A", 1 << 20)
    assert run.shape("BA\x01B", 1 << 20, raw=True)[1] == run.primary.glyph("A", 1 << 20)
    assert not faces.substitutions
