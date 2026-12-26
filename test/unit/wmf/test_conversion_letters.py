"""Letters of an EMF's text that the code page of its font lacks, in a WMF made of it.

The letters of the font are boxes that lie on whole pixels at the size of the tests, so that their outlines are drawn
as the font is.
"""

from io import BytesIO
from pathlib import Path

import pytest
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from PIL import ImageChops, ImageOps

from pillow_wmf import FontCollection, FontFace, RasterContext, play, wmf
from pillow_wmf.constants import TA_RTLREADING, TRANSPARENT
from pillow_wmf.emf import Metafile, Recorder, fixed, from_wmf
from pillow_wmf.emf import conversion as emf_conversion
from pillow_wmf.mapping import ReferenceDevice
from pillow_wmf.objects import UnicodeText
from pillow_wmf.wmf import conversion as wmf_conversion
from pillow_wmf.wmf import fixed as wmf_fixed
from pillow_wmf.wmf import variable as wmf_variable
from pillow_wmf.wmf.conversion_strokes import hairlines
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).parents[3]
FAMILY = "Letters"
LETTERS = "abc xΔДЖқשל\U0001f600"
LATIN, CYRILLIC, GREEK, HEBREW = (1 << bit for bit in (0, 2, 3, 5))
ALL = LATIN | CYRILLIC | GREEK | HEBREW


def face(letters=LETTERS, codepages=ALL, ascent=800):
    """A font 20 pixels high at 50 units to a pixel. Each letter is a box with a hole and has a height of its own."""
    names = [".notdef", *(f"letter{ord(letter):x}" for letter in letters)]
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(names)
    builder.setupCharacterMap(dict(zip(map(ord, letters), names[1:], strict=True)))
    glyphs = {}
    for index, name in enumerate(names):
        pen = TTGlyphPen(None)
        top = 300 + 50 * (index % 9)
        for box in ((50, 0, 450, top), (350, 100, 150, top - 50)) if name != "letter20" else ():
            left, bottom, right, height = box
            pen.moveTo((left, bottom))
            for point in ((left, height), (right, height), (right, bottom)):
                pen.lineTo(point)
            pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (500, 0 if name == "letter20" else 50) for name in names})
    builder.setupHorizontalHeader(ascent=ascent, descent=-200)
    builder.setupOS2(
        version=1,
        usWinAscent=ascent,
        usWinDescent=200,
        usWeightClass=400,
        ulCodePageRange1=codepages,
        ulCodePageRange2=0,
    )
    builder.setupNameTable({"familyName": FAMILY, "styleName": "Regular"})
    builder.setupPost(underlinePosition=-100, underlineThickness=50)
    data = BytesIO()
    builder.save(data)
    return FontFace(data.getvalue())


@pytest.fixture(scope="module")
def fonts():
    return FontCollection([face()])


@pytest.fixture
def script(load_script):
    return load_script("wmf_conversion_cases.py")


@pytest.fixture
def make(script):
    """An EMF with a text in the font of the tests after some records."""

    def make(string, *records, after=(), font=None, **fields):
        chosen = script["font"](**{"face": FAMILY, "quality": 3} | (font or {}))
        return Metafile.from_bytes(script["emf"](*chosen, *records, script["words"](string, **fields), *after))

    return make


def drawn(metafile, fonts, size=(200, 150)):
    dc = RasterContext(*size, fonts=fonts)
    play(metafile, dc, rect=(0, 0, *size))
    return dc.image.convert("RGB")


def texts(metafile):
    """The charset and the bytes of each text of a WMF."""
    found, charset = [], None
    for record in metafile.records:
        if type(record) is wmf_variable.CreateFontIndirect:
            charset = record.font.charset
        elif type(record) is wmf_variable.ExtTextOut:
            found.append((charset, record.text))
    return found


def shapes(metafile):
    return [record for record in metafile.records if type(record) is wmf_variable.PolyPolygon]


