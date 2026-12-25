"""The letters of a text lie in a converted file where they were, whichever way it is converted."""

from dataclasses import replace
from pathlib import Path

import pytest
from PIL import ImageChops, ImageFilter

from pillow_wmf import BitmapFontFace, FontCollection, FontFace, emf, render, wmf
from pillow_wmf.constants import MM_ANISOTROPIC, TA_RTLREADING
from pillow_wmf.objects import EncodedText, FontRequest, PolyText, UnicodeText

ROOT = Path(__file__).parents[3]
SIZE = 320, 240
UPWARD = {"window": SIZE, "viewport": (320, -240)}
MIRRORED = {"window": (160, 120), "viewport": (-320, 240)}
WIDE = {"window": (400, 200), "viewport": SIZE}
FINE = {"window": (32000, 24000), "viewport": SIZE}
LARGE = {"height": -2000}
READ_BACKWARDS = {"window": SIZE, "layout": 1}


@pytest.fixture(scope="module")
def fonts():
    files = sorted((ROOT / "src/pillow_wmf/fonts").rglob("*.ttf"))
    files += [ROOT / "test/fonts" / name for name in ("hangul.ttf", "hebrew.ttf", "cp932.ttf", "upright.ttf")]
    faces = [*map(FontFace.from_path, files)]
    for name in ("raster.fon", "hebrew-raster.fon"):
        raster = BitmapFontFace.from_path(ROOT / "test/fonts" / name)
        faces += raster if isinstance(raster, tuple) else (raster,)
    return FontCollection(faces)


def written(recorder, text, *, page=None, font=None, alignment=0, opaque=False, extra=0, several=False, **fields):
    """A text on a page, by a recorder of either format."""
    if page or isinstance(recorder, wmf.Recorder):
        page = page or {"window": SIZE}
        if "layout" in page:
            recorder.set_layout(page["layout"])
        recorder.set_map_mode(MM_ANISOTROPIC)
        recorder.set_window_extent(*page["window"])
        recorder.set_window_origin(0, 0)
        if "viewport" in page:
            recorder.set_viewport_extent(*page["viewport"])
            recorder.set_viewport_origin(*(max(-value, 0) for value in page["viewport"]))
    font = {"height": -20, "weight": 400, "quality": 3, "face_name": "Liberation Sans"} | (font or {})
    recorder.select_object(recorder.create_font(FontRequest(**font)))
    recorder.set_text_alignment(alignment)
    recorder.set_background_mode(2 if opaque else 1)
    recorder.set_background_color(0x80FFFF)
    recorder.set_text_color(0xC00000)
    recorder.set_text_character_extra(extra)
    content = UnicodeText(text) if isinstance(text, str) else EncodedText(text)
    if several:
        recorder.poly_text_out([PolyText(60, y, content, 0, None, ()) for y in (60, 90)])
    else:
        recorder.ext_text_out(60, 60, content, **fields)
    if isinstance(recorder, wmf.Recorder):
        return recorder.metafile()
    return recorder.metafile(frame=recorder.frame((0, 0, SIZE[0] - 1, SIZE[1] - 1)))


def misplaced(metafile, converted, fonts, size=None):
    """The pixels that have nothing like them within a pixel in the other's picture, at the ``metafile``'s own size."""
    first = render(metafile.to_bytes(), size, fonts=fonts).convert("RGB")
    pictures = first, render(converted.to_bytes(), first.size, fonts=fonts).convert("RGB")
    found = None
    for each, beside in (pictures, pictures[::-1]):
        low, high = beside.filter(ImageFilter.MinFilter(3)), beside.filter(ImageFilter.MaxFilter(3))
        apart = ImageChops.lighter(ImageChops.subtract(each, high), ImageChops.subtract(low, each))
        for band in apart.split():
            found = band if found is None else ImageChops.lighter(found, band)
    return sum(found.histogram()[61:])


TO_WMF = {
    "hebrew-in-a-symbol-font": ("\u05e9\u05dc\u05d5\u05dd", {"font": {"face_name": "Symbol", "charset": 2}}),
    "rises-on-a-page-that-counts-upwards": (
        "abc",
        {"page": UPWARD, "options": 0x2000, "advances": (20, 0, 20, 10, 20, 0)},
    ),
    "font-without-outlines-on-a-page-that-counts-upwards": (
        "gH",
        {"page": UPWARD, "font": {"face_name": "Pillow WMF Raster"}},
    ),
    "font-without-a-height": ("\u672ca", {"font": {"height": 0}}),
    "borrowed-letter-in-a-narrow-place": ("\uac00x", {"advances": (7, 24), "font": {"height": -100}}),
    "borrowed-letter-over-a-rectangle": (
        "\uae00x",
        {
            "options": 2,
            "rectangle": (201, 158, 243, 178),
            "advances": (7, 24),
            "opaque": True,
            "font": {"height": -100},
        },
    ),
    "picture-on-a-mirrored-page": ("\u05d1 2", {"page": MIRRORED, "options": 2, "rectangle": (50, 50, 120, 100)}),
    "blank-first-on-a-turned-line": (" ad", {"page": WIDE, "alignment": TA_RTLREADING, "font": {"escapement": 2700}}),
    "control-character-in-several-texts": (
        "\n",
        {"page": {"window": (160, 120), "viewport": (320, -240)}, "several": True},
    ),
}


