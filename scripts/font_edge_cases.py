"""Raster and vector font cases at the edges of GDI's mapper, loader and text output.

``modules`` builds the font modules, each loaded on its own because Windows
may refuse it, and ``cases`` what is drawn with them. A case is JSON data:

- ``font``: LOGFONT fields, on top of weight 400; ``face`` names the face.
- ``lines``: what to draw, from (24, 24) down by ``step`` pixels: bytes as a
  list of codes for ExtTextOutA, a string for ExtTextOutW, or a dictionary
  with ``glyphs`` for glyph indices.
- ``options``, ``advances``, ``align``, ``extra``, ``justify``, ``update``
  and ``opaque`` (default true): ExtTextOut's options and advances and the
  DC's state; ``update`` draws each line twice from the current position.
- ``zoom`` (viewport over window extent), ``world`` (a GM_ADVANCED transform
  about the surface's centre, where the text then starts) and ``page`` (the same
  for a page's extents: a factor for each axis, negative to mirror it).
- ``mapper_flags``: SetMapperFlags before the font is selected.
- ``arc``: ArcTo leaves the current position the first line starts from.
- ``line_to``: last, a thin red LineTo from where the text left the current
  position to a point given from the text's start.
- ``record``: also describe the records a metafile DC makes of the text; with
  ``line_to`` its current positions and bounds instead.

``metafiles`` are played instead of drawn.
"""

from raster_font import (
    FAMILY,
    STRIKES,
    emf_text_bytes,
    fnt_bytes,
    fon_bytes,
    font_bytes,
    pe_bytes,
    strike_glyphs,
    variant_modules,
)
from vector_font import DESCRIPTION, LOADABLE, vector_fnt_bytes

SIZE, SMALL = (640, 240), (200, 60)
CODE_HEIGHT, CODE_ASCENT, CODE_WIDTH = 12, 10, 9
# The outline face of the spacing cases: (family, file in test/fonts).
OUTLINE_FACE = ("Pillow WMF Test Advances", "layout-advances.ttf")
# A byte code font's charsets: OEM, Macintosh, undefined, DEFAULT, SYMBOL,
# East Asian, Thai, Cyrillic, Greek and UTF-8.
CHARSETS = (0, 255, 77, 5, 1, 2, 128, 129, 130, 134, 136, 222, 204, 161, 254)


