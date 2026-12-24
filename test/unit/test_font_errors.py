"""Extreme LOGFONT/mapping combinations fail the record, not the player."""

import hashlib
from io import BytesIO
from pathlib import Path

import freetype as ft
import pytest
from fontTools.ttLib import TTFont
from PIL import Image, ImageChops

from pillow_wmf import (
    Font,
    FontCollection,
    FontFace,
    FormatError,
    Metafile,
    RasterContext,
    Recorder,
    SystemFontCollection,
    UnsupportedOperation,
    play,
    render,
)
from pillow_wmf.objects import FontRequest, GlyphIndices, UnicodeText

LAYOUT = Path(__file__).resolve().parents[1] / "fonts/layout.ttf"
FONTS = Path(__file__).resolve().parents[1] / "fonts"
BROKEN = FONTS / "broken"


def _layout_font_with(changes):
    with TTFont(LAYOUT) as font:
        for table, attribute, value in changes:
            setattr(font[table], attribute, value)
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


# The fonts in test/fonts/broken, the sha256 of their bytes, and how many fonts Windows' AddFontResourceExW loaded
# from each as the reference workflow installed them.
WINDOWS_LOADED = {
    "hhea-cell.ttf": ("8c300e5e77a03950c07256ce3a0d49a9848a1b37f120aacc14049a9353067528", 0),
    "no-cell.ttf": ("8ec861ab4be73d3a0460207bc7559e98a431eb63f0d2fcd7df1e9effbd28eb08", 0),
    "no-outlines.ttf": ("f3edb2abb4ad3c6c3b6b7589510588b3ee4459ff805e9fb8caa929ac3c0acb73", 0),
    "zero-em.ttf": ("8959b87831b8317a91e8b3b241ef01f66579fe3c67baaa330a4dd3e811d71049", 0),
    "zero-average.ttf": ("a0c18933390d02539725e7ea5d2391d5cba91c6ff309d6b106f6997b3b019538", 1),
    "below-average.ttf": ("405150d1238c4b0c6db176dc3a875ca8ebe58be4bb158a6cbda7637938b56d19", 1),
    "zero-average-reach.ttf": ("e4b3d4fba972bede5817327bea60c0b2248cce49fa6c12ce2acbe30c68dc95ba", 1),
    "intact.ttf": ("6b1a3d1faf7f1802c399f5e31d9dccf48d96a04dde6465759da6f1092c050f69", 1),
    "damaged-glyph.ttf": ("984f291eefcee9bb9daf87ec8d415640c5db75da64dc2e354254ca5a06e04fbc", 1),
    "zero-box.ttf": ("e6eae1ed4eda87987d612908927a7b51c77653984f86cb70a60d470b24c93e62", 1),
    "zero-box-height.ttf": ("f9cf428cac4ac7351c60440e4ab498ddbb1c77d724fcc90a2ab6656a773d99ad", 1),
    "zero-box-span.ttf": ("ce3dbde8ac97f5a93447c9211a589e35d264876bf5a52673c61d8cba335a1e51", 1),
    "zero-advance-max.ttf": ("9878d133874b58c463ff3b29153963dc266390a6c1679a90172cea5c58e54725", 1),
    "zero-extents.ttf": ("586a70c5cb078d17d51242618be752b204f565d0fc9f3420653832d4ad6834a1", 1),
    "zero-points.ttf": ("48661669a1cf3a9087e30d6b8486a41cdfe2fb6bcee656a587fb9c8b3691cb85", 1),
    "zero-max-points.ttf": ("ce9e80c5d1cb70890fb7969b9f44e309ab1cdcd4dc65a1b66a3789352ad1ebc1", 1),
    "zero-max-contours.ttf": ("d32906e360f568527fa19f26851daf56af0aff04853f26d0beb86514dfe23fef", 1),
    "zeroed.ttf": ("50588a7441bf48473ac6485608660f8a2b0d1536e4e2e120d601a1213c635e70", 1),
    "zero-average-empty.ttf": ("7db193636ee950fcd69828e0240afc40f8d7ca1c57d7a18b329662a088ef7a87", 1),
    "zero-average-odd.ttf": ("5ce452f2c1f89d448a99d1d1d8a40cc03816aeded5f0a25e2ce69f9fc5e3f042", 1),
    "inverted-box.ttf": ("1a29a007dc94690825c6acc60a644717e0130a76fa55b3fefd5e38f37e2545d9", 1),
    "sliver-box.ttf": ("2f24f7220ef9b6e92a7c90436cc404f47f1f2b58d727bb21f8dcf7cf25867815", 1),
    "sliver-average.ttf": ("21fcf3b238ba51de78fca395880511cec74d424fe72883fe77a179692f0a21ac", 1),
    "ring.ttf": ("8a717de6183a6d5a8ddc9f93c1d1282bc15a654f295fc66a5e4383f0bb263298", 1),
    "short-points.ttf": ("677b51691ebf547f71a0f780c308e5f2a23ab2e2c2a316e1fc82ec8847b36d2e", 1),
    "short-contours.ttf": ("a3373fceff1ce9b57272f39e158df313e65a11aa2c0e3aa762296caa57e67d22", 1),
    "short-composite.ttf": ("84501118e1b2604e6333e2e2602d45b8e718c8f83d205f5b8f7694516f1c80ba", 1),
    "fpgm-fault.ttf": ("cb7d3e0b60dede60f10a94682c3d8869ae72d36a7fd475b08fdc9bd30d12e4e5", 1),
    "prep-fault.ttf": ("8a8e557c175f378ec2a00718c5fd2e378ce1c2e9fad0feec9fa96e4db3c8f1ca", 1),
    "notdef-only.ttf": ("55a0b7bae03afec6f5c023ce55598b51b62e307dcc60141001823c50445f2415", 1),
    "strikes.ttf": ("31a1210433fb46f80eaee617be4bfba6e82ecdc230be6cde529a78d24a4796e1", 1),
    "strikes-unlent.ttf": ("7b56d1e603d005dd14514b85876ceb213d71a74a9c9357237f3bb4f6c4e6a176", 1),
    "strikes-drawn.ttf": ("fc2ac1353dcb933afeb7c26e011bfc473b253eb79d37b117ce89234aa6e702b6", 1),
    "strike-depth-2.ttf": ("169dafcc901bc40f8d9a05355c071ab2f30961ab553cdb38c9fec197c19d726d", 1),
    "strike-depth-4.ttf": ("1eda9331523bf23991697e5239e3a0ee93027a10221d44c975d2fb0578572484", 1),
    "strike-depth-8.ttf": ("dee3604c1d1a749bfeeb99cd4d0569094170ae1fa93327c504b40ea12700be68", 1),
    "strike-depth-pair.ttf": ("d94791e62d76cb1ac67cbc7a3895328195c6465e810985a2ea8b33bda3c6bc17", 1),
    "strike-format-1-1.ttf": ("99738d449d3c1accc8d6ea044ee8d735e7729d21c9a04694181d2eed22e8eb9f", 1),
    "strike-format-1-2.ttf": ("c20ba174d8466d42c1e4e5a6c1de5c2cec93a0377055ecfa566bba72d7784521", 1),
    "strike-format-1-6.ttf": ("33a30c4daf34f6bdc503efe3efeec9596e9f2b687c1d3fab2097d292b4c1f577", 1),
    "strike-format-1-7.ttf": ("22800264d81d16dc9b325eb1e2db7417d344b156efaf9f5a31515bfb7920e92f", 1),
    "strike-format-1-8.ttf": ("abd4475c7cf630443ad4a60dac8133d69f1902f6806c086ecfbd5a562a5ea742", 1),
    "strike-format-1-9.ttf": ("c6094efa59f442da9bda7565207897159f69b9a68d55aedfb2f2d63a5897f662", 1),
    "strike-format-2-5.ttf": ("ead35e6a6c420be4cab50e3c79a59fea8d614271f879d503ac39f4b29b6b9100", 1),
    "strike-format-3-1.ttf": ("8d54f45e9c3bde5b35fbcb52fd425c0b6185479be508bd67eb24ee3809e49a04", 1),
    "strike-format-3-7.ttf": ("f92d6fd83e6c9b77e36207ba6e09c268e7c9624982f560f0498450f5debfa1ec", 1),
    "strike-format-4-1.ttf": ("98c973f6c19682825e094ed46b93831d5409e604238d269a9fdf7b56d84692c0", 1),
    "strike-format-4-7.ttf": ("771dcc8cc77536eb256fa92e5c713081f372fac85e0c826f63bb5e1d7bc4b09c", 1),
    "strike-format-5-5.ttf": ("ba3fc0186160a029a657f9a9ba41e2e8a729eca705a1e6293951583c0a543848", 1),
    "strike-large.ttf": ("35ade361e57dccb194dd1801531e1063c9171f77cb6b9f8ae5bb15fc399d326d", 1),
    "strike-qualities.ttf": ("0a2e97b8714ea8e50ae8e6fa1f71d4bd781affa65f604f967fbd3f42c109db22", 1),
    "strike-scaled.ttf": ("4181b191cb075db1d3f4751e6e9dc227111afa3aefd9fcca19e895ce9fd5481a", 1),
    "strike-smooth-1-gasp-0.ttf": ("39350e2f9d4deaa8766e64d8da3975dffdd9a4da4afa53505aa66caa3eb79540", 1),
    "strike-smooth-1-gasp-1.ttf": ("cc5e82fe75fb577df856cdfe2c1011c408c11182974e4ef7dc32aa838b836f16", 1),
    "strike-smooth-1-no-gasp.ttf": ("2d70725d741dea857182a8a7ec7123562f5d8e962b4cad876a675852c7d1d02f", 1),
    "strike-smooth-1-symmetric.ttf": ("341f78714a185eaab176ceb81610c8dcef229aa47e55696cf10ab5d4e56b844c", 1),
    "strike-smooth-4-gasp-0.ttf": ("18fc8f5ca4432465ea2f0d1d04f855443331e967dbfcfc7a4cf011ae292aeb94", 1),
    "strike-smooth-4-gasp-1.ttf": ("a060ab57a46c381e2a84513824f851809ed0854f51f6514e45f0d0d46641e30a", 1),
    "strike-smooth-4-no-gasp.ttf": ("bfcea15774f1b69d7664918e235815d7879459778d9fd5bd3f936f44fd40b571", 1),
    "strike-smooth-4-symmetric.ttf": ("4166bcfe601959461bfd72dffcc5ec3c5e71241ac5233cba23457570ab9e517a", 1),
}


