"""Font requests for variable fonts, with and without the axis values of an EMF font record.

``requests`` name a LOGFONT and the bytes after it in EMR_EXTCREATEFONTINDIRECTW (MS-EMF 2.2.3 and 2.2.15): the font's
full name, style and script, then a signature, a count and that many values. ``probe-windows-font-axes.py`` asks GDI
for each, and ``metafile`` draws one, or several in one picture.

``cases`` are sheets: one of these, where GDI draws every cell as if the record had no values, one of the named
styles that it chooses for a family and a weight, one of them in italic, and one of what it thickens in fonts without
axes.
"""

import struct

from cff_font import FAMILY as PLAIN
from emf_feature_fixtures import ext_text_w
from letters_font import FAMILY as LETTERS
from letters_font import LETTERS as ALL
from style_font import CURVED, DRAWN, DRAWN_BENT, SEPARATE, WEIGHTS

from pillow_wmf.emf import Metafile, fixed, variable
from pillow_wmf.emf.objects import LogFont
from pillow_wmf.mapping import REFERENCE_DEVICE

NAMED, BARE, POSTSCRIPT = "Pillow WMF Axes", "Pillow WMF Bare Axes", "Pillow WMF PostScript Axes"
SIGNATURE = 0x08007664
VARIABLE_SIGNATURE = 0x08007674  # GDI's own for a TrueType font with named instances; its values are 16.16.
NONANTIALIASED = 3


def extension(*values, signature=SIGNATURE, count=None, full="", style=""):
    """What follows the LOGFONT: its names, and axis values with the count they give unless told another."""
    names = b"".join(name.encode("utf-16-le").ljust(size, b"\0") for name, size in ((full, 128), (style, 64), ("", 64)))
    count = len(values) if count is None else count
    return names + struct.pack(f"<II{len(values)}i", signature, count, *values)


def requests():
    """Name -> (LOGFONT fields, the bytes after them)."""
    none = extension()
    result = {}

    def add(name, face, data=none, **fields):
        result[name] = ({"face": face, "weight": 400} | fields, data)

    for key, face in ("named", NAMED), ("bare", BARE), ("postscript", POSTSCRIPT):
        # The bare font has its axes the other way round.
        order = (lambda weight, width: (width, weight)) if face == BARE else (lambda weight, width: (weight, width))
        add(f"{key}-plain", face)
        for weight in (0, 100, 200, 300, 500, 550, 551, 600, 700, 800, 900, 1000):
            add(f"{key}-weight-{weight}", face, weight=weight)
        add(f"{key}-italic", face, italic=1)
        # Requests for another width: the average width is 500 of the 1000 units of the em.
        for width in (100, 250, 300, 400, 500, 600, 1000):
            add(f"{key}-width-{width}", face, width=width)
        for weight, width in ((400, 100), (700, 100), (400, 150), (900, 200), (250, 75), (100, 50)):
            add(f"{key}-values-{weight}-{width}", face, extension(*order(weight, width)))
        add(f"{key}-values-fixed", face, extension(*(value << 16 for value in order(700, 150))))
        add(f"{key}-values-above", face, extension(*order(1000, 300)))
        add(f"{key}-values-below", face, extension(*order(-5, 0)))
        add(f"{key}-values-bold", face, extension(*order(400, 150)), weight=700)
        add(f"{key}-values-bold-both", face, extension(*order(700, 150)), weight=700)
        add(f"{key}-values-light", face, extension(*order(700, 150)), weight=200)
        add(f"{key}-values-width", face, extension(*order(700, 150)), width=250)
        add(f"{key}-values-italic", face, extension(*order(700, 150)), italic=1)

    add("named-no-extension", NAMED, b"")
    add("named-no-vector", NAMED, bytes(256))
    add("named-one-value", NAMED, extension(700))
    add("named-one-of-two", NAMED, extension(700, 150, count=1))
    add("named-two-of-one", NAMED, extension(700, count=2))
    add("named-three-values", NAMED, extension(700, 150, 5))
    add("named-sixteen-values", NAMED, extension(700, 150, *(5,) * 14))
    add("named-seventeen-values", NAMED, extension(700, 150, *(5,) * 15))
    add("named-padded", NAMED, extension(700, 150, *(0,) * 14, count=2))
    add("named-signature", NAMED, extension(700, 150, signature=0x08007665))
    add("named-no-signature", NAMED, extension(700, 150, signature=0))
    add("named-names", NAMED, extension(full=f"{NAMED} Bold", style="Bold"))
    for style in ("Bold", "Light", "Condensed", "Black Wide"):
        add(f"instance-{style}", f"{NAMED} {style}")
        add(f"instance-{style}-bold", f"{NAMED} {style}", weight=700)
        add(f"instance-{style}-heavy", f"{NAMED} {style}", weight=900)
        add(f"instance-{style}-values", f"{NAMED} {style}", extension(700, 150))
    return result


