"""Requests in families that are missing, at each weight and slant, for probe-windows-missing-styles.py.

``requests`` are GDI fonts in missing families, some named like a bold face,
and one family that is installed with a style word added to its name. The
probe reports the face and style each realizes, and which explicit request
in the realized family draws the same pixels.

``metafiles`` draw one request as an EMF that GDI and GDI+ play, and
``emfplus`` EMF+ strings in a missing family and in the generic one.
``face_bytes`` builds faces of boxes for tests, under the names of the faces
Windows realized.

``mapper_grid`` and ``weight_sweep`` ask only which face and strike the
mapper realizes for a missing family, over heights, weights, hints,
precisions and qualities, and draw nothing.
"""

from io import BytesIO

ABSENT = "Pillow WMF Absent"
# A family named like a bold face, as in a real file.
BOLD_NAMED = "BlackBerryLove Bold"
INSTALLED = "Pillow WMF Test"  # layout.ttf, which the probe installs
NAMES = (ABSENT, f"{ABSENT} Bold", BOLD_NAMED, f"{INSTALLED} Bold")
HINTS = (0x00, 0x01, 0x02, 0x12, 0x22, 0x31, 0x32, 0x42, 0x52)
TEXT = "UE Hamburg"
OUT_TT_PRECIS, ANTIALIASED = 4, 4


def request(face, weight, italic=0, *, hint=0x22, charset=0):
    """LOGFONT fields."""
    return {
        "height": -32,
        "weight": weight,
        "italic": italic,
        "charset": charset,
        "out_precision": OUT_TT_PRECIS,
        "quality": ANTIALIASED,
        "pitch_and_family": hint,
        "face": face,
    }


def requests():
    """Name -> LOGFONT fields of each request in a family that is missing."""
    result = {}
    for face in NAMES:
        weights = (0, 400, 550, 551, 600, 700, 900) if face == ABSENT else (400, 700)
        for weight in weights:
            for italic in (0, 1):
                for hint in HINTS:
                    for charset in (0, 1):
                        name = f"{face}|{weight}|{italic}|{hint:#04x}|{charset}"
                        result[name] = request(face, weight, italic, hint=hint, charset=charset)
    return result


# The mapper's choice for a missing family at every height, weight, slant,
# hint, precision and quality: the raster faces it weighs against the
# default TrueType face have strikes of a few heights only.
MAPPER_HEIGHTS = (0, *range(1, 81), *range(-1, -81, -1), 100, -100)
MAPPER_WEIGHTS = (0, 100, 300, 400, 500, 550, 600, 700, 900)
MAPPER_HINTS = (0x00, 0x01, 0x02, 0x10, 0x12, 0x22, 0x30, 0x31, 0x32, 0x42, 0x52)
# OUT_DEFAULT, TT, RASTER, TT_ONLY and OUTLINE; DEFAULT, DRAFT, PROOF,
# ANTIALIASED and CLEARTYPE quality; the other precisions and qualities each
# with ANTIALIASED or OUT_TT_PRECIS.
PRECISIONS, QUALITIES = (0, 4, 6, 7, 8), (0, 1, 2, 4, 5)
MAPPER_SETTINGS = (
    *((precision, quality, 0) for precision in PRECISIONS for quality in QUALITIES),
    *((precision, 4, 0) for precision in (1, 2, 3, 5, 9, 10)),
    *((4, quality, 0) for quality in (3, 6)),
    (0, 3, 0),
    (0, 0, 1),
    (4, 4, 1),
)
# Every weight, at heights about the raster strikes'.
SWEEP_WEIGHTS = tuple(range(1001))
SWEEP_HEIGHTS = (-32, -33, -31, 37, 38, 36, 13, 14, 12, -11, -13, -16, 16, 8, 10, 15)
SWEEP_HINTS = (0x00, 0x12, 0x22, 0x31)
SWEEP_SETTINGS = ((4, 4, 0), (0, 0, 0))


def mapper_request(height, weight, italic, hint, precision, quality, charset):
    """LOGFONT fields of a request in the missing family."""
    return {
        "height": height,
        "weight": weight,
        "italic": italic,
        "charset": charset,
        "out_precision": precision,
        "quality": quality,
        "pitch_and_family": hint,
        "face": ABSENT,
    }


def mapper_grid():
    """Key -> (the heights' requests): "precision|quality|charset|hint|italic|weight"."""
    for precision, quality, charset in MAPPER_SETTINGS:
        for hint in MAPPER_HINTS:
            for italic in (0, 1):
                for weight in MAPPER_WEIGHTS:
                    key = f"{precision}|{quality}|{charset}|{hint:#04x}|{italic}|{weight}"
                    settings = italic, hint, precision, quality, charset
                    yield key, [mapper_request(height, weight, *settings) for height in MAPPER_HEIGHTS]


def weight_sweep():
    """Key -> (the weights' requests): "precision|quality|charset|hint|italic|height"."""
    for precision, quality, charset in SWEEP_SETTINGS:
        for hint in SWEEP_HINTS:
            for italic in (0, 1):
                for height in SWEEP_HEIGHTS:
                    key = f"{precision}|{quality}|{charset}|{hint:#04x}|{italic}|{height}"
                    settings = italic, hint, precision, quality, charset
                    yield key, [mapper_request(height, weight, *settings) for weight in SWEEP_WEIGHTS]