@pytest.mark.parametrize("name", sorted(WINDOWS_LOADED))
def test_faces_load_where_windows_loads_them(name, load_script):
    """No outlines, no em, or no Windows cell (hhea's does not count): Windows loads no font, and another stands in."""
    data = load_script("broken_fonts.py")["broken_fonts"]()[name]
    digest, loaded = WINDOWS_LOADED[name]
    assert hashlib.sha256(data).hexdigest() == digest
    if loaded:
        FontFace(data)
        return
    with pytest.raises(FormatError, match="Windows loads no font"):
        FontFace(data)
    family = load_script("broken_fonts.py")["BROKEN"][name][0]
    fonts = SystemFontCollection(paths=[BROKEN / name])
    assert fonts.resolve(Font(height=-16, face_name=family.encode())).family == "Liberation Sans"
    assert [s.reason for s in fonts.substitutions] == ["bundled font"]


@pytest.mark.parametrize(
    ("height", "scale", "drawn"), [(-200, 100, True), (-200, 30000, False), (-32767, 64, False), (-32767, 32767, False)]
)
def test_extreme_font_sizes_draw_or_do_nothing_in_both_playback_modes(face, height, scale, drawn):
    fonts = FontCollection([face])
    recorder = Recorder()
    recorder.set_window_extent(1, 1)
    recorder.set_viewport_extent(1, scale)
    recorder.select_object(
        recorder.create_font(Font(height=height, width=40, face_name=face.family.encode().ljust(32, b"\0")))
    )
    recorder.set_text_alignment(24)
    recorder.text_out(0, 1, b"A")
    recorder.set_pixel(0, 0, 255)
    data = recorder.to_bytes()
    metafile = Metafile.from_bytes(data)
    for strict in (False, True):
        context = RasterContext(16, 16, fonts=fonts)
        assert play(metafile, context, strict=strict) == ()
        assert context.image.getpixel((0, 0)) == (255, 0, 0)
        assert ((0, 0, 0) in {color for _, color in context.image.getcolors()}) == drawn
    with Image.open(BytesIO(data)) as image:
        image.load(size=(16, 16), fonts=fonts)
    assert face.at_size(16) is not None


