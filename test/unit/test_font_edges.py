"""Raster and vector fonts at the edges of GDI's mapper, loader and text output.

``font_edges.json`` holds what ``probe-windows-font-edges.py`` observed for
the cases and modules of ``scripts/font_edge_cases.py``: ``modules`` the
fonts GDI loaded from each module and the module's digest, ``cases`` each
drawn surface and current position, and ``images`` the surfaces as colour ->
rectangles, white left out. ``substituted`` names the system face GDI drew
other cases in. ``fallback`` lists the cases it drew partly in a system
fallback face and ``thai`` those its Thai shaper changed; neither has its
pixels here. ``averageless`` holds the runs of ``averageless_face_cases``:
the face and metrics realized, ExtTextOutW's results,
GetTextExtentExPointW's extents and the surface. ``positions`` holds, for
the runs that move the current position, where each leaves it, on a drawing
and a metafile DC alike, and where these agree the boxes of the text's
pixels and of the LineTo's after it, and the metafile header's bounds.
"""

import hashlib
import json
import struct
from pathlib import Path

import font_edge_cases
import pytest
from PIL import Image, ImageChops

from pillow_wmf import FontCollection, FontFace, RasterContext, render
from pillow_wmf.bitmap_font import BitmapFontFace, is_control
from pillow_wmf.emf.recorder import Recorder
from pillow_wmf.font_requests import substitutions_drawn
from pillow_wmf.objects import GlyphIndices, UnicodeText
from pillow_wmf.position import CurrentPosition
from pillow_wmf.text_encoding import BLANK_CONTROLS, language_flags
from pillow_wmf.wmf.objects import Font

ROOT = Path(__file__).resolve().parents[2]
NATIVE = json.loads(Path(__file__).with_name("font_edges.json").read_text())


@pytest.fixture(scope="module")
def script():
    return font_edge_cases


@pytest.fixture(scope="module")
def cases(script):
    return script.cases()


@pytest.fixture(scope="module")
def fonts(script):
    faces = []
    for name, data in script.modules().items():
        count, digest = NATIVE["modules"][name]
        assert hashlib.sha256(data).hexdigest() == digest
        loaded = BitmapFontFace.from_bytes(data)
        assert sum(len(face.strikes) for face in loaded) == count
        faces += loaded
    return FontCollection([*faces, FontFace.from_path(ROOT / "test/fonts" / script.OUTLINE_FACE[1])])


def draw(fonts, case):
    """Draw a case as the probe does; the surface and the current position after each output."""
    dc = RasterContext(*case.get("size", (640, 240)), fonts=fonts)
    positions = play(dc, case)
    return dc.image.convert("RGB"), positions


def play(dc, case):
    """Make a case's calls; the current position after each output, if they move it."""
    width, height = case.get("size", (640, 240))
    dc.set_map_mode(8)
    x, y = 24, 24
    if world := case.get("world"):
        x, y = width // 2, height // 2
        m11, m12, m21, m22 = world
        dc.set_graphics_mode(2)
        dc.set_world_transform(m11, m12, m21, m22, x - (m11 * x + m21 * y), y - (m12 * x + m22 * y))
    elif page := case.get("page"):
        x, y = width // 2, height // 2
        dc.set_window_extent(width, height)
        dc.set_viewport_extent(int(width * page[0]), int(height * page[1]))
        dc.set_window_origin(x, y)
        dc.set_viewport_origin(x, y)
    elif case.get("align", 0) & 6:
        x = width // 2
    if zoom := case.get("zoom"):
        numerator, denominator = zoom
        dc.set_window_extent(width * denominator, height * denominator)
        dc.set_viewport_extent(width * numerator, height * numerator)
        x, y = x * denominator // numerator, y * denominator // numerator
    dc.set_mapper_flags(case.get("mapper_flags", 0))
    fields = {"weight": 400, **case["font"]}
    dc.select_object(dc.create_font(Font(face_name=fields.pop("face").encode(), **fields)))
    dc.set_background_color(0xC0C0C0)
    dc.set_background_mode(2 if case.get("opaque", True) else 1)
    dc.set_text_character_extra(case.get("extra", 0))
    dc.set_text_justification(*case.get("justify", (0, 0)))
    update = case.get("update", False)
    dc.set_text_alignment(case.get("align", 0) | update)
    positions = []
    for index, line in enumerate(case["lines"]):
        top, options = y + index * 36, case.get("options", 0)
        if isinstance(line, dict):
            line, options = GlyphIndices(tuple(line["glyphs"])), options | 0x10
        else:
            line = UnicodeText(line) if isinstance(line, str) else bytes(line)
        if update:
            dc.move_to(x, top)
        if case.get("arc"):
            dc.arc_to(x - 21, top - 14, x + 20, top + 15, x + 40, top, x + 40, top + 37)
        for _ in range(2 if update else 1):
            dc.ext_text_out(x, top, line, options=options, advances=tuple(case.get("advances", ())))
            positions.append(list(dc._state.position))
    if line := case.get("line_to"):
        dc.select_object(dc.create_pen(0, 0, 0x0000FF))
        dc.line_to(x + line[0], y + line[1])
    return positions if update else []