def test_text_that_fits_in_another_code_page_stays_whole(make, fonts):
    metafile = make("ДaЖ")
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert texts(result) == [(204, "ДaЖ".encode("cp1251"))]
    assert drawn(result, fonts) == drawn(metafile, fonts)


STYLES = {
    "plain": ((), {}),
    "without-advances": ((), {"advances": ()}),
    "right-underlined": ((fixed.SetTextAlign(2),), {"x": 150, "font": {"underline": 1, "strikeout": 1}}),
    "centred-on-baseline": ((fixed.SetTextAlign(30),), {"x": 90, "y": 60}),
    "opaque": ((fixed.SetBkMode(2), fixed.SetBkColor(0x80FFFF), fixed.SetTextColor(0x0000FF)), {}),
    "clipped": ((fixed.SetBkColor(0x80FFFF),), {"options": 6, "rectangle": (10, 35, 75, 46)}),
    "raised": ((), {"options": 0x2000, "advances": (12, 0, 14, 5, 12, 5, 13, -5, 12, 0, 12, 2)}),
    "moving": ((fixed.SetTextAlign(1), fixed.MoveToEx(20, 30)), {}),
    "raster-operation": ((fixed.SetROP2(7), fixed.SetPolyFillMode(1)), {}),
    "operation-that-does-nothing": ((fixed.SetROP2(11),), {}),
}


@pytest.mark.parametrize("style", STYLES)
def test_letters_come_from_other_charsets_or_as_outlines(make, script, fonts, style):
    records, fields = STYLES[style]
    # What is drawn next has the state of before.
    after = script["words"]("cab", x=30, y=90), fixed.Rectangle(100, 100, 130, 130)
    metafile = make("aΔbДқc", *records, after=after, **fields)
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert texts(result)[:3] == [(0, b"a b  c"), (161, "Δ".encode("cp1253")), (204, "Д".encode("cp1251"))]
    assert len(shapes(result)) == 1
    assert drawn(result, fonts) == drawn(metafile, fonts)


def test_right_to_left_text_of_two_code_pages_is_drawn_as_outlines(make, fonts):
    metafile = make("של Δab", fixed.SetTextAlign(2), x=150, font={"underline": 1})
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert [text.strip() for _, text in texts(result)] == [b""]
    assert drawn(result, fonts) == drawn(metafile, fonts)


def test_a_letter_of_two_units_is_drawn_once(make, fonts):
    metafile = make("a\U0001f600b", advances=(12, 14, 0, 12))
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert texts(result) == [(0, b"a  b")]
    assert drawn(result, fonts) == drawn(metafile, fonts)


def test_a_letter_is_outlined_where_the_font_does_not_cover_its_code_page(make):
    """Windows would take another font for the charset."""
    fonts = FontCollection([face(codepages=LATIN)])
    metafile = make("aДb")
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert texts(result) == [(0, b"a b")]
    assert len(shapes(result)) == 1
    assert drawn(result, fonts) == drawn(metafile, fonts)


def test_a_letter_that_the_font_lacks_is_drawn_as_its_box(make, fonts):
    metafile = make("aΔ\u0915b")
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert len(shapes(result)) == 1
    assert texts(result) == [(0, b"a  b"), (161, "Δ".encode("cp1253"))]


def test_outline_turns_with_the_font(make, fonts):
    metafile = make("қ", x=60, y=120, font={"escapement": 900, "orientation": 900})
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert len(shapes(result)) == 1
    boxes = (ImageOps.invert(drawn(each, fonts)).getbbox() for each in (result, metafile))
    # An edge of a turned letter is rounded otherwise than that of a polygon.
    assert all(abs(outline - text) <= 1 for outline, text in zip(*boxes, strict=True))