def _text(face, text, *, height=-24, escapement=0, quality=3, size=64):
    recorder = Recorder()
    recorder.set_background_mode(2)
    recorder.set_background_color(0xC0C0C0)
    recorder.select_object(
        recorder.create_font(
            Font(
                height=height,
                escapement=escapement,
                orientation=escapement,
                quality=quality,
                face_name=face.family.encode(),
            )
        )
    )
    recorder.text_out(4, 8, text)
    return render(recorder.to_bytes(), (size, size), fonts=FontCollection([face]))


@pytest.mark.parametrize(
    ("name", "height"),
    [
        *((name, height) for name in ("strikes.ttf", "strikes-unlent.ttf") for height in (-2, -5, -16, -300)),
        *(("notdef-only.ttf", height) for height in (-2, -5, -16, -24, -300)),
    ],
)
@pytest.mark.parametrize("escapement", [0, 450, 900])
def test_faces_whose_only_outline_is_notdefs_draw_outlines_at_every_size(name, escapement, height):
    """FreeType scales no glyph of such a face while it has strikes; Windows draws its outlines where no strike fits.

    A and B have none: their cells are drawn, with the outlines' advances. The
    strike's own em, 24, is in test_strikes.py (#301).
    """
    face = FontFace.from_path(BROKEN / name)
    font = face.at_size(-height)
    assert [font.glyph(c, 1 << 20).size for c in "AB"] == [(0, 0), (0, 0)]
    assert [font.glyph(c, 1 << 20).advance for c in "AB"] == [round(0.6 * -height), round(0.4 * -height)]
    colors = dict(
        (color, count) for count, color in _text(face, b"AB", height=height, escapement=escapement).getcolors()
    )
    assert set(colors) <= {(255, 255, 255), (192, 192, 192)}
    assert (192, 192, 192) in colors or height == -2


