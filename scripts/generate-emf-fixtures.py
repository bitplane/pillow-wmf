"""Generate the EMF compatibility fixtures.

Each drawing is laid out on a 128-unit design grid and scaled to a logical
picture of ``extent`` reference-device pixels. The header frame covers that
picture, so native playback onto the 128-pixel canvas scales it by
128 / ``extent``: 1:1 (where the frame fit snaps to an exact unit scale),
up, down, and up by a non-integer factor. The ``emfplus-`` fixtures, which
GDI+ draws, come from the emfplus_*_fixtures.py scripts.
"""

import argparse
import struct
from pathlib import Path

import accent_fixtures
import aligned_extent_fixtures
import alpha_bitfields_cases
import alpha_flag_cases
import axis_cases
import broken_fonts
import centred_text_cases
import cleartype_reach_fixtures
import colour_space_fixtures
import composite_fixtures
import core_dib_pattern_cases
import dib_malformed_cases
import direction_fixtures
import emf_feature_fixtures
import emfplus_antialias_fixtures
import emfplus_bmp_png_edge_fixtures
import emfplus_broken_font_fixtures
import emfplus_brush_fixtures
import emfplus_cap_fixtures
import emfplus_clipping_fixtures
import emfplus_compositing_fixtures
import emfplus_coordinate_fixtures
import emfplus_damaged_image_fixtures
import emfplus_decoder_edge_fixtures
import emfplus_degenerate_fixtures
import emfplus_edge_fixtures
import emfplus_effect_fixtures
import emfplus_fixtures
import emfplus_gdi_fixtures
import emfplus_get_dc_corpus_fixtures
import emfplus_image_fixtures
import emfplus_image_header_fixtures
import emfplus_image_rule_fixtures
import emfplus_jpeg_kind_fixtures
import emfplus_jpeg_sampling_fixtures
import emfplus_old_jpeg_fixtures
import emfplus_other_format_fixtures
import emfplus_rare_form_fixtures
import emfplus_record_fixtures
import emfplus_refused_bmp_fixtures
import emfplus_refused_icon_fixtures
import emfplus_refused_image_fixtures
import emfplus_refused_jpeg_fixtures
import emfplus_refused_tiff_fixtures
import emfplus_shape_fixtures
import emfplus_string_fixtures
import emfplus_text_fixtures
import emfplus_tiff_layout_fixtures
import emfplus_tiff_tag_fixtures
import emfplus_turned_fixtures
import emfplus_version2_fixtures
import escapement_fixtures
import extreme_emf_cases
import font_edge_fixtures
import frame_micrometre_fixtures
import half_pixel_fixtures
import malformed_emf_cases
import pal_indices_pattern_cases
import rare_form_fixtures
import samples_fixtures
import saved_image_fixtures
import scaled_em_fixtures
import stock_font_cases
import stroke_tip_fixtures
import text_path_fixtures
import text_spacing_cases
import text_width_fixtures
import transfer_edge_fixtures
import turned_cell_cases
import turned_transfer_fixtures
import upright_cell_fixtures
import usage_feature_fixtures
import vertical_face_cases
import vertical_text_cases
from emfplus_fixtures import with_windows

from pillow_wmf.bitmap import RGBBitmap, encode_dib24
from pillow_wmf.emf import Metafile, bitmaps, fixed, variable
from pillow_wmf.mapping import REFERENCE_DEVICE

FIXTURES = Path(__file__).resolve().parents[1] / "test" / "compatibility" / "emf"
EXTENTS = {"unit": 128, "up": 96, "down": 171, "up-2-5": 51}

PS_SOLID, PS_DASH, PS_DOT, PS_NULL = 0, 1, 2, 5
BS_SOLID, BS_HATCHED = 0, 2
HS_DIAGCROSS = 5
R2_XORPEN = 7
SRCCOPY, PATCOPY, DSTINVERT = 0x00CC0020, 0x00F00021, 0x00550009
SRCINVERT, SRCAND, SRCPAINT, NOTSRCCOPY, MERGECOPY, SRCERASE = (
    0x00660046,
    0x008800C6,
    0x00EE0086,
    0x00330008,
    0x00C000CA,
    0x00440328,
)
COLORONCOLOR, HALFTONE = 3, 4
RGN_COPY = 5


def frame(extent, device=REFERENCE_DEVICE):
    """A frame covering ``extent`` pixels of ``device`` on both axes."""
    (pixels_x, pixels_y), (mm_x, mm_y) = device.pixels, device.millimetres
    return 0, 0, round(extent * mm_x * 100 / pixels_x), round(extent * mm_y * 100 / pixels_y)