def native_image(key, size):
    image = Image.new("RGB", tuple(size), "white")
    for colour, rectangles in NATIVE["images"][key].items():
        for rectangle in rectangles:
            image.paste(tuple(bytes.fromhex(colour)), tuple(rectangle))
    return image


@pytest.mark.parametrize("name", sorted(NATIVE["cases"]))
def test_drawn_surface_matches_native(fonts, cases, name):
    case, native = cases[name], NATIVE["cases"][name]
    image, positions = draw(fonts, case)
    assert ImageChops.difference(image, native_image(native["image"], image.size)).getbbox() is None
    assert positions == native.get("positions", [])


def colour_box(image, colour):
    """The box of the pixels of one colour, given black, red and white ones."""
    other = ImageChops.difference(image, Image.new("RGB", image.size, colour)).convert("L")
    return list(other.point([255] + [0] * 255).getbbox())


@pytest.mark.parametrize("name", sorted(NATIVE["positions"]))
def test_text_leaves_the_current_position_where_native_does(fonts, cases, name):
    """A second run and a line start there, and a recording DC has it in the same place."""
    case, native = cases[name], NATIVE["positions"][name]
    image, positions = draw(fonts, case)
    assert positions == native["positions"]
    for key, colour in (("text", "black"), ("line", "red")):
        if key in native:
            assert colour_box(image, colour) == native[key]
    recorder = Recorder(fonts=fonts)
    assert play(recorder, case) == native["positions"]
    if "bounds" in native:
        assert list(struct.unpack_from("<4i", recorder.to_bytes(), 8)) == native["bounds"]


@pytest.mark.parametrize("context", (RasterContext, Recorder))
def test_moving_to_where_text_ended_starts_from_the_whole_point(fonts, context):
    """The text ends between pixels, and the next run goes on from there unless a MoveTo sets the position anew."""
    dc = context(80, 40, fonts=fonts) if context is RasterContext else context(fonts=fonts)
    dc.set_graphics_mode(2)
    dc.set_world_transform(1.5, 0, 0, 1.5, 0, 0)
    dc.select_object(dc.create_font(Font(face_name=b"PWE Vector", height=24, weight=400)))
    dc.set_text_alignment(1)
    dc.move_to(4, 4)
    dc.ext_text_out(0, 0, UnicodeText("A"), advances=(13,))
    assert dc._state.current == CurrentPosition(None, (6 * 16 + 13 * 24, 6 * 16))
    dc.move_to(*dc._state.position)
    assert dc._state.current.device is None


def test_the_language_pack_moves_the_position_along_the_line(fonts):
    """In logical units: by the pixels where such a run ends, it would leave the line on a scaled page."""
    dc = RasterContext(128, 128, fonts=fonts)
    dc.set_map_mode(8)
    dc.set_window_extent(100, 100)
    dc.set_viewport_extent(96, 64)
    dc.select_object(dc.create_font(Font(face_name=b"PWE Vector", height=-12, weight=400)))
    dc.set_text_alignment(1)
    for y in range(5, 12):
        dc.move_to(5, y)
        dc.ext_text_out(0, 0, UnicodeText("A \u05d0\u05d1"))
        assert dc._state.position[1] == y


