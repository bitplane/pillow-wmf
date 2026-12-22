"""The face and style GDI and GDI+ draw for a family that is missing.

``missing_styles.json`` holds what ``probe-windows-missing-styles.py``
observed for the requests of ``scripts/missing_style_cases.py``. For each
GDI request: the face realized, the style of its file (none for a raster
face), the weight and slant ``GetTextMetrics`` reports, and the explicit
requests in that face that draw the same pixels. ``metafiles`` names the
explicit requests that draw the same as a real file's request when GDI and
GDI+ play it, and ``emfplus`` the styles of GDI+'s generic family that
draw the same as each missing family and style. No pixels are kept.

Faces of boxes stand in here for the system faces Windows realized, under
their names, and raster faces with the strikes of Windows' for its raster
ones.
"""

import json
import sys
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf import BitmapFontFace, FontCollection, render
from pillow_wmf.emfplus.driver_strings import resolve
from pillow_wmf.emfplus.objects import Font as PlusFont
from pillow_wmf.font import FontFace
from pillow_wmf.font_weight import simulates_bold
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("missing_styles.json").read_text())
MAPPER = json.loads(Path(__file__).with_name("missing_face_mapper.json").read_text())
FAMILIES = ("Arial", "Times New Roman", "Courier New", "Microsoft Sans Serif")


@pytest.fixture(scope="module")
def cases():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import missing_style_cases  # noqa: PLC0415 - needs the scripts directory

        yield missing_style_cases
    finally:
        sys.path.remove(str(ROOT / "scripts"))


@pytest.fixture(scope="module")
def fonts(cases):
    """The faces Windows realized, in every style; Microsoft Sans Serif only upright and regular, as on Windows."""
    faces = [FontFace((ROOT / "test/fonts/layout.ttf").read_bytes())]
    for family in FAMILIES:
        styles = (
            ((400, False),)
            if family == "Microsoft Sans Serif"
            else ((400, False), (700, False), (400, True), (700, True))
        )
        faces += [FontFace(cases.face_bytes(family, weight, italic)) for weight, italic in styles]
    for family, strikes in MAPPER["strikes"].items():
        faces += BitmapFontFace.from_bytes(cases.raster_bytes(family, strikes))
    return lambda: FontCollection(faces)


def gdi_font(fields):
    fields = dict(fields)
    return Font(face_name=fields.pop("face").encode(), **fields)


@pytest.mark.parametrize("name", list(NATIVE["requests"]))
def test_gdi_draws_a_missing_family_in_the_style_windows_does(cases, fonts, name):
    face_name, style, weight, italic, drawn = NATIVE["requests"][name]
    request = gdi_font(cases.requests()[name])
    face = fonts().resolve(request, scale=(1, 1))
    assert face.family == face_name
    raster = style is None
    assert isinstance(face, BitmapFontFace) == raster
    bold = simulates_bold(face.weight, request.weight, outline=not raster)
    if raster:
        # A raster face has no other style: Windows simulates bold and italic,
        # and the request draws as an explicit one at 400 or 700.
        assert bold == (weight >= 700)
        assert drawn == [f"{weight}/{int(bool(italic))}"]
        return
    # Windows' style, and whether it emboldens a regular face: it draws as no explicit request.
    assert (face.weight >= 700, face.italic) == ("Bold" in style, "Italic" in style)
    assert bold == (weight >= 700 and "Bold" not in style) == (not drawn)


def test_the_name_of_a_style_plays_no_part():
    """A missing family named like a bold face, or like a style of an installed one, is drawn as any other."""
    for name, (face, style, weight, italic, drawn) in NATIVE["requests"].items():
        family, *rest = name.split("|")
        if family != "Pillow WMF Absent":
            assert NATIVE["requests"]["|".join(["Pillow WMF Absent", *rest])] == [face, style, weight, italic, drawn]


@pytest.mark.parametrize("player", ["gdi", "gdi+"])
@pytest.mark.parametrize("size", [(640, 240), (209, 130)])
def test_a_real_files_request_draws_as_the_substitutes_bold(cases, fonts, player, size):
    (explicit,) = NATIVE["metafiles"][f"{player}|{size[0]}x{size[1]}"]
    family, weight = explicit.split("/")
    sources = (
        cases.metafile(cases.METAFILE_FONT),
        cases.metafile({**cases.METAFILE_FONT, "face": family, "weight": int(weight)}),
    )
    request, substitute = (render(source, size, playback=player, fonts=fonts()) for source in sources)
    assert ImageChops.difference(request.convert("RGB"), substitute.convert("RGB")).getbbox() is None
    assert [entry.reason for entry in request.info["wmf_font_substitutions"]] == ["family"]


@pytest.mark.parametrize("key", sorted(key for key in NATIVE["emfplus"] if key != "generic"))
def test_emfplus_draws_a_missing_family_in_the_generic_one_and_its_style(cases, fonts, key):
    generic = NATIVE["emfplus"]["generic"]
    family, style = key.split("|")
    (same,) = NATIVE["emfplus"][key]
    collection = fonts()
    missing, face = resolve(collection, PlusFont(20.0, 0, cases.EMFPLUS_STYLES[style], family))
    explicit, generic_face = resolve(collection, PlusFont(20.0, 0, cases.EMFPLUS_STYLES[same], generic))
    assert face is generic_face and face.family == generic
    assert (missing.weight, missing.italic) == (explicit.weight, explicit.italic)