class Drawing:
    """Records with explicit object slots, scaled from the 128-unit design grid."""

    def __init__(self, extent):
        self.extent = extent
        self.records = []
        self.slot = 0
        # The header's reference device; drawings may choose a denser one.
        self.device = REFERENCE_DEVICE

    def u(self, value):
        return round(value * self.extent / 128)

    def rect(self, left, top, right, bottom):
        return self.u(left), self.u(top), self.u(right), self.u(bottom)

    def add(self, *records):
        self.records.extend(records)

    def select(self, creation):
        self.slot += 1
        self.add(creation(self.slot), fixed.SelectObject(self.slot))
        return self.slot

    def pen(self, style, width, color):
        return self.select(lambda slot: fixed.CreatePen(slot, style, width, 0, color))

    def brush(self, style, color, hatch=0):
        return self.select(lambda slot: fixed.CreateBrushIndirect(slot, style, color, hatch))

    def metafile(self):
        return Metafile.build(self.records, frame=frame(self.extent, self.device), device=self.device)


def shapes(d):
    d.add(fixed.Rectangle(*d.rect(8, 8, 40, 30)))
    d.add(fixed.Ellipse(*d.rect(48, 8, 80, 30)))
    d.add(fixed.RoundRect(*d.rect(88, 8, 120, 30), d.u(10), d.u(8)))
    d.pen(PS_SOLID, d.u(3), 0x0000FF)
    d.brush(BS_SOLID, 0xFF0000)
    d.add(fixed.Rectangle(*d.rect(8, 40, 40, 62)))
    d.add(fixed.Ellipse(*d.rect(48, 40, 80, 62)))
    d.pen(PS_NULL, 0, 0)
    d.brush(BS_SOLID, 0x00A000)
    d.add(fixed.Rectangle(*d.rect(88, 40, 120, 62)))
    d.pen(PS_SOLID, 0, 0x000000)
    d.brush(BS_HATCHED, 0x800080, HS_DIAGCROSS)
    d.add(fixed.Rectangle(*d.rect(8, 72, 40, 94)))
    d.add(fixed.Pie(*d.rect(48, 72, 80, 94), *d.rect(80, 72, 48, 94)))
    d.add(fixed.Chord(*d.rect(88, 72, 120, 94), *d.rect(88, 72, 120, 94)))
    d.add(fixed.Arc(*d.rect(8, 104, 40, 126), *d.rect(40, 115, 8, 104)))
    star = ((64, 104), (70, 126), (50, 112), (78, 112), (58, 126))
    d.add(variable.Polygon((0, 0, 0, 0), tuple((d.u(x), d.u(y)) for x, y in star)))
    zigzag = ((88, 126), (96, 104), (104, 126), (112, 104), (120, 126))
    d.add(variable.Polyline16((0, 0, 0, 0), tuple((d.u(x), d.u(y)) for x, y in zigzag)))


def lines(d):
    row = 6
    for style, width, color in (
        (PS_SOLID, 0, 0x000000),
        (PS_SOLID, 1, 0x0000FF),
        (PS_DASH, 1, 0x00A000),
        (PS_DOT, 0, 0xFF0000),
        (PS_SOLID, 2, 0x000080),
        (PS_SOLID, 4, 0x008080),
        (PS_SOLID, 7, 0x800000),
    ):
        d.pen(style, d.u(width) if width > 1 else width, color)
        d.add(fixed.MoveToEx(d.u(6), d.u(row)), fixed.LineTo(d.u(60), d.u(row)))
        d.add(fixed.MoveToEx(d.u(68), d.u(row + 10)), fixed.LineTo(d.u(122), d.u(row)))
        row += 16
    d.pen(PS_SOLID, 0, 0x00FFFF)
    d.add(fixed.SetROP2(R2_XORPEN))
    d.add(fixed.MoveToEx(d.u(6), d.u(120)), fixed.LineTo(d.u(122), d.u(4)))
    d.add(fixed.MoveToEx(d.u(6), d.u(4)), fixed.LineTo(d.u(122), d.u(120)))


def checker():
    colours = ((255, 0, 0), (0, 160, 0), (0, 0, 255), (255, 255, 0), (0, 0, 0), (255, 255, 255))
    pixels = bytes(value for colour in colours for value in colour)
    dib = encode_dib24(RGBBitmap(3, 2, pixels)).data
    return dib[:40], dib[40:]