@pytest.mark.parametrize("case", TO_WMF)
def test_the_letters_of_an_emf_stay_in_their_places(fonts, case):
    text, fields = TO_WMF[case]
    metafile = written(emf.Recorder(fonts=fonts), text, **fields)
    lost = []
    found = wmf.from_emf(metafile, fonts=fonts, embed=False, omissions=lost)
    assert not lost
    assert misplaced(metafile, found, fonts) <= 5  # An outline is not drawn quite as the letter.


TO_EMF = {
    "hebrew-before-latin-read-from-the-right": (
        b"\xf9\xec\xe5\xed abc",
        {"alignment": TA_RTLREADING, "font": {"charset": 177}},
    ),
    "spaced-tab-on-a-turned-line": (b"a\tb", {"extra": 3, "font": {"escapement": 1800, "orientation": 1800}}),
    "font-without-outlines-on-a-mirrored-page": (
        b"{a",
        {"page": READ_BACKWARDS, "font": {"charset": 177, "face_name": "Pillow WMF Hebrew Raster"}},
    ),
    "letters-between-the-units-of-a-coarse-page": (
        b"\xe4\xe5",
        {"page": {"window": (107, 80), "viewport": SIZE}, "alignment": 20, "font": {"charset": 255}},
    ),
    "font-without-outlines-whose-letters-are-turned": (
        b"gl",
        {"page": FINE, "opaque": True, "font": {"orientation": 300, "face_name": "Pillow WMF Raster"} | LARGE},
    ),
    "control-in-an-upright-font-on-a-mirrored-page": (
        b"0\x05",
        {"page": READ_BACKWARDS, "font": {"height": -80, "face_name": "@Pillow WMF Upright"}},
    ),
    "font-without-outlines-cut-and-filled-on-a-mirrored-page": (
        b"{a",
        {
            "page": READ_BACKWARDS,
            "opaque": True,
            "options": 6,
            "rectangle": (55, 50, 75, 72),
            "font": {"charset": 177, "face_name": "Pillow WMF Hebrew Raster"},
        },
    ),
    "text-outside-of-the-empty-rectangle-that-cuts-it": (
        b"{a",
        {
            "page": READ_BACKWARDS,
            "options": 6,
            "rectangle": (55, 50, 55, 72),
            "font": {"charset": 177, "face_name": "Pillow WMF Hebrew Raster"},
        },
    ),
    "hangul-on-a-mirrored-page": ("og", {"page": READ_BACKWARDS, "font": {"face_name": "Pillow WMF Hangul"}}),
    "background-of-slanted-text-on-a-mirrored-page": (
        b"g",
        {"page": READ_BACKWARDS, "opaque": True, "font": {"height": -40, "italic": 1}},
    ),
    "background-of-slanted-text-that-rises": (
        b"t",
        {
            "opaque": True,
            "options": 0x2000,
            "advances": (9, -6),
            "font": {"escapement": 900, "italic": 1, "quality": 5},
        },
    ),
    "large-letters-on-a-slope-on-a-mirrored-page": (
        "g",
        {"page": READ_BACKWARDS, "font": {"height": -100, "escapement": 300, "face_name": "Pillow WMF Hebrew"}},
    ),
}


@pytest.mark.parametrize("case", TO_EMF)
def test_the_letters_of_a_wmf_stay_in_their_places(fonts, case):
    text, fields = TO_EMF[case]
    metafile = written(wmf.Recorder(), text, **fields)
    lost = []
    found = emf.from_wmf(metafile, extents=(8467, 6350), fonts=fonts, omissions=lost)
    assert not lost
    assert misplaced(metafile, found, fonts, SIZE) <= 5


@pytest.mark.parametrize(
    "case", ["font-without-outlines-cut-and-filled-on-a-mirrored-page", "background-of-slanted-text-that-rises"]
)
@pytest.mark.parametrize("inch", [72, 96, 300])
def test_polygons_of_a_text_stay_in_their_places_at_another_resolution(fonts, case, inch):
    text, fields = TO_EMF[case]
    metafile = written(wmf.Recorder(), text, **fields)
    metafile = replace(metafile, placeable=wmf.PlaceableHeader(0, 0, *SIZE, inch=inch))
    assert misplaced(metafile, emf.from_wmf(metafile, fonts=fonts), fonts) <= 5


def test_a_letter_between_the_units_of_a_page_leaves_borrowed_letters_their_size(fonts):
    recorder = wmf.Recorder()
    text, fields = TO_EMF["letters-between-the-units-of-a-coarse-page"]
    written(recorder, text, **fields)
    font = FontRequest(height=5, weight=400, quality=5, face_name="Pillow WMF Hebrew")
    recorder.select_object(recorder.create_font(font))
    recorder.ext_text_out(8, 58, EncodedText(b"Hw"))
    metafile = recorder.metafile()
    found = emf.from_wmf(metafile, extents=(8467, 6350), fonts=fonts)
    before, after = (render(m.to_bytes(), SIZE, fonts=fonts).crop((0, 150, 60, 240)) for m in (metafile, found))
    assert before.getcolors() != [(before.width * before.height, before.getpixel((0, 0)))]
    assert before.tobytes() == after.tobytes()