@pytest.mark.parametrize("name", ["fpgm-fault.ttf", "prep-fault.ttf"])
@pytest.mark.parametrize("quality", [3, 4, 5])
@pytest.mark.parametrize("escapement", [0, 900, 450])
def test_failing_font_programs_leave_glyphs_unhinted(name, quality, escapement):
    """Windows draws such a face as the same face without the program."""
    broken, intact = FontFace.from_path(BROKEN / name), FontFace.from_path(BROKEN / "intact.ttf")
    assert not ImageChops.difference(
        _text(broken, b"ABBA", quality=quality, escapement=escapement),
        _text(intact, b"ABBA", quality=quality, escapement=escapement),
    ).getbbox()


@pytest.mark.parametrize("quality", [0, 3, 4, 5, 6])
@pytest.mark.parametrize("escapement", [0, 450, 900, 1800])
def test_text_with_a_glyph_whose_outline_cannot_be_read_draws_nothing(quality, escapement):
    """Not even its opaque cell, as Windows' sheet shows; text without that glyph draws."""
    face = FontFace.from_path(BROKEN / "damaged-glyph.ttf")
    blank = [(64 * 64, (255, 255, 255))]
    assert _text(face, b"ABA", quality=quality, escapement=escapement).getcolors() == blank
    assert _text(face, b"AA", quality=quality, escapement=escapement).getcolors() != blank