def dib_transfers(d):
    info, bits = checker()
    offset = 8 + struct.calcsize("<" + bitmaps.StretchDIBits.wire_layout)

    def stretch(left, top, width, height):
        d.add(
            bitmaps.StretchDIBits(
                0,
                0,
                0,
                0,
                d.u(left),
                d.u(top),
                0,
                0,
                3,
                2,
                offset,
                len(info),
                offset + len(info),
                len(bits),
                0,
                SRCCOPY,
                d.u(width),
                d.u(height),
                info + bits,
            )
        )

    stretch(8, 8, 48, 32)
    stretch(120, 8, -48, 32)
    stretch(8, 88, 48, -32)
    stretch(72, 56, 6, 4)
    offset = 8 + struct.calcsize("<" + bitmaps.SetDIBitsToDevice.wire_layout)
    d.add(
        bitmaps.SetDIBitsToDevice(
            0,
            0,
            0,
            0,
            d.u(96),
            d.u(100),
            0,
            0,
            3,
            2,
            offset,
            len(info),
            offset + len(info),
            len(bits),
            0,
            0,
            2,
            info + bits,
        )
    )


def clipping(d):
    d.brush(BS_SOLID, 0x0080FF)
    d.add(fixed.IntersectClipRect(*d.rect(20, 20, 108, 108)))
    d.add(fixed.ExcludeClipRect(*d.rect(50, 40, 78, 88)))
    d.add(fixed.Rectangle(*d.rect(0, 0, 128, 128)))


def region_clip(d):
    """Region data is in reference-device pixels, not logical units."""
    rectangles = ((10, 10, 60, 40), (30, 50, 100, 90))
    data = struct.pack("<4I4i", 32, 1, len(rectangles), 16 * len(rectangles), 10, 10, 100, 90)
    data += b"".join(struct.pack("<4i", *rectangle) for rectangle in rectangles)
    d.add(variable.ExtSelectClipRgn(RGN_COPY, data))
    d.brush(BS_SOLID, 0x00C000)
    d.add(fixed.Rectangle(*d.rect(0, 0, 128, 128)))


def pattern_blits(d):
    d.brush(BS_SOLID, 0xC00000)
    blit = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "data": b""}

    def pat_blt(left, top, width, height, rop):
        d.add(
            bitmaps.BitBlt(
                **blit | {"x": d.u(left), "y": d.u(top), "width": d.u(width), "height": d.u(height), "rop": rop}
            )
        )

    pat_blt(8, 8, 60, 40, PATCOPY)
    pat_blt(40, 30, 80, 60, DSTINVERT)
    pat_blt(100, 110, -30, -12, PATCOPY)


def gradient_dib(width=32, height=24):
    """Distinct colours per pixel, so any source offset or scaling shows."""
    pixels = bytes(
        value
        for y in range(height)
        for x in range(width)
        for value in ((x * 8) % 256, (y * 10) % 256, ((x + y) * 5 + 40) % 256)
    )
    dib = encode_dib24(RGBBitmap(width, height, pixels)).data
    return dib[:40], dib[40:]


def mono_dib():
    """An 8x8 1-bpp checkerboard with a navy and yellow colour table."""
    header = struct.pack("<IiiHHIIiiII", 40, 8, 8, 1, 1, 0, 32, 0, 0, 2, 0)
    colours = bytes((128, 0, 0, 0, 0, 255, 255, 0))  # BGRX navy, yellow.
    rows = b"".join(bytes((0xAA if y % 2 else 0x55, 0, 0, 0)) for y in range(8))
    return header + colours, rows


def source_blit(d, cls, left, top, width, height, rop, source, *, src=(0, 0), src_size=None):
    """A BitBlt or StretchBlt from a DIB; positions are design units, extents logical."""
    info, bits = source
    offset = 8 + struct.calcsize("<" + cls.wire_layout)
    fields = dict.fromkeys(cls.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0}
    fields |= {"x": d.u(left), "y": d.u(top), "width": width, "height": height, "rop": rop}
    fields |= {"src_x": src[0], "src_y": src[1], "background": 0xFFFFFF}
    fields |= {"bitmap_offset": offset, "bitmap_size": len(info), "bits_offset": offset + len(info)}
    fields |= {"bits_size": len(bits), "data": info + bits}
    if src_size is not None:
        fields |= {"src_width": src_size[0], "src_height": src_size[1]}
    d.add(cls(**fields))