@pytest.mark.parametrize("operation", [6, 11, 13])
def test_the_turned_ground_of_a_text_has_its_colour_with_any_operation(make, fonts, operation):
    turned = (fixed.SetWorldTransform(0.8, 0.6, -0.6, 0.8, 40.0, 0.0),)
    style = fixed.SetROP2(operation), fixed.SetBkColor(0x80FFFF)
    metafile = make(" ", *turned, *style, options=2, rectangle=(10, 10, 75, 46))
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert (255, 255, 128) in dict((color, count) for count, color in drawn(result, fonts).getcolors())
    assert drawn(result, fonts) == drawn(metafile, fonts)


def test_windows_way_keeps_the_question_marks(make, fonts):
    result = wmf.from_emf(make("aΔb"), fonts=fonts, embed=False, as_windows=True)
    assert [text for _, text in texts(result)] == [b"a?b"]


@pytest.mark.parametrize("mode", [2, 3, 4, 5, 6])
def test_turned_and_raised_text_goes_up_on_a_page_that_counts_upwards(make, fonts, mode):
    """The angles of a font run the way the page does, but a rise is up on any."""
    result = wmf.from_emf(make("ab", font={"escapement": 300, "orientation": 300}), fonts=fonts, embed=False, mode=mode)
    fonts_made = [r.font for r in result.records if type(r) is wmf_variable.CreateFontIndirect]
    assert (fonts_made[-1].escapement, fonts_made[-1].orientation) == (-300, -300)
    result = wmf.from_emf(make("ab", options=0x2000, advances=(12, 4, 12, 0)), fonts=fonts, embed=False, mode=mode)
    (text,) = (record for record in result.records if type(record) is wmf_variable.ExtTextOut)
    assert text.advances[1] > 0


@pytest.mark.parametrize("charset", [177, 0])
@pytest.mark.parametrize("alignment", [0, 0x100])
def test_letters_in_a_given_order_stay_text(make, fonts, charset, alignment):
    """A player of the WMF would turn the Hebrew ones round if the option weren't there."""
    page = fixed.SetTextAlign(alignment)
    fields = {"font": {"charset": charset}, "advances": (12, 11, 13, 12)}
    metafile = make("aשקb", page, options=0x1000, **fields)
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert not shapes(result)
    assert all(record.options == 0x1000 for record in result.records if type(record) is wmf_variable.ExtTextOut)
    assert drawn(result, fonts) == drawn(metafile, fonts) != drawn(make("aשקb", page, **fields), fonts)


@pytest.mark.parametrize("first", ["aaaa", "aΔДc"])
def test_a_text_goes_on_from_the_end_of_the_one_before(make, script, fonts, first):
    """On a page whose units are larger than pixels that is between two of its points."""
    page = fixed.SetMapMode(8), fixed.SetWindowExtEx(110, 60), fixed.SetViewportExtEx(128, 128)
    moving = fixed.SetTextAlign(25), fixed.SetViewportOrgEx(42, 108), fixed.MoveToEx(0, -2)
    after = (script["words"]("b", advances=(), mode=1),)
    metafile = make(first, *page, *moving, after=after, font={"height": -7}, advances=(4, 3, 4, 3), mode=1)
    assert drawn(wmf.from_emf(metafile, fonts=fonts, embed=False), fonts) == drawn(metafile, fonts)


@pytest.mark.parametrize("height", [-5, -8])
def test_an_outlined_letter_keeps_strokes_thinner_than_a_pixel(make, fonts, height):
    metafile = make("שΔק", font={"height": height}, advances=(6, 6, 6))
    result = wmf.from_emf(metafile, fonts=fonts, embed=False)
    assert shapes(result)
    letters, outlined = (sum(drawn(each, fonts).convert("L").histogram()[:128]) for each in (metafile, result))
    assert outlined >= letters