def logfont(fields, height):
    fields = {"height": -height, "quality": NONANTIALIASED} | fields
    face = fields.pop("face").encode("utf-16-le").ljust(64, b"\0")
    return LogFont(**fields, face_name=face)


def picture(records, size):
    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    frame = 0, 0, round(size[0] * mm_x * 100 / pixels_x), round(size[1] * mm_y * 100 / pixels_y)
    return Metafile.build(records, frame=frame)


def metafile(texts, height, size, string="AB"):
    """An EMF with ``string`` in each request (fields, extension) of ``texts``, one below the other."""
    records = [fixed.SetBkMode(1)]
    for row, (fields, data) in enumerate(texts):
        records += variable.ExtCreateFontIndirectW(row + 1, logfont(fields, height), data), fixed.SelectObject(row + 1)
        records.append(ext_text_w(None, 0, row * height * 6 // 5, string))
    return picture(records, size).to_bytes()


def cases():
    whole, small = (700, 150), 40
    cells = (
        (NAMED, {}, extension()),
        (NAMED, {}, extension(*whole)),
        (NAMED, {}, extension(*(value << 16 for value in whole))),
        (NAMED, {}, extension(1000, 300)),
        (NAMED, {}, extension(700)),
        (NAMED, {}, extension(*whole, *(5,) * 14)),
        (NAMED, {}, extension(*whole, signature=0)),
        # What GDI enumerates for the bold instance, but in a request for a regular weight.
        (
            NAMED,
            {},
            extension(700 << 16, 100 << 16, signature=VARIABLE_SIGNATURE, full=f"{NAMED} Bold", style="Bold"),
        ),
        (BARE, {}, extension(150, 700)),
        (BARE, {"weight": 700}, extension(50, 100)),
        (BARE, {"width": small // 4}, extension(200, 900)),
        (BARE, {"italic": 1}, extension(200, 900)),
    )
    records = [fixed.SetBkMode(1)]
    for index, (face, fields, data) in enumerate(cells):
        font = logfont({"face": face, "weight": 400} | fields, small)
        records += variable.ExtCreateFontIndirectW(index + 1, font, data), fixed.SelectObject(index + 1)
        records.append(ext_text_w(None, 1 + 42 * (index % 3), 32 * (index // 3) - 2, "AB"))
    yield "emf-text-axis-values", picture(records, (128, 128))
    yield "emf-text-named-styles", named_styles()
    yield "emf-text-style-cells", style_cells()
    yield "emf-text-style-kerning", style_kerning()
    yield "emf-text-slanted-styles", slanted_styles()
    yield "emf-text-bent-axes", bent_axes()
    yield "emf-text-static-weights", static_weights()
    yield "emf-text-separate-files", separate_files()
    yield "emf-text-gray-styles", gray_styles()
    yield "emf-text-broken-ems", broken_ems()
    yield "emf-text-letters", small_letters()
    yield "emf-text-letters-turned", turned_letters()


def named_styles():
    """Styles by weight, slant and family, with lines where MVAR would move them, and letters nearer by GPOS."""
    lines, letters = {"underline": 1, "strikeout": 1}, "\u0627\u062f\u0627"
    cells = (
        *((DRAWN, {"weight": weight}, "AB") for weight in (400, 600, 625, 700, 900)),
        (DRAWN, {"weight": 700, "italic": 1}, "AB"),
        *((DRAWN, {"weight": weight} | lines, "BA") for weight in (400, 700)),
        (f"{DRAWN} Light", {}, "AB"),
        (f"{DRAWN} Light", {"weight": 700}, "AB"),
        (f"{DRAWN} Medium", {"weight": 900}, "AB"),
        (f"{DRAWN} SemiBold", {"weight": 900}, "AB"),
        *((f"{DRAWN} Condensed", {"weight": weight}, "AB") for weight in (400, 700)),
        *((DRAWN, {"weight": weight, "charset": 178}, letters) for weight in (400, 700)),
        *((CURVED, {"weight": weight}, "AB") for weight in (400, 700, 900)),
        (CURVED, {"weight": 700, "italic": 1}, "AB"),
        *((CURVED, {"weight": weight} | lines, "BA") for weight in (400, 700)),
        *((CURVED, {"weight": weight, "charset": 178}, letters) for weight in (400, 700)),
    )
    return sheet(cells, 40, (56, 42), (224, 256))


def style_cells():
    """Styles in cells of a height, which are not as high as those of the default design, and lines between pixels."""
    lines, bold = {"underline": 1, "strikeout": 1}, {"weight": 700}
    cells = (
        *((face, {"height": height} | bold | lines, "A") for face in (DRAWN, CURVED) for height in (13, 20, 23, 26)),
        *((face, {"height": height, "width": 11} | bold, "A") for face in (DRAWN, CURVED) for height in (19, 25)),
        *((DRAWN, {"height": 24, "escapement": turn, "orientation": turn} | bold, "A") for turn in (150, 3300)),
        *((CURVED, {"height": 24, "escapement": turn, "orientation": turn} | bold, "A") for turn in (150, 3300)),
        # A line of one and a half pixels, and one three and a half below.
        *((face, {"height": height} | lines, "A") for face in (DRAWN, CURVED) for height in (-10, -30)),
        *((face, {"height": -25} | lines, "A") for face in (DRAWN, CURVED)),
        # A font with PostScript outlines without the measures of a line.
        *((PLAIN, {"height": height, "underline": 1}, "A") for height in (17, 25)),
    )
    return sheet(cells, 24, (32, 32), (128, 192))


def style_kerning():
    """Pairs that are nearer to each other in bold: the font's own distance and the change are rounded apart."""
    # No size is there both as a cell and as an em: Windows would take the widths of the first for the other.
    fields = {"weight": 700, "charset": 178}
    cells = [
        (face, fields | {"height": height}, "\u0627\u062f\u0627")
        for face in (DRAWN, CURVED)
        for height in (12, 14, 15, 19, 23, 26, 31, -11, -13, -17, -21, -29)
    ]
    return sheet(cells, 24, (48, 36), (192, 216))


def bent_axes():
    """Styles of fonts whose weight and width axes ``avar`` bends: not smoothed, in gray and in colour."""
    lines, letters = {"underline": 1, "strikeout": 1}, "\u0627\u062f\u0627"
    drawn, curved = (font.family for font in DRAWN_BENT.values())
    cells = (
        *(
            (family, {"weight": 700, "quality": quality}, "AB")
            for quality in (NONANTIALIASED, 4, 5)
            for family in (drawn, f"{drawn} Condensed", curved)
        ),
        *((f"{drawn} {name}", {}, "AB") for name in ("Light", "Medium", "SemiBold", "Condensed")),
        (f"{curved} SemiBold", {}, "AB"),
        (drawn, {"weight": 700, "italic": 1}, "AB"),
        (drawn, {"weight": 900}, "AB"),
        *((family, {"weight": 700, "charset": 178}, letters) for family in (drawn, curved)),
        *((family, {"weight": 700} | lines, "BA") for family in (drawn, curved)),
    )
    return sheet(cells, 24, (32, 25), (128, 128))


def slanted_styles():
    """Named styles in italic and in bold italic, of fonts without italic styles and of one that has some."""
    families = (
        *(f"{WEIGHTS[name].family}{style}" for name in ("weights.ttf", "weights.otf") for style in ("", " Light")),
        *(f"{WEIGHTS['weights.otf'].family} {style}" for style in ("Medium", "SemiBold")),
        *(f"{WEIGHTS['italics.ttf'].family}{style}" for style in ("", " Light", " Medium", " SemiBold")),
    )
    cells = ((family, {"weight": weight, "italic": 1}, "AB") for family in families for weight in (400, 700))
    return sheet(cells, 24, (32, 25), (128, 128))


def separate_files():
    """Families of one file for each weight, by the names GDI has for them, in three weights and in bold italic."""
    families = dict.fromkeys(font.family for font in SEPARATE.values())
    asked = {"weight": 300}, {"weight": 600}, {"weight": 700}, {"weight": 700, "italic": 1}
    return sheet(((family, fields, "AB") for family in families for fields in asked), 24, (32, 25), (128, 128))


def static_weights():
    """Fonts of one weight, of 500, 600 and 700 and with either flag for bold, on both sides of where GDI thickens."""
    asked = {500: (500, 650, 651, 900), 600: (750, 751, 900), 700: (700, 850, 851), 400: (400, 551, 700)}
    cells = (
        (font.family, {"weight": weight}, "AB")
        for font in WEIGHTS.values()
        if not font.axes
        for weight in asked[font.weight]
    )
    return sheet(cells, 24, (32, 31), (128, 128))


def gray_styles():
    """Gray text at sizes where Windows smooths only the bold ones of fonts that don't say, by weight and by flag."""
    fonts = [(font.family, {"weight": font.weight}) for font in WEIGHTS.values() if not font.axes]
    fonts += [(font.family, {"weight": font.weight}) for font in SEPARATE.values()]
    fonts += [(DRAWN, {"weight": weight}) for weight in (400, 500, 600, 700)]
    fonts += [(DRAWN, {"weight": 700, "italic": 1}), (fonts[0][0], {"weight": 700})]
    fonts += [(DRAWN, {"weight": 700, "height": height}) for height in (-9, -17)]
    return sheet(((family, {"quality": 4} | fields, "AB") for family, fields in fonts), 12, (32, 21), (128, 128))


def small_letters():
    """Letters without hints at sizes where Windows opens their gaps: 6.5 to 17.5 pixels an em, and just beyond."""
    lines = [(em, 3, ALL) for em in (7, 8, 9, 10, 11)]
    lines += (13, 3, ALL[:11]), (13, 3, ALL[11:]), (17, 3, ALL[4:14]), (9, 4, ALL), (18, 3, "K<neb2o5R%")
    return texts((2, sum(em * 21 // 20 + 1 for em, *_ in lines[:i]), *line, 0) for i, line in enumerate(lines))


def turned_letters():
    """The same turned by quarters and by less, where gaps stay closed, and smoothed ones, whose curves are cut as if
    they stood upright."""
    cells = (
        *((2, 126, 10, 3, ALL, 900), (15, 126, 12, 3, ALL[8:], 900), (30, 126, 19, 4, "AK<neb2o5R", 900)),
        *((126, 13, 12, 3, ALL[:14], 1800), (126, 33, 18, 4, "neb2o5R%", 1800)),
        *((68, 40, 11, 3, ALL[9:], 2700), (92, 40, 19, 4, "eb2o5R@", 2700)),
        *((94, 98, 12, 3, "e2R%", 3150), (96, 126, 14, 3, "A5@", 450)),
    )
    return texts(cells)


def texts(cells):
    """An EMF of texts of letters: (x, y, em, quality, text, tenths of a degree)."""
    records = [fixed.SetBkMode(1)]
    for index, (x, y, em, quality, string, angle) in enumerate(cells, 1):
        fields = {"face": LETTERS, "weight": 400, "quality": quality, "escapement": angle, "orientation": angle}
        records += variable.ExtCreateFontIndirectW(index, logfont(fields, em), extension()), fixed.SelectObject(index)
        records.append(ext_text_w(None, x, y, string))
    return picture(records, (128, 128))


def broken_ems():
    """Fonts with PostScript outlines whose ems are between whole pixels, or that are stretched."""
    cells = (
        (face, {"height": height, "width": width, "quality": quality}, "AB")
        for quality in (NONANTIALIASED, 4)
        for face in ("Pillow WMF CFF", "Pillow WMF Curved")
        for height, width in ((17, 0), (22, 0), (25, 0), (29, 0), (-19, 13), (-21, 7), (23, 8), (27, 17))
    )
    return sheet(cells, 24, (48, 32), (192, 256))


def sheet(cells, height, step, size):
    """An EMF with a text in each request, four in a row."""
    records = [fixed.SetBkMode(1)]
    for index, (face, fields, string) in enumerate(cells):
        font = logfont({"face": face, "weight": 400} | fields, height)
        records += variable.ExtCreateFontIndirectW(index + 1, font, extension()), fixed.SelectObject(index + 1)
        records.append(ext_text_w(None, 2 + step[0] * (index % 4), step[1] * (index // 4), string))
    return picture(records, size)