@pytest.mark.parametrize("name", ["zero-box.ttf", "zero-box-span.ttf", "zeroed.ttf", "zero-average-empty.ttf"])
@pytest.mark.parametrize("quality", [3, 4, 5])
@pytest.mark.parametrize("escapement", [0, 450, 900])
def test_faces_whose_box_has_no_width_draw_no_text(name, quality, escapement):
    """Not even the opaque cell of text without an outline, as Windows' sheets show."""
    face = FontFace.from_path(BROKEN / name)
    assert not face.draws_text
    blank = [(64 * 64, (255, 255, 255))]
    assert _text(face, b"AB", quality=quality, escapement=escapement).getcolors() == blank
    assert _text(face, b"  ", quality=quality, escapement=escapement).getcolors() == blank


@pytest.mark.parametrize("name", ["zero-box-height.ttf", "zero-advance-max.ttf", "zero-extents.ttf"])
def test_faces_draw_text_whatever_their_box_height_and_hhea_extents(name):
    broken, intact = FontFace.from_path(BROKEN / name), FontFace.from_path(BROKEN / "intact.ttf")
    assert broken.draws_text
    # At 45 degrees Windows draws nothing of a face whose box has no height, and this a strip of its background.
    for escapement in (0, 900) if name == "zero-box-height.ttf" else (0, 450, 900):
        assert not ImageChops.difference(
            _text(broken, b"ABBA", escapement=escapement), _text(intact, b"ABBA", escapement=escapement)
        ).getbbox()


@pytest.mark.parametrize("name", ["zero-points.ttf", "zero-max-points.ttf", "zero-max-contours.ttf"])
@pytest.mark.parametrize("quality", [3, 4, 5])
@pytest.mark.parametrize("escapement", [0, 450, 900])
def test_text_with_a_glyph_past_maxp_draws_nothing(name, quality, escapement):
    """Text with an outline draws nothing, not even its opaque cell; text of spaces draws its cell."""
    face = FontFace.from_path(BROKEN / name)
    assert face.draws_text
    assert face.overflowing == {0, 2, 3}  # .notdef, A and B; not the space.
    blank = [(64 * 64, (255, 255, 255))]
    assert _text(face, b"AB", quality=quality, escapement=escapement).getcolors() == blank
    assert _text(face, b"  ", quality=quality, escapement=escapement).getcolors() != blank


@pytest.mark.parametrize("glyphs", [False, True])
def test_text_with_a_glyph_past_maxp_draws_nothing_under_a_turned_world(glyphs):
    face = FontFace.from_path(BROKEN / "zero-points.ttf")
    images = []
    for text in ("AB", "  "):
        dc = RasterContext(64, 64, fonts=FontCollection([face]))
        dc.set_graphics_mode(2)
        dc.set_world_transform(0.8, 0.6, -0.6, 0.8, 16, 8)
        dc.set_background_mode(2)
        dc.set_background_color(0xC0C0C0)
        dc.select_object(dc.create_font(FontRequest(height=-24, quality=3, face_name=face.family)))
        dc.ext_text_out(0, 0, GlyphIndices([face.cmap[ord(c)] for c in text]) if glyphs else UnicodeText(text))
        images.append(dc.image.getcolors())
    assert images[0] == [(64 * 64, (255, 255, 255))]
    assert images[1] != images[0]


@pytest.mark.parametrize("name", ["cff.otf", "styles.otf"])
def test_a_glyph_past_the_count_of_a_font_has_no_width(name):
    """PostScript outlines have a count of their own, and damage can leave ``maxp`` with fewer."""
    with TTFont(FONTS / name) as font:
        last, past = (font.getGlyphID(font.getBestCmap()[ord(character)]) for character in "AB")
        place = font.reader.tables["maxp"].offset + 4
    assert past > last
    data = bytearray((FONTS / name).read_bytes())
    data[place : place + 2] = (last + 1).to_bytes(2)
    face = FontFace(bytes(data))
    assert _text(face, b"BA") == ImageChops.darker(_text(face, b"A"), _text(face, b"B"))
    for quality in (3, 4, 5):
        assert _text(face, b"BA", quality=quality) != _text(face, b"A", quality=quality)