def test_a_recorder_keeps_the_end_of_text_through_a_transform_change(fonts):
    """The next run starts where it does on a DC that draws."""
    ends = []
    for dc in (RasterContext(200, 100, fonts=fonts), Recorder(fonts=fonts)):
        dc.set_graphics_mode(2)
        dc.select_object(dc.create_font(Font(face_name=b"PWE Vector", height=24, weight=400)))
        dc.set_text_alignment(1)
        dc.move_to(20, 20)
        for scale in (1.5, 1.25):
            dc.set_world_transform(scale, 0, 0, scale, 0, 0)
            dc.ext_text_out(0, 0, UnicodeText("A"), advances=(13,))
        ends.append(dc._state.current)
    assert ends[0] == ends[1]


@pytest.mark.parametrize(
    "face,placements",
    (
        ("raster", ("compatible", "advanced", "scaled", "quarter")),
        ("vector", ("compatible", "advanced", "scaled", "quarter", "slanted", "escapement", "apart")),
        ("outline", ("compatible", "advanced", "scaled", "quarter", "escapement", "apart-compatible")),
    ),
)
def test_justification_widens_the_break_among_glyph_indices(fonts, cases, face, placements):
    """Native GDI widens each of these runs by as much as the same run of characters.

    Positions are compared with one another here, since it may leave an outline run a pixel from where it ends
    here. Slanted outline glyph indices end a pixel from the characters: ``positions`` has where.
    """
    for placement in placements:
        name = f"spacing-{face}-{placement}-justified"
        text, glyphs, plain = (
            draw(fonts, cases[case])[1]
            for case in (f"{name}-text", f"{name}-glyphs", f"spacing-{face}-{placement}-plain-glyphs")
        )
        assert text == glyphs != plain, name


def falls_back(fonts, case):
    """Whether a case's run has a character the language pack looks for in another face."""
    request = Font(face_name=case["font"]["face"].encode(), height=case["font"]["height"])
    face = fonts._faces.get((case["font"]["face"].casefold(), 400, False))
    if (
        not isinstance(face, BitmapFontFace)
        or not face.scripted
        or case.get("options", 0) & 0x3000
        or case.get("extra")
    ):
        return False
    strike = face.realize(request, (1, 1), codepage=1252 if face.charset == 0 else None)
    for line in case["lines"]:
        text = line if isinstance(line, str) else fonts.decode(request, face, bytes(line)) if type(line) is list else ""
        if any(language_flags(character) in (None, 1) for character in text) and any(
            not strike.finds(character)
            for character in text
            if character not in BLANK_CONTROLS and not "\x80" <= character <= "\x9f" and not character >= ""
        ):
            return True
    return False


def test_language_pack_falls_back_where_native_does(fonts, cases):
    expected = set(NATIVE["fallback"])
    drawn = expected | set(NATIVE["cases"])
    assert {name for name in drawn if falls_back(fonts, cases[name])} == expected


@pytest.mark.parametrize("name", sorted(NATIVE["fallback"]))
def test_runs_native_gdi_finishes_in_a_system_face_still_draw(fonts, cases, name):
    """Text the language pack does not find comes from a stand-in for Microsoft Sans Serif, which is reported;
    control characters still draw the font's default character."""
    with substitutions_drawn() as substitutions:
        image, _ = draw(fonts, cases[name])
    text = "".join(line for line in cases[name]["lines"] if isinstance(line, str))
    if any(not is_control(character) and ord(character) > 0xFF for character in text):
        assert {(s.requested, s.selected) for s in substitutions} == {("Microsoft Sans Serif", "Liberation Sans")}
        assert len(image.getcolors(1 << 20)) > 3
    else:
        assert not substitutions
        assert image.getcolors(3) is not None