# Glyph name -> code, advance and box, in a 1000-unit em.
GLYPHS = {
    ".notdef": (None, 500, (50, 0, 450, 700)),
    "space": (0x20, 300, None),
    "A": (0x41, 600, (100, 0, 300, 700)),
}


def face_bytes(family, weight=400, italic=False):
    """A face of boxes in ``family``, of the weight and slant asked: a stand-in for a system face in a test."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    bold = weight >= 700
    style = " ".join(word for word, used in (("Bold", bold), ("Italic", italic)) if used) or "Regular"
    builder = FontBuilder(1000, isTTF=True)
    builder.setupGlyphOrder(list(GLYPHS))
    builder.setupCharacterMap({code: name for name, (code, _, _) in GLYPHS.items() if code is not None})
    glyphs, metrics = {}, {}
    for name, (_, advance, box) in GLYPHS.items():
        pen = TTGlyphPen(None)
        if box is not None:
            left, bottom, right, top = box
            pen.moveTo((left, bottom))
            for point in ((left, top), (right, top), (right, bottom)):
                pen.lineTo(point)
            pen.closePath()
        glyphs[name], metrics[name] = pen.glyph(), (advance, box[0] if box else 0)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics(metrics)
    builder.setupHorizontalHeader(ascent=800, descent=-200, lineGap=0)
    postscript = family.replace(" ", "") + "-" + style.replace(" ", "")
    builder.setupNameTable(
        {
            "familyName": family,
            "styleName": style,
            "uniqueFontIdentifier": f"{postscript}-1",
            "fullName": f"{family} {style}",
            "psName": postscript,
            "version": "Version 1.000",
            "licenseDescription": "Original test geometry dedicated to the public domain under CC0 1.0.",
            "licenseInfoURL": "https://creativecommons.org/publicdomain/zero/1.0/",
        }
    )
    builder.setupOS2(
        sTypoAscender=800,
        sTypoDescender=-200,
        sTypoLineGap=0,
        usWinAscent=800,
        usWinDescent=200,
        xAvgCharWidth=500,
        usWeightClass=weight,
        fsType=0,
        fsSelection=(0x20 if bold else 0) | (1 if italic else 0) or 0x40,
        ulUnicodeRange1=1,
        ulCodePageRange1=1,
    )
    builder.setupPost(italicAngle=-12 if italic else 0)
    builder.font["head"].macStyle = bold | italic << 1
    stream = BytesIO()
    builder.font.save(stream)
    return stream.getvalue()


# The request of the real file, and the same in the face Windows substitutes.
METAFILE_FONT = request(BOLD_NAMED, 700, hint=0x22)
METAFILE_SIZE = 640, 240
# The real file's picture was enlarged across less than down.
METAFILE_TARGETS = ((640, 240), (209, 130))


def metafile(font):
    """An EMF of TEXT in ``font`` on a white 640x240 frame, from the top left at (16, 24), as GDI draws it."""
    from pillow_wmf.emf import Metafile, fixed, text, variable
    from pillow_wmf.emf.objects import LogFont
    from pillow_wmf.emf.recorder import FONT_EXTENSION
    from pillow_wmf.mapping import REFERENCE_DEVICE

    (pixels_x, pixels_y), (mm_x, mm_y) = REFERENCE_DEVICE.pixels, REFERENCE_DEVICE.millimetres
    width, height = METAFILE_SIZE
    frame = (0, 0, round(width * mm_x * 100 / pixels_x), round(height * mm_y * 100 / pixels_y))
    fields = dict(font)
    face = fields.pop("face").encode("utf-16-le").ljust(64, b"\0")
    data = TEXT.encode("utf-16-le")
    records = [
        fixed.SetBkMode(1),
        variable.ExtCreateFontIndirectW(1, LogFont(**fields, face_name=face), FONT_EXTENSION),
        fixed.SelectObject(1),
        text.ExtTextOutW((0, 0, -1, -1), 1, 1.0, 1.0, 16, 24, len(data) // 2, 76, 0, (0, 0, -1, -1), 0, data),
    ]
    return Metafile.build(records, frame=frame, bounds=(0, 0, width - 1, height - 1)).to_bytes()


EMFPLUS_STYLES = {"regular": 0, "bold": 1, "italic": 2, "bold-italic": 3}


def emfplus(family, style):
    """An EMF+ picture of TEXT in ``family`` and an EMF+ font style, laid out and at given places."""
    from emfplus_fixtures import picture
    from emfplus_string_fixtures import StringSheet
    from emfplus_text_fixtures import FITTED

    sheet = StringSheet(hint=FITTED)
    sheet.string(TEXT, (4, 4, 0, 0), 20.0, family=family, style=style, corners=False)
    sheet.text(TEXT, (4, 80), 20.0, family=family, style=style, step=(12, 0))
    return picture(sheet).to_bytes()