@pytest.mark.parametrize(("name", "drawn"), [("ring.ttf", ["AB", "AA", "AC"]), ("short-points.ttf", ["AA", "AC"])])
def test_maxp_bounds_simple_glyphs_alone(name, drawn):
    """B has 8 points in 2 contours, as does the composite C; maxp allows the ring face exactly that, and
    short-points one point fewer, for simple glyphs alone."""
    face = FontFace.from_path(BROKEN / name)
    blank = [(64 * 64, (255, 255, 255))]
    assert [text for text in ("AB", "AA", "AC") if _text(face, text.encode()).getcolors() != blank] == drawn


@pytest.mark.parametrize("advanced", [False, True])
def test_a_requested_width_over_an_average_width_of_0(advanced):
    """A box 1 unit wide halves to an average width of 0: GM_COMPATIBLE ignores the width, and GM_ADVANCED draws no
    text at all."""
    face = FontFace.from_path(BROKEN / "sliver-average.ttf")
    assert face.average_width == 0
    dc = RasterContext(64, 64, fonts=FontCollection([face]))
    if advanced:
        dc.set_graphics_mode(2)
    dc.set_background_mode(2)
    dc.set_background_color(0xC0C0C0)
    for width in (0, 20):
        dc.select_object(dc.create_font(FontRequest(height=-24, width=width, quality=3, face_name=face.family)))
        dc.ext_text_out(4, 4 + 30 * bool(width), UnicodeText("  "))
    cells = [dc.image.crop((0, top, 64, top + 30)).getcolors() for top in (0, 30)]
    assert cells[0] != [(64 * 30, (255, 255, 255))]
    assert cells[1] == ([(64 * 30, (255, 255, 255))] if advanced else cells[0])


def test_zero_average_width_is_half_the_box_width_rounded_down():
    """The box spans 21 units; Windows' sheet at a requested width shows 10, not 11."""
    assert FontFace.from_path(BROKEN / "zero-average-odd.ttf").average_width == 10
    assert FontFace.from_path(BROKEN / "zero-average.ttf").average_width == 250


def test_freetype_error_retains_cause(face, monkeypatch):
    def refuse(*_):
        raise ft.FT_Exception(0x17)

    monkeypatch.setattr("pillow_wmf.freetype_face.Face.set_char_size", refuse)
    with pytest.raises(UnsupportedOperation, match="Cannot realize font") as caught:
        face.at_size(40)
    assert isinstance(caught.value.__cause__, ft.FT_Exception)
    assert not face._sizes


def test_realized_size_cache_evicts_least_recently_used(face):
    first = face.at_size(10)
    for size in range(11, 42):
        face.at_size(size)
    assert len(face._sizes) == 32
    # Reusing the oldest size protects it; the next oldest is evicted.
    assert face.at_size(10) is first
    face.at_size(42)
    assert len(face._sizes) == 32
    assert face.at_size(10) is first
    assert all(key[0] != 11 for key in face._sizes)


@pytest.mark.parametrize("size", [10.0, 700.0])
@pytest.mark.parametrize("hint", ["FITTED", "UNFITTED"])
def test_gdiplus_leaves_out_a_glyph_whose_outline_cannot_be_read(load_script, size, hint):
    """And keeps its advance, as GDI+'s sheet shows, whether the glyph is a bitmap or, too large for one, a path.

    No line of DrawString at the larger size fits the picture.
    """
    text = load_script("emfplus_text_fixtures.py")
    strings = load_script("emfplus_string_fixtures.py")
    picture = load_script("emfplus_fixtures.py")["picture"]
    face = FontFace.from_path(BROKEN / "damaged-glyph.ttf")
    images = []
    for draw in ("text", "string")[: 2 if size < 100 else 1]:
        sheet = strings["StringSheet"](hint=text[hint])
        if draw == "text":
            sheet.text("ABA", (4, 100), size, family=face.family)
        else:
            sheet.string("ABA", (4, 0, 120, 120), size, corners=False, family=face.family)
        image = render(picture(sheet).to_bytes(), (128, 128), fonts=FontCollection([face]))
        assert image.info["wmf_font_substitutions"] == ()
        images.append((draw, image.convert("L").getextrema()))
    assert all(low == 0 for _, (low, _) in images)
