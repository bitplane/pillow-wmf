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
their names.
"""

import json
import sys
from pathlib import Path

import pytest
from PIL import ImageChops

from pillow_wmf import FontCollection, render
from pillow_wmf.emfplus.driver_strings import resolve
from pillow_wmf.emfplus.objects import Font as PlusFont
from pillow_wmf.font import FontFace, simulates_bold
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("missing_styles.json").read_text())
FAMILIES = ("Arial", "Times New Roman", "Courier New", "Microsoft Sans Serif")
# Windows draws these in a raster face, MS Sans Serif or MS Serif, which
# the mapper preferred to the default face at weights other than 400 and 700.
RASTER = {name for name, (_, style, *_) in NATIVE["requests"].items() if style is None}
# Courier New Italic and Bold Italic cost the mapper the same at 550, and
# Windows takes the first face of its list.
TIED = {name for name in NATIVE["requests"] if name.split("|")[1:3] == ["550", "1"]}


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
    return lambda: FontCollection(faces)


def gdi_font(fields):
    fields = dict(fields)
    return Font(face_name=fields.pop("face").encode(), **fields)


def case_marks(name):
    if name in RASTER:
        return [pytest.mark.xfail(strict=True, reason="Windows draws a raster face")]
    if name in TIED:
        return [pytest.mark.xfail(strict=True, reason="Windows breaks the tie by the order of its faces")]
    return []


@pytest.mark.parametrize("name", [pytest.param(name, marks=case_marks(name)) for name in NATIVE["requests"]])
def test_gdi_draws_a_missing_family_in_the_style_windows_does(cases, fonts, name):
    face_name, style, weight, _, drawn = NATIVE["requests"][name]
    request = gdi_font(cases.requests()[name])
    face = fonts().resolve(request)
    assert face.family == face_name
    bold = simulates_bold(face.weight, request.weight)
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