def bit_blits(d):
    gradient = gradient_dib()
    d.brush(BS_SOLID, 0x808080)
    blit = dict.fromkeys(bitmaps.BitBlt.fields, 0) | {"src_m11": 1.0, "src_m22": 1.0, "data": b""}
    d.add(bitmaps.BitBlt(**blit | {"x": 0, "y": d.u(64), "width": d.extent, "height": d.u(64), "rop": PATCOPY}))
    source_blit(d, bitmaps.BitBlt, 4, 4, 12, 9, SRCCOPY, gradient)
    source_blit(d, bitmaps.BitBlt, 44, 4, 12, 9, SRCCOPY, gradient, src=(5, 3))
    source_blit(d, bitmaps.BitBlt, 84, 4, 9, 12, SRCCOPY, mono_dib())
    d.brush(BS_SOLID, 0x0000FF)
    for index, rop in enumerate((SRCINVERT, SRCAND, SRCPAINT, NOTSRCCOPY, MERGECOPY, SRCERASE)):
        source_blit(d, bitmaps.BitBlt, 4 + 40 * (index % 3), 70 + 30 * (index // 3), 14, 10, rop, gradient, src=(2, 1))


def stretch_blits(d):
    gradient = gradient_dib()

    def stretch(left, top, width, height, **options):
        right, bottom = d.u(left + width), d.u(top + height)
        source_blit(
            d, bitmaps.StretchBlt, left, top, right - d.u(left), bottom - d.u(top), SRCCOPY, gradient, **options
        )

    stretch(4, 4, 36, 27, src=(1, 2), src_size=(4, 3))
    stretch(84, 4, -36, 27, src=(1, 2), src_size=(4, 3))
    stretch(44, 60, 36, -27, src=(1, 2), src_size=(4, 3))
    stretch(4, 64, 20, 15, src_size=(32, 24))
    d.add(fixed.SetStretchBltMode(COLORONCOLOR))
    stretch(84, 64, 20, 15, src_size=(32, 24))
    d.add(fixed.SetStretchBltMode(HALFTONE))
    stretch(84, 96, 30, 22, src=(3, 3), src_size=(13, 9))


def markers(d):
    for index in range(d.extent):
        d.add(
            fixed.SetPixelV(index, index, index + 1),
            fixed.SetPixelV(index, d.extent - 1 - index, 0x010000 * (index + 1)),
        )


CONTENT = {
    "shapes": shapes,
    "lines": lines,
    "dib": dib_transfers,
    "clip": clipping,
    "region-clip": region_clip,
    "patblt": pattern_blits,
    "bitblt": bit_blits,
    "stretchblt": stretch_blits,
    "markers": markers,
}


def page_cases():
    """Page mappings played at 1:1; the mapping is folded into the playback transform."""
    unit = Drawing(128)
    unit.add(fixed.SetMapMode(2))  # MM_LOMETRIC: 0.1 mm units, y up.
    unit.add(fixed.Rectangle(50, -50, 250, -200), fixed.Ellipse(150, -150, 330, -330))
    yield "emf-page-lometric", unit.metafile()
    anisotropic = Drawing(128)
    anisotropic.add(
        fixed.SetMapMode(8),
        fixed.SetWindowOrgEx(-100, 50),
        fixed.SetWindowExtEx(1000, -700),
        fixed.SetViewportOrgEx(5, 120),
        fixed.SetViewportExtEx(113, 97),
    )
    anisotropic.add(fixed.Rectangle(0, 0, 400, 300), fixed.Ellipse(300, 200, 800, 900))
    anisotropic.add(fixed.MoveToEx(-100, 50), fixed.LineTo(900, -650))
    yield "emf-page-anisotropic", anisotropic.metafile()
    isotropic = Drawing(128)
    isotropic.add(fixed.SetMapMode(7), fixed.SetWindowExtEx(200, 100), fixed.SetViewportExtEx(128, 128))
    isotropic.add(fixed.Rectangle(10, 10, 190, 90), fixed.Ellipse(20, 20, 180, 80))
    yield "emf-page-isotropic", isotropic.metafile()
    scaled = Drawing(51)
    scaled.add(fixed.SetMapMode(8), fixed.SetWindowExtEx(128, 128), fixed.SetViewportExtEx(51, 51))
    shapes_on_grid = Drawing(128)
    shapes(shapes_on_grid)
    scaled.add(*shapes_on_grid.records)
    yield "emf-page-scaled-shapes", scaled.metafile()


def cases():
    yield from with_windows(drawings())


def drawings():
    for content, draw in CONTENT.items():
        for scale, extent in EXTENTS.items():
            drawing = Drawing(extent)
            draw(drawing)
            yield f"emf-{content}-{scale}", drawing.metafile()
    yield from page_cases()
    yield from emf_feature_fixtures.cases(Drawing)
    yield from dib_malformed_cases.emf_cases()
    yield from core_dib_pattern_cases.emf_cases()
    yield from usage_feature_fixtures.emf_cases()
    yield from rare_form_fixtures.emf_cases(Drawing)
    yield from saved_image_fixtures.emf_cases()
    yield from pal_indices_pattern_cases.emf_cases()
    yield from alpha_flag_cases.emf_cases()
    yield from alpha_bitfields_cases.cases()
    yield from malformed_emf_cases.cases()
    yield from font_edge_fixtures.cases(Drawing)
    yield from broken_fonts.cases(Drawing)
    yield from text_width_fixtures.cases(Drawing)
    yield from colour_space_fixtures.cases(Drawing)
    yield from emfplus_fixtures.cases()
    yield from extreme_emf_cases.cases()
    yield from emfplus_gdi_fixtures.cases()
    yield from emfplus_get_dc_corpus_fixtures.cases()
    yield from emfplus_shape_fixtures.cases()
    yield from emfplus_antialias_fixtures.cases()
    yield from emfplus_coordinate_fixtures.cases()
    yield from emfplus_clipping_fixtures.cases()
    yield from emfplus_text_fixtures.cases()
    yield from emfplus_compositing_fixtures.cases()
    yield from emfplus_cap_fixtures.cases()
    yield from emfplus_rare_form_fixtures.cases()
    yield from emfplus_record_fixtures.cases()
    yield from emfplus_image_fixtures.cases()
    yield from emfplus_refused_image_fixtures.cases()
    yield from emfplus_refused_bmp_fixtures.cases()
    yield from emfplus_refused_icon_fixtures.cases()
    yield from emfplus_decoder_edge_fixtures.cases()
    yield from emfplus_refused_jpeg_fixtures.cases()
    yield from emfplus_refused_tiff_fixtures.cases()
    yield from emfplus_damaged_image_fixtures.cases()
    yield from emfplus_bmp_png_edge_fixtures.cases()
    yield from emfplus_image_rule_fixtures.cases()
    yield from emfplus_tiff_tag_fixtures.cases()
    yield from emfplus_tiff_layout_fixtures.cases()
    yield from emfplus_jpeg_kind_fixtures.cases()
    yield from emfplus_old_jpeg_fixtures.cases()
    yield from emfplus_jpeg_sampling_fixtures.cases()
    yield from emfplus_image_header_fixtures.cases()
    yield from emfplus_other_format_fixtures.cases()
    yield from emfplus_effect_fixtures.cases()
    yield from emfplus_brush_fixtures.cases()
    yield from emfplus_string_fixtures.cases()
    yield from emfplus_broken_font_fixtures.cases()
    yield from emfplus_turned_fixtures.cases()
    yield from emfplus_degenerate_fixtures.cases()
    yield from emfplus_version2_fixtures.emf_cases()
    yield from half_pixel_fixtures.cases()
    yield from frame_micrometre_fixtures.cases()
    yield from escapement_fixtures.cases()
    yield from scaled_em_fixtures.cases()
    yield from upright_cell_fixtures.cases()
    yield from stock_font_cases.emf_cases()
    yield from turned_cell_cases.emf_cases()
    yield from turned_transfer_fixtures.cases(Drawing)
    yield from transfer_edge_fixtures.cases(Drawing)
    yield from cleartype_reach_fixtures.cases()
    yield from aligned_extent_fixtures.cases()
    yield from accent_fixtures.cases()
    yield from stroke_tip_fixtures.emf_cases()
    yield from vertical_face_cases.emf_cases()
    yield from vertical_text_cases.emf_cases()
    yield from text_spacing_cases.emf_cases()
    yield from centred_text_cases.emf_cases()
    yield from composite_fixtures.cases()
    yield from samples_fixtures.cases()
    yield from emfplus_edge_fixtures.cases()
    yield from direction_fixtures.cases()
    yield from text_path_fixtures.cases(Drawing)
    yield from axis_cases.cases()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=FIXTURES)
    args = parser.parse_args(argv)
    args.output.mkdir(parents=True, exist_ok=True)
    for name, metafile in cases():
        (args.output / f"{name}.emf").write_bytes(metafile.to_bytes())
        print(name)


if __name__ == "__main__":
    main()