@pytest.mark.parametrize(
    "pen",
    [{"style": 0x10002, "width": 9}, {"style": 0x10000, "width": 9, "brush_style": 2, "hatch": 4}],
    ids=["dotted", "hatched"],
)
def test_the_pen_of_the_picture_does_not_stroke_an_outlined_letter(make, script, fonts, pen):
    chosen = script["ext_pen"](index=2, **pen)
    plain, result = (
        wmf.from_emf(make("שΔק", *pens, font={"height": -5}, advances=(6, 6, 6)), fonts=fonts, embed=False)
        for pens in ((), chosen)
    )
    assert any(type(record) is wmf_variable.Polyline for record in result.records)
    assert drawn(result, fonts) == drawn(plain, fonts)


def box(left, top, right, bottom, width):
    outer = [(left, top), (right, top), (right, bottom), (left, bottom)]
    left, top, right, bottom = left + width, top + width, right - width, bottom - width
    return [outer, [(left, top), (left, bottom), (right, bottom), (right, top)]]


def test_only_strokes_that_rounding_removes_get_hairlines():
    assert hairlines(box(2, 2, 9, 9, 1)) == []
    assert hairlines(box(1.75, 2, 9.75, 9, 0.5)) == [
        [(2.0, 3.4375), (2.0, 8.4375)],
        [(3.4375, 8.4375), (8.4375, 8.4375)],
    ]


def test_only_the_reach_of_a_wmf_is_searched_for_thin_strokes():
    wide = [[(-1e9, 2.1), (1e9, 2.1), (1e9, 2.4), (-1e9, 2.4)]]
    assert hairlines(wide, 50) == [[(-49.5625, 2.25), (49.4375, 2.25)]]


@pytest.mark.parametrize("escapement", [0, 1800])
def test_a_background_stays_where_that_of_the_text_was(make, escapement):
    """A player lays the text of a WMF out anew, and gives a line that goes back another background."""
    font = FontFace.from_path(ROOT / "test/fonts/layout.ttf")
    fonts = FontCollection([font])
    turned = {"face": font.family, "height": -12, "escapement": escapement, "orientation": escapement}
    metafile = make(
        "AB ",
        fixed.SetBkMode(2),
        fixed.SetBkColor(0x00C0F0),
        fixed.SetTextAlign(TA_RTLREADING),
        fixed.SetWorldTransform(0.8660254, 0.5, -0.5, 0.8660254, 60.0, 60.0),
        x=0,
        y=0,
        font=turned,
        advances=(-6, -7, -8),
    )
    converted = wmf.from_emf(metafile, fonts=fonts, embed=False)
    changed = ImageChops.difference(drawn(converted, fonts), drawn(metafile, fonts)).convert("L")
    assert sum(changed.histogram()[1:]) < 50  # Of some 220 pixels; the edges lie within one.


@pytest.mark.parametrize("letters", ["abc", ""])
def test_the_fonts_are_those_of_the_system_unless_given(make, fonts, monkeypatch, letters):
    asked = []
    for module in (emf_conversion, wmf_conversion):
        monkeypatch.setattr(module, "host_fonts", lambda: asked.append(1) or fonts)
    metafile = make(letters) if letters else Metafile.build([], frame=(0, 0, 1000, 1000))
    converted = wmf.from_emf(metafile, embed=False)
    assert converted.to_bytes() == wmf.from_emf(metafile, embed=False, fonts=fonts).to_bytes()
    assert bool(asked) == bool(letters)
    back = from_wmf(converted)
    assert back.to_bytes() == from_wmf(converted, fonts=fonts).to_bytes()
    assert len(asked) == (2 if letters else 0)


