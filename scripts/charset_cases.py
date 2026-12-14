"""Charsets a face lacks, codes without a glyph and bytes without a character.

``charsets.ttf`` covers Greek and Cyrillic only, in the order its code page
bits do not follow; ``legacy.ttf`` has a version 0 OS/2 table, whose charsets
the mapped letters imply. Both reuse the layout font's CC0 geometry.
"""

from io import BytesIO
from pathlib import Path

from fontTools.ttLib import TTFont

from pillow_wmf import Font, Recorder

FONT_ROOT = Path(__file__).resolve().parents[1] / "test/fonts"
CHARSETS_FAMILY = "Pillow WMF Charsets"
LEGACY_FAMILY = "Pillow WMF Legacy"
SYMBOL_FAMILY = "Pillow WMF Symbols"
DBCS_FAMILY = "Pillow WMF DBCS"


def font_bytes(*, legacy=False):
    family = LEGACY_FAMILY if legacy else CHARSETS_FAMILY
    with TTFont(FONT_ROOT / "layout.ttf", recalcTimestamp=False) as font:
        for record in font["name"].names:
            if record.nameID in (1, 3, 4, 6):
                name = family.replace(" ", "") if record.nameID == 6 else family
                record.string = name.encode(record.getEncoding())
        # Byte 0xDF is a different glyph, or none, in each code page.
        letters = {0xDF: "B", 0x42F: "A"} if legacy else {0x3AF: "A", 0x42F: "B"}
        for table in font["cmap"].tables:
            table.cmap.update(letters)
        os2 = font["OS/2"]
        os2.usLastCharIndex = 0x42F
        if legacy:
            os2.version = 0
        else:
            os2.ulCodePageRange1 = 1 << 2 | 1 << 3
        output = BytesIO()
        font.save(output)
        return output.getvalue()


def _recorder(family, charset, recorder=None):
    if recorder is None:
        recorder = Recorder()
        recorder.set_background_mode(1)
        recorder.set_text_alignment(24)
    recorder.select_object(
        recorder.create_font(
            Font(height=-14, weight=400, quality=3, charset=charset, face_name=family.encode().ljust(32, b"\0"))
        )
    )
    return recorder


def cases():
    recorder = None
    requests = ((CHARSETS_FAMILY, 1), (CHARSETS_FAMILY, 161), (CHARSETS_FAMILY, 204))
    requests += ((LEGACY_FAMILY, 0), (LEGACY_FAMILY, 1), (LEGACY_FAMILY, 204))
    for row, (family, charset) in enumerate(requests):
        recorder = _recorder(family, charset, recorder)
        recorder.text_out(5, 16 + row * 20, b"\xdfAB \xdf")
    yield "text-face-charsets", recorder

    # Wingdings and other symbol faces place control bytes and gaps alike.
    recorder = _recorder(SYMBOL_FAMILY, 2)
    samples = (b"A\x01B", b"A\tB", b"A\x01\tB", b"A\x7f\xa4B", b"A\n\x1c\rB", b"\x80\x81\x9f\xff")
    for row, sample in enumerate(samples):
        recorder.text_out(5, 16 + row * 20, sample)
        recorder.ext_text_out(65, 16 + row * 20, sample, advances=(13, 11, 15, 12, 14)[: len(sample)])
    yield "text-symbol-gaps", recorder

    # An unmapped pair, a lead byte before a space and one ending the run.
    recorder = None
    for row, (charset, pair) in enumerate(
        ((128, b"\x81\xad"), (129, b"\xc9\x41"), (130, b"\x84\x7f"), (134, b"\x81\x7f"), (136, b"\xa4\x20"))
    ):
        recorder = _recorder(DBCS_FAMILY, charset, recorder)
        recorder.text_out(5, 18 + row * 24, b"A" + pair + b"B" + pair[:1] + b" A" + pair[:1])
    yield "text-dbcs-gaps", recorder


if __name__ == "__main__":
    for legacy, filename in ((False, "charsets.ttf"), (True, "legacy.ttf")):
        path = FONT_ROOT / filename
        path.write_bytes(font_bytes(legacy=legacy))
        print(path)