def code_glyphs(first=0, last=255):
    """Byte code -> a bar with the code's bits beside it, high bit first, in two columns."""
    glyphs = {}
    for code in range(first, last + 1):
        ink = {(0, y) for y in range(1, CODE_ASCENT)}
        ink |= {(3 + 2 * (bit // 4), 2 + 2 * (bit % 4)) for bit in range(8) if code & 0x80 >> bit}
        glyphs[code] = ["".join("#" if (x, y) in ink else "." for x in range(CODE_WIDTH)) for y in range(CODE_HEIGHT)]
    return glyphs


def code_font(face, charset=0, first=0, last=255):
    return fnt_bytes(
        code_glyphs(first, last),
        face=face,
        ascent=CODE_ASCENT,
        internal_leading=1,
        charset=charset,
        first=first,
        last=last,
        default=first + 0x1F,
        break_char=0x20,
    )


def strike(face, height, ascent, leading, **options):
    return fnt_bytes(
        strike_glyphs(height, ascent, leading), face=face, ascent=ascent, internal_leading=leading, **options
    )


def average(font, value):
    """The font with another dfAvgWidth."""
    return font[:91] + value.to_bytes(2, "little") + font[93:]


def fixed_pitch(font, value):
    """The font with another dfPixWidth, its glyphs unchanged."""
    return font[:86] + value.to_bytes(2, "little") + font[88:]


def modules():
    """Font module file name -> bytes."""

    def vector(face, *fonts):
        return fon_bytes(list(fonts), module=face, description=DESCRIPTION % face.encode())

    uneven, equal, pitch, narrow = "PWE Uneven", "PWE Equal", "PWE Pitch", "PWE Narrow"
    result = {
        "raster.fon": font_bytes(),
        "uneven.fon": fon_bytes([strike(uneven, height, height - 1, 0) for height in (8, 22)], module=uneven),
        "small.fon": fon_bytes([strike("PWE Small", 8, 7, 0)], module="PWE Small"),
        "ten.fon": fon_bytes([strike("PWE Ten", 10, 8, 0)], module="PWE Ten"),
        "equal-a.fon": fon_bytes([strike(equal + " A", 14, 11, 2), strike(equal + " A", 14, 12, 4)], module=equal),
        "equal-b.fon": fon_bytes([strike(equal + " B", 14, 12, 4), strike(equal + " B", 14, 11, 2)], module=equal),
        "pitch.fon": fon_bytes(
            [
                fixed_pitch(strike(pitch, 14, 10, 2, pitch_and_family=0x30), 10),
                strike(pitch, 14, 11, 2, pitch_and_family=0x11),
                strike(pitch, 14, 12, 2),
                strike(pitch, 14, 13, 2, pitch_and_family=0x01),
            ],
            module=pitch,
        ),
        "narrow.fon": fon_bytes(
            [average(strike(narrow, 14, 11, 2), 0), strike(narrow, 22, 18, 3)],
            module=narrow,
        ),
        "narrowest.fon": fon_bytes([average(strike("PWE Narrowest", 14, 11, 2), 0)], module="PWE Narrowest"),
        "weights.fon": fon_bytes(
            [strike("PWE Weights", 14, 11, 2), strike("PWE Weights", 20, 16, 3, weight=700)], module="PWE Weights"
        ),
        "ega.fon": variant_modules()["variants.fon"],
        "abc.fon": variant_modules()["abc.fon"],
        "ascii.fon": fon_bytes([code_font("PWE ASCII", first=0x20, last=0x7F)], module="PWE ASCII"),
        "pe.fon": pe_bytes([strike("PWE PE", *metrics) for metrics in STRIKES]),
        "pe64.fon": pe_bytes([strike("PWE PE64", *metrics) for metrics in STRIKES], plus=True),
        "pe-order.fon": pe_bytes(
            [strike("PWE PE Order", 14, 11, 2), strike("PWE PE Order", 14, 12, 4)], identifiers=(20, 10)
        ),
        "pe-vector.fon": pe_bytes([vector_fnt_bytes(face="PWE PE Vector", **LOADABLE)]),
        "mixed.fon": fon_bytes(
            [strike("PWE Mixed Raster", 14, 11, 2), vector_fnt_bytes(face="PWE Mixed Vector", **LOADABLE)],
            module="PWE Mixed",
        ),
        "vector.fon": vector("PWE Vector", vector_fnt_bytes(face="PWE Vector", **LOADABLE)),
        "vector-average.fon": vector(
            "PWE Vector Average", vector_fnt_bytes(face="PWE Vector Average", average=0, **LOADABLE)
        ),
    }
    for charset in CHARSETS:
        result[f"code-{charset}.fon"] = fon_bytes([code_font(f"PWE Code {charset}", charset)], module="PWE Code")
    for charset in (255, 128, 2):
        face = f"PWE Vector {charset}"
        result[f"vector-{charset}.fon"] = vector(face, vector_fnt_bytes(face=face, charset=charset, **LOADABLE))
    for order in ("ab", "ba"):
        face = f"PWE Several {order.upper()}"
        fonts = {
            "a": vector_fnt_bytes(face=face, **LOADABLE),
            "b": vector_fnt_bytes(face=face, special=False, **LOADABLE),
        }
        fixed = vector_fnt_bytes(face=face, fixed=True)
        result[f"several-{order}.fon"] = vector(face, *(fonts[key] for key in order), fixed)
    return result


def _strike_cases(add):
    run = ["AB| \xc0B"]

    def strikes(name, face, height, **font):
        add(name, {"face": face, "height": height, **font}, run)

    for height, width in ((114, 6), (114, 12), (114, 30), (84, 3), (133, 20), (-127, 10), (30, 40), (14, 9), (14, 8)):
        strikes(f"strike-{height}x{width}", FAMILY, height, width=width)
    for height in (217, 218):
        strikes(f"strike-{height}", FAMILY, height)
    for height in (40, 57, 58, 60, 62, 75, 130):
        strikes(f"uneven-{height}", "PWE Uneven", height)
    for height in (48, 56, 58, 70):
        strikes(f"small-{height}", "PWE Small", height)
        strikes(f"ten-{height}", "PWE Ten", height)
    for order in "AB":
        strikes(f"equal-{order.lower()}", f"PWE Equal {order}", 14)
        strikes(f"equal-{order.lower()}-character", f"PWE Equal {order}", -11)
    for pitch in (0, 1, 2, 0x10, 0x12, 0x20, 0x30, 0x31, 0x50):
        strikes(f"pitch-{pitch}", "PWE Pitch", 14, pitch_and_family=pitch)
    for width in (0, 5, 8):
        strikes(f"narrow-{width}", "PWE Narrow", 14, width=width)
        strikes(f"narrowest-{width}", "PWE Narrowest", 14, width=width)
    # The mapper weighs a height against a weight across a family's faces.
    for height in (14, 16, 17, 18, 20, 24):
        for weight in (400, 700):
            strikes(f"weights-{height}-{weight}", "PWE Weights", height, weight=weight)
    for flags in (0, 1):
        add(f"mapper-flags-{flags}", {"face": "Pillow WMF Raster EGA", "height": 14}, run, mapper_flags=flags)
        add(f"mapper-flags-{flags}-square", {"face": FAMILY, "height": 14}, run, mapper_flags=flags)
    add("abc", {"face": "Pillow WMF Raster ABC", "height": 14}, [*run, "".join(map(chr, range(0x20, 0x7F)))])
    for face in ("PWE PE", "PWE PE64", "PWE PE Order", "PWE PE Vector", "PWE Mixed Raster", "PWE Mixed Vector"):
        strikes(f"module-{face[4:].lower().replace(' ', '-')}", face, 14)


def _charset_cases(add):
    printable = [list(range(0x20, 0x50)), list(range(0x50, 0x7F))]
    high = [list(range(0xA0, 0xD0)), list(range(0xD0, 0x100))]
    unicode_text = "A\xc4€─фΩあｱB"
    for charset in CHARSETS:
        face = {"face": f"PWE Code {charset}", "height": CODE_HEIGHT}
        for requested in dict.fromkeys((charset, 1)):
            add(f"code-{charset}-as-{requested}", {**face, "charset": requested}, printable + high)
        add(f"code-{charset}-wide", {**face, "charset": charset}, [unicode_text])
        add(f"code-{charset}-glyphs", {**face, "charset": charset}, [{"glyphs": [0x41, 0xC4, 0x81, 0x100]}])
        add(f"code-{charset}-c1", {**face, "charset": charset}, [list(range(0x80, 0xA0))])
        for requested in {0, 255, 254} - {charset}:
            add(f"code-{charset}-as-{requested}", {**face, "charset": requested}, ["AB"])
    for charset in (128, 129, 130, 134, 136):
        add(
            f"code-{charset}-pairs",
            {"face": f"PWE Code {charset}", "height": CODE_HEIGHT, "charset": charset},
            [[0x41, 0x88, 0x9F, 0x42, 0xB0, 0xA1, 0x43]],
        )
        add(
            f"code-{charset}-vertical",
            {"face": f"@PWE Code {charset}", "height": CODE_HEIGHT, "charset": charset},
            [list(range(0x20, 0x7F, 3))],
        )
    for charset in (0, 255, 128, 2):
        face = {"face": f"PWE Vector {charset}" if charset else "PWE Vector", "height": 20, "charset": charset}
        add(f"vector-{charset}", face, [list(range(0x30, 0x50)), list(range(0xA0, 0xD0, 2)), unicode_text])


def _control_cases(add):
    faces = {
        "all": {"face": "PWE Code 0", "height": CODE_HEIGHT},
        "ascii": {"face": "PWE ASCII", "height": CODE_HEIGHT},
        "vector": {"face": "PWE Vector", "height": 20},
    }
    for key, font in faces.items():
        for code in (*range(0x20), 0x7F, 0x80, 0x81, 0x85, 0x8D, 0x9F, 0xAD):
            add(f"control-{key}-{code:02x}", font, [f"A{chr(code)}B"], size=SMALL, record=True)
        for code in (0x01, 0x09, 0x1B, 0x7F, 0x81):
            add(f"control-{key}-ansi-{code:02x}", font, [[0x41, code, 0x42]], size=SMALL, record=True)
        for name, text in {
            "alone": "\x01",
            "pair": "A\x01\x02B",
            "mixed": "A\x01\x7f\x81B",
            "tab-run": "\t\tA",
            "letters": "AB\x01AB C\x7fA",
        }.items():
            add(f"control-{key}-{name}", font, [text], size=SMALL, record=True)
        for name, state in {
            "advances": {"advances": [12, 9, 15]},
            "extra": {"extra": 2},
            "glyph-index": {},
            "ignore-language": {"options": 0x1000},
            "paired": {"options": 0x2000, "advances": [12, 3, 9, -2, 15, 0]},
            "zoom-3-2": {"zoom": [3, 2]},
            "update": {"update": True},
            "right": {"align": 2},
            "bold-italic": {},
        }.items():
            styled = {**font, "weight": 700, "italic": 1} if name == "bold-italic" else font
            line = {"glyphs": [0x41, 0x01, 0x42]} if name == "glyph-index" else "A\x01B"
            add(f"control-{key}-{name}", styled, [line], size=SMALL, **state)


def _vector_cases(add):
    run = ["AB|CZ "]
    for order in ("AB", "BA"):
        for pitch in (0, 1, 2, 0x10, 0x20, 0x31):
            font = {"face": f"PWE Several {order}", "height": 40, "pitch_and_family": pitch}
            add(f"several-{order.lower()}-{pitch}", font, run)
    for width in (0, 9):
        add(f"vector-average-{width}", {"face": "PWE Vector Average", "height": 40, "width": width}, run)
    # A run read right to left in several parts, turned apart from its
    # escapement: advances that sum to nothing or less.
    font = {"face": "PWE Vector", "height": 30, "escapement": 300}
    text = "AB! C|"
    for name, advances in {
        "positive": [20, 20, 12, 10, 24, 8],
        "zero": [20, 20, -40, 10, 24, -34],
        "negative": [-20, -20, -12, -10, -24, -8],
        "mostly-negative": [20, -30, -12, 10, -24, 8],
    }.items():
        for align in (0, 2, 6):
            add(f"parts-{name}-{align}", font, [text], advances=advances, options=0x80, align=align)
        add(f"parts-{name}-advanced", font, [text], advances=advances, options=0x80, world=[1, 0, 0, 1])
        add(f"parts-{name}-update", font, [text], advances=advances, options=0x80, update=True)
        add(f"parts-{name}-transparent", font, [text], advances=advances, options=0x80, opaque=False)
        add(f"parts-{name}-underline", {**font, "underline": 1}, [text], advances=advances, options=0x80)


def _paired_cases(add):
    font = {"face": FAMILY, "height": 14}
    advances = [12, 3, 10, -4, 6, 0, 9, 5, 11, -7]
    text = ["AB| B"]
    turns = {
        "upright": None,
        "identity": [1, 0, 0, 1],
        "90": [0, 1, -1, 0],
        "180": [-1, 0, 0, -1],
        "270": [0, -1, 1, 0],
        "90-tall": [0, 2, -1, 0],
        "90-wide": [0, 1, -2, 0],
        "180-scaled": [-1.5, 0, 0, -1.25],
        "270-scaled": [0, -1, 3, 0],
    }
    for name, world in turns.items():
        place = {"world": world} if world else {}
        for align in (0, 2, 6, 8, 24):
            add(f"paired-{name}-{align}", font, text, advances=advances, options=0x2000, align=align, **place)
        add(f"paired-{name}-update", font, text, advances=advances, options=0x2000, update=True, **place)
        styled = {**font, "weight": 700, "italic": 1, "underline": 1, "strikeout": 1}
        add(f"paired-{name}-styled", styled, text, advances=advances, options=0x2000, **place)
        add(f"paired-{name}-extra", font, text, advances=advances, options=0x2000, extra=3, **place)


def _spacing_cases(add):
    """Character extra and justification, with and without explicit advances, for characters and for the
    same run as glyph indices, wherever GDI lays a run out in its own way: each face upright, scaled, turned
    and with its glyphs turned apart from the run."""
    faces = {
        "raster": ({"face": FAMILY, "height": 14}, [65, 32, 66, 32, 65]),
        "vector": ({"face": "PWE Vector", "height": 24}, [65, 32, 66, 32, 65]),
        "outline": ({"face": OUTLINE_FACE[0], "height": 20, "quality": 3}, [2, 1, 3, 1, 2]),
    }
    advanced = {"world": [1, 0, 0, 1]}
    places = {
        "compatible": ({}, {}),
        "advanced": ({}, advanced),
        "scaled": ({}, {"world": [1.5, 0, 0, 1.5]}),
        "quarter": ({}, {"world": [0, 1, -1, 0]}),
        "slanted": ({}, {"world": [0.8, 0.6, -0.6, 0.8]}),
        "escapement": ({"escapement": 900, "orientation": 900}, advanced),
        "apart": ({"escapement": 900}, advanced),
        "apart-compatible": ({"escapement": 900}, {}),
    }
    advances = [14, 9, 15, 8, 13]
    states = {
        "advances": {"advances": advances},
        "advances-extra": {"advances": advances, "extra": 4},
        "advances-justified": {"advances": advances, "justify": [2, 12]},
        "plain": {},
        "extra": {"extra": 4},
        "justified": {"justify": [2, 12]},
    }
    for face, (font, glyphs) in faces.items():
        for place, (turn, position) in places.items():
            if face == "raster" and (turn or place == "slanted"):
                # A raster face turns only with the page, by quarter turns.
                continue
            for state, settings in states.items():
                for kind, line in (("text", "A B A"), ("glyphs", {"glyphs": glyphs})):
                    name = f"spacing-{face}-{place}-{state}-{kind}"
                    add(name, {**font, **turn}, [line], size=[200, 200], update=True, **position, **settings)


def _position_cases(add):
    """Two runs that move the current position and a LineTo from where they leave it, on turned, sheared,
    mirrored and scaled pages in both graphics modes. The runs end between pixels where the page lets them."""
    turns = {
        "level": {},
        "quarter": {"escapement": 900, "orientation": 900},
        "slanted": {"escapement": 300, "orientation": 300},
        "quarter-apart": {"escapement": 900},
        "slanted-apart": {"escapement": 300},
        "glyphs-apart": {"orientation": 900},
    }
    worlds = {
        "scaled": [1.5, 0, 0, 1.5],
        "stretched": [1.5, 0, 0, 1.25],
        "90": [0, 1, -1, 0],
        "180": [-1, 0, 0, -1],
        "270": [0, -1.5, 1.5, 0],
        "turned": [0.8, 0.6, -0.6, 0.8],
        "sheared": [1, 0.25, 0.5, 1.25],
        "mirrored-x": [-1.5, 0, 0, 1.5],
        "mirrored-y": [1.5, 0, 0, -1.5],
    }
    places = {f"advanced-{name}": {"world": world} for name, world in worlds.items()}
    pages = {"scaled": [1.5, 1.5], "mirrored-x": [-1.5, 1.5], "mirrored-y": [1.5, -1.5], "mirrored-xy": [-1.5, -1.5]}
    places |= {f"compatible-{name}": {"page": page} for name, page in pages.items()}
    advances, line = [13, 10], [-15, 40]
    vector = {"face": "PWE Vector", "height": 24}
    states = {
        "advances": {"advances": advances},
        "plain": {},
        "advances-right": {"advances": advances, "align": 2},
        "plain-right": {"align": 2},
        "centred": {"align": 6},
        "bottom": {"align": 8},
        "baseline": {"advances": advances, "align": 24},
    }
    common = {"size": [300, 300], "opaque": False, "update": True, "line_to": line, "record": True}
    for place, position in places.items():
        for turn, font in turns.items():
            for state in ("advances", "plain-right"):
                add(
                    f"position-vector-{place}-{turn}-{state}",
                    {**vector, **font},
                    ["AB"],
                    **common,
                    **position,
                    **states[state],
                )
    for place in ("advanced-turned", "compatible-mirrored-x"):
        for turn in ("level", "slanted", "slanted-apart"):
            for state in ("plain", "advances-right", "centred", "bottom", "baseline"):
                name = f"position-vector-{place}-{turn}-{state}"
                add(name, {**vector, **turns[turn]}, ["AB"], **common, **places[place], **states[state])
        for state in ("advances", "plain-right"):
            add(f"position-arc-{place}-{state}", vector, ["AB"], arc=True, **common, **places[place], **states[state])
    # The other kinds of font leave it by the same rule.
    others = {
        "raster": ({"face": FAMILY, "height": 14}, "AB"),
        "outline": ({"face": OUTLINE_FACE[0], "height": 20, "quality": 3}, {"glyphs": [2, 3]}),
    }
    for face, (font, text) in others.items():
        for place, position in places.items():
            if face == "outline" or not place.endswith(("turned", "sheared")):
                for state in ("advances", "advances-right"):
                    add(f"position-{face}-{place}-{state}", font, [text], **common, **position, **states[state])


def _stroke_cases(add):
    """Stroke fonts whose points or baseline fall next to the middle of a pixel: heights on pages that scale them,
    some of which round on the device, and ascents that are no whole number of logical units."""
    for (numerator, denominator), heights in (
        ((5, 4), (26, 53, -53)),
        ((3, 2), (24, 43, 53, 58, -43)),
        ((3, 4), (24, 48)),
        ((6, 5), (25,)),
    ):
        page = [numerator / denominator] * 2
        for height in heights:
            name = f"stroke-page-{numerator}-{denominator}-height-{height}"
            add(name, {"face": "PWE Vector", "height": height}, ["ABCDXZ019"], size=[600, 160], page=page)
    for scale in (1.5, 2.5):
        for place, world, turn in (
            ("scaled", [scale, 0, 0, scale], 0),
            ("180", [-scale, 0, 0, -scale], 0),
            ("mirrored-y", [scale, 0, 0, -scale], 0),
            ("mirrored-x-quarter", [-scale, 0, 0, scale], 900),
            ("270-quarter", [0, -scale, scale, 0], 900),
        ):
            for height in (21, 22, 23):
                font = {"face": "PWE Vector", "height": height, "escapement": turn, "orientation": turn}
                for state, align in (("top", 0), ("bottom", 8)):
                    name = f"stroke-world-{place}-{scale}-height-{height}-{state}"
                    add(name, font, ["AB"], size=[200, 200], world=world, align=align)


def cases():
    result = {}

    def add(name, font, lines, **state):
        if name in result:
            raise ValueError(f"Repeated case {name}")
        result[name] = {"font": font, "lines": lines, **state}

    for section in (
        _strike_cases,
        _charset_cases,
        _control_cases,
        _vector_cases,
        _paired_cases,
        _spacing_cases,
        _position_cases,
        _stroke_cases,
    ):
        section(add)
    return result


# Faces of test/fonts/broken without a positive average width, drawn as the
# selected font: (family, file).
AVERAGELESS_FACES = (
    ("Pillow WMF Zero Average", "zero-average.ttf"),
    ("Pillow WMF Zero Average Reach", "zero-average-reach.ttf"),
    ("Pillow WMF Below Average", "below-average.ttf"),
)
# Faces GDI is asked to link, as (base face, linked font file, its face or
# None): raster and vector faces with an outline one behind them, and outline
# faces with a raster and a vector one.
LINKS = (
    ("PWE Link Raster", "dbcs.ttf", None),
    ("PWE Link Vector", "dbcs.ttf", None),
    ("Pillow WMF Test", "raster.fon", None),
    ("Pillow WMF CP932", "link-vector.fon", None),
    ("Pillow WMF Encoding", "symbols.ttf", None),
)
# The language pack takes ``LINK_TEXT``, and its own fallback comes before any
# link. It leaves these runs, with a character only the link has, to GDI.
PLAIN_LINK_TEXT = {"PWE Link Raster": "A\u0393B", "PWE Link Vector": "A\u0393B", "Pillow WMF CP932": "ACB"}
LINK_TEXT = "A|\u3042\uf041\uf0e9B"


def link_modules():
    """The font modules of ``LINKS`` that ``test/fonts`` does not hold."""
    vector = LOADABLE
    return {
        "link-raster.fon": fon_bytes([code_font("PWE Link Raster", first=0x20, last=0x7B)], module="PWE Link Raster"),
        "link-base.fon": fon_bytes(
            [vector_fnt_bytes(face="PWE Link Vector", **vector)],
            module="PWE Link Vector",
            description=DESCRIPTION % b"PWE Link Vector",
        ),
        "link-vector.fon": fon_bytes(
            [vector_fnt_bytes(face="PWE Linked", **vector)],
            module="PWE Linked",
            description=DESCRIPTION % b"PWE Linked",
        ),
    }


def link_cases():
    """Runs in each base face of ``LINKS``, whose missing characters the links may draw, and in
    ``AVERAGELESS_FACES``."""
    result = averageless_face_cases()
    for base, linked, _ in LINKS:
        key = f"link-{base[4 if base.startswith('PWE') else 11 :].lower().replace(' ', '-')}-{linked.split('.')[0]}"
        for name, font in {
            "cell": {"height": 24},
            "character": {"height": -24},
            "width": {"height": 24, "width": 14},
            "styled": {"height": 24, "weight": 700, "italic": 1, "underline": 1},
        }.items():
            result[f"{key}-{name}"] = {"font": {"face": base, **font}, "lines": [LINK_TEXT], "step": 60}
            if base in PLAIN_LINK_TEXT:
                result[f"{key}-plain-{name}"] = {
                    "font": {"face": base, **font},
                    "lines": [PLAIN_LINK_TEXT[base]],
                    "step": 60,
                }
        result[f"{key}-zoom"] = {"font": {"face": base, "height": 24}, "lines": [LINK_TEXT], "zoom": [3, 2]}
        if base in PLAIN_LINK_TEXT:
            result[f"{key}-plain-zoom"] = {**result[f"{key}-zoom"], "lines": [PLAIN_LINK_TEXT[base]]}
    return result


def averageless_face_cases():
    """Whole-pixel runs of AB in each of ``AVERAGELESS_FACES``, at their natural advances: at an em, in a cell
    and at a width, and in GM_ADVANCED at a width; then A at an em of 1000 pixels, whose metrics give the
    average width GDI takes in design units."""
    em, wide = {"height": -24}, {"height": -24, "width": 20}
    cases = {"character": (em, {}, "AB"), "cell": ({"height": 24}, {}, "AB"), "width": (wide, {}, "AB")}
    cases["advanced-width"] = (wide, {"world": [1, 0, 0, 1]}, "AB")
    cases["units"] = ({"height": -1000}, {}, "A")
    return {
        f"face-{file.removesuffix('.ttf')}-{name}": {
            "font": {"face": family, "quality": 3, **font},
            "lines": [text],
            **state,
        }
        for family, file in AVERAGELESS_FACES
        for name, (font, state, text) in cases.items()
    }


def metafiles():
    """EMF name -> bytes: raster text records whose font is turned, which playback's font transform may honour."""
    result = {}
    for escapement, orientation in ((0, 0), (900, 900), (450, 450), (450, 0), (0, 450), (1800, 1800)):
        font = {"height": 14, "escapement": escapement, "orientation": orientation}
        result[f"turned-{escapement}-{orientation}"] = emf_text_bytes(font)
        result[f"turned-{escapement}-{orientation}-zoom"] = emf_text_bytes(font, zoom=2)
    result["wide-tall"] = emf_text_bytes({"height": 114, "width": 12})
    return result