def test_a_font_keeps_its_height_on_a_finer_page():
    """GDI rounds a font to whole pixels of each device, so the size that it has on one isn't the one to write."""
    letters = face(ascent=950)
    letters.rounds_scales = True  # As if it had a VDMX table.
    fonts = FontCollection([letters])
    dc = Recorder(fonts=fonts)
    dc.set_graphics_mode(2)
    dc.set_world_transform(0.75, 0, 0, 0.75, 0, 0)
    dc.select_object(dc.create_font(Font(height=28, face_name=FAMILY.encode())))
    dc.text_out(10, 10, b"abc")
    metafile = dc.metafile(frame=dc.frame((0, 0, 200, 100)))
    records = wmf.from_emf(metafile, embed=False, fonts=fonts).records
    (window,) = (record for record in records if isinstance(record, wmf_fixed.SetWindowExt))
    (font,) = (record.font for record in records if type(record).__name__ == "CreateFontIndirect")
    assert window.x > 2000
    assert abs(font.height / 28 - window.x / 200 * 0.75) < 0.1


def test_a_font_with_device_metrics_is_rounded_the_same_way():
    letters = face(ascent=950)
    letters.rounds_scales = True
    fonts = FontCollection([letters])
    dc = Recorder(fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(988, 988)
    dc.set_viewport_extent(1024, 1024)
    dc.select_object(dc.create_font(Font(height=-13, face_name=FAMILY.encode())))
    dc.text_out(10, 10, b"abc")
    metafile = dc.metafile(frame=dc.frame((0, 0, 493, 1024)))
    records = wmf.from_emf(metafile, embed=False, fonts=fonts).records
    (window,) = (record for record in records if isinstance(record, wmf_fixed.SetWindowExt))
    (font,) = (record.font for record in records if type(record).__name__ == "CreateFontIndirect")
    assert round(-font.height * 493 / window.x, 1) == 13.4  # It is 13.47, and 13.5 would become 14.


def test_a_font_with_device_metrics_keeps_its_size_on_a_coarse_page():
    letters = face(ascent=950)
    letters.rounds_scales = True
    fonts = FontCollection([letters])
    dc = Recorder(fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(1000, 1000)
    dc.set_viewport_extent(1341, 1341)
    dc.select_object(dc.create_font(Font(height=16, face_name=FAMILY.encode())))
    dc.text_out(10, 10, b"abc")
    metafile = dc.metafile(frame=dc.frame((0, 0, 1000, 11000)))
    records = wmf.from_emf(metafile, embed=False, fonts=fonts).records
    (window,) = (record for record in records if isinstance(record, wmf_fixed.SetWindowExt))
    (font,) = (record.font for record in records if type(record).__name__ == "CreateFontIndirect")
    assert window.y < 3 * 11000
    assert font.height == 43  # It is 42.9: 21.5 pixels are rounded up, but 42 would be too small at any other size.


@pytest.mark.parametrize("height", [30, 80, 200])
def test_a_font_with_device_metrics_keeps_its_size(height):
    """GDI finds the em in a table, where it is smaller than the cell of the font would have it."""
    letters = face(ascent=950)
    letters.rounds_scales = True
    down = letters.descent * 100 // letters.units_per_em
    letters.device_metrics = {em: (em * 98 // 100, -(em * down // 100) - 1) for em in range(8, 255)}
    fonts = FontCollection([letters])
    dc = Recorder(fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(100, 100)
    dc.set_viewport_extent(103, 103)
    dc.select_object(dc.create_font(Font(height=height, face_name=FAMILY.encode())))
    dc.text_out(10, 10, b"abc")
    metafile = dc.metafile(frame=dc.frame((0, 0, 400, 300)))
    records = wmf.from_emf(metafile, embed=False, fonts=fonts).records
    (window,) = (record for record in records if isinstance(record, wmf_fixed.SetWindowExt))
    (font,) = (record.font for record in records if type(record).__name__ == "CreateFontIndirect")
    assert abs(font.height * 400 / window.x - height * 1.03) < 0.1


@pytest.mark.parametrize("quality", (0, 3))
@pytest.mark.parametrize("height", (0, -12, -13, -16, -20, -31))
@pytest.mark.parametrize(
    "device",
    (ReferenceDevice(), ReferenceDevice((1920, 1200), (677, 423)), ReferenceDevice((1000, 1000), (300, 300))),
    ids=("default", "nearly-square", "square"),
)
def test_the_instructions_of_a_font_see_the_same_em(device, height, quality):
    """The pixels of a device may not be quite square, and a font whose em isn't either is hinted in another way."""
    fonts = FontCollection([FontFace.bundled_sans()])
    dc = Recorder(fonts=fonts, device=device)
    dc.select_object(dc.create_font(Font(height=height, quality=quality, face_name=b"Liberation Sans")))
    dc.text_out(10, 10, b"Height 12")
    metafile = dc.metafile(frame=dc.frame((0, 0, 200, 150)))
    converted = wmf.from_emf(metafile, embed=False, fonts=fonts)
    assert drawn(metafile, fonts).tobytes() == drawn(converted, fonts).tobytes()


@pytest.mark.parametrize("name", ("records", "double-bytes", "small-glyphs", "justification"))
def test_texts_of_bytes_and_of_glyph_numbers_have_a_font_too(name):
    metafile = Metafile.from_bytes((ROOT / f"test/compatibility/emf/emf-text-{name}-unit.emf").read_bytes())
    converted = wmf.from_emf(metafile, embed=False, fonts=FontCollection([FontFace.bundled_sans()]))
    assert any(type(record) is wmf_variable.ExtTextOut for record in converted.records)


@pytest.mark.parametrize("text", (UnicodeText("A日"), "A日".encode("cp932")), ids=("unicode", "bytes"))
def test_a_font_has_no_width_that_would_stretch_letters_of_another(text):
    """The width is that of the font named, and the one that has the letters may have other proportions."""
    dc = Recorder(fonts=FontCollection([FontFace.bundled_sans()]))
    dc.select_object(dc.create_font(Font(height=-13, face_name=b"Liberation Sans", charset=128)))
    for each in (text, b"Alone"):
        count = len(each.text) if isinstance(each, UnicodeText) else len(each)
        dc.ext_text_out(10, 10, each, advances=(13,) * count)
    fonts = dc.fonts
    converted = wmf.from_emf(dc.metafile(frame=dc.frame((0, 0, 200, 150))), embed=False, fonts=fonts)
    shown, widths = None, []
    for record in converted.records:
        if type(record) is wmf_variable.CreateFontIndirect:
            shown = record.font.width
        elif type(record) is wmf_variable.ExtTextOut:
            widths.append(shown)
    assert widths[0] == 0 < widths[1]


@pytest.mark.parametrize("advances", ((), (13,) * 5), ids=("natural", "spaced"))
@pytest.mark.parametrize(
    ("string", "alignment", "written"),
    (
        ("af\u200b i", TA_RTLREADING, b"af i"),
        ("\u200baf", TA_RTLREADING, b"af"),
        ("a\u200f\u200bf", 0, b"af"),
        ("af\u200f\u200b", TA_RTLREADING, b"af"),
        ("א\u200bש", 0, "אש".encode("cp1255")),
    ),
    ids=ascii,
)
def test_marks_that_never_show_make_no_outlines(string, alignment, written, advances):
    if string[0] == "\u200b" and advances:
        written = b" af"  # A blank keeps its gap.
    fonts = FontCollection([FontFace.from_path(ROOT / "test/fonts/any-marks.ttf")])
    dc = Recorder(fonts=fonts)
    dc.select_object(dc.create_font(Font(height=-20, quality=3, face_name=b"Pillow WMF Any Marks")))
    dc.set_text_alignment(alignment)
    dc.set_background_mode(TRANSPARENT)
    dc.ext_text_out(50, 20, UnicodeText(string), advances=advances[: len(string)])
    metafile = dc.metafile(frame=dc.frame((0, 0, 200, 150)))
    converted = wmf.from_emf(metafile, embed=False, fonts=fonts)
    assert drawn(metafile, fonts).tobytes() == drawn(converted, fonts).tobytes()
    assert [text for _, text in texts(converted)] == [written]
    assert not shapes(converted)