@pytest.mark.parametrize("name", sorted(NATIVE["substituted"]))
def test_native_substitutions_are_reported_without_the_system_face(fonts, cases, name):
    """A bundled face stands in for the system face, and that is reported."""
    with substitutions_drawn() as substitutions:
        image, _ = draw(fonts, cases[name])
    assert {substitution.selected for substitution in substitutions} == {"Liberation Sans"}
    assert len(image.getcolors(1 << 20)) > 1


@pytest.mark.parametrize("name", sorted(NATIVE["metafiles"]))
def test_metafile_records_match_native(script, fonts, name):
    key, digest = NATIVE["metafiles"][name]
    data = script.metafiles()[name]
    assert hashlib.sha256(data).hexdigest() == digest
    if key not in NATIVE["images"]:
        # A system face: where playback scales, the record's font transform
        # honours an orientation that raster fonts cannot take.
        image = render(data, script.SIZE, fonts=fonts)
        assert {substitution.reason for substitution in image.info["wmf_font_substitutions"]} == {
            "raster face; Windows substitutes 'Arial'"
        }
        return
    image = render(data, script.SIZE, fonts=fonts).convert("RGB")
    assert ImageChops.difference(image, native_image(key, script.SIZE)).getbbox() is None


@pytest.fixture(scope="module")
def averageless_faces(script):
    return {family: FontFace.from_path(ROOT / "test/fonts/broken" / file) for family, file in script.AVERAGELESS_FACES}


@pytest.mark.parametrize("name", sorted(NATIVE["averageless"]))
def test_faces_without_a_positive_average_width_draw_as_native(script, averageless_faces, name):
    """GDI takes half the width of head's box as the average width where OS/2's is 0, and ignores a requested
    width where it is negative. At an em of 1000 pixels the realized average width is in design units."""
    case, native = script.averageless_face_cases()[name], NATIVE["averageless"][name]
    assert native["face"] == case["font"]["face"] and native["returned"] == [1]
    image, _ = draw(FontCollection(list(averageless_faces.values())), case)
    assert ImageChops.difference(image, native_image(native["image"], image.size)).getbbox() is None
    if case["font"]["height"] == -1000:
        assert averageless_faces[case["font"]["face"]].average_width == native["metrics"][3]


@pytest.mark.parametrize("height", [-100, -300, -600, -1000, -2000])
def test_a_symbol_link_keeps_the_em_of_a_face_drawn_from_outlines(height):
    """Windows' advances of runs whose middle character only the link has, up to ems GDI draws from outlines."""
    base, symbols = (FontFace.from_path(ROOT / "test/fonts" / name) for name in ("encoding.ttf", "symbols.ttf"))
    fonts = FontCollection([base, symbols], fallbacks={base.family: [symbols.family]})
    face = base.family.encode().ljust(32, b"\0")
    for text, advance in (("A", 0.6), ("", 0.5), ("AA", 1.7)):
        dc = RasterContext(16, 16, trace_calls=False, fonts=fonts)
        dc.select_object(dc.create_font(Font(height=height, weight=400, quality=3, face_name=face)))
        dc.set_text_alignment(25)
        dc.move_to(0, 8)
        dc.ext_text_out(0, 0, UnicodeText(text))
        assert dc._state.position == (round(-height * advance), 8)


def test_shaping_links_of_a_face_drawn_from_outlines_are_realized():
    """The second shaping link of the language pack's fallback takes the first's em, though no bitmap is cached."""
    links = {"Pillow WMF Fallback": ["Pillow WMF Fallback Link", "Pillow WMF Upright"]}
    names = ("fallback.ttf", "fallback-link.ttf", "upright.ttf")
    fonts = FontCollection([FontFace.from_path(ROOT / "test/fonts" / name) for name in names], fallbacks=links)
    dc = RasterContext(16, 16, trace_calls=False, fonts=fonts)
    dc.select_object(dc.create_font(Font(height=-1000, weight=400, quality=3, face_name=b"Pillow WMF Fallback")))
    dc.ext_text_out(0, 0, UnicodeText("אב"))
