"""Faces and glyphs as FreeType loads them, which one lock shares among threads."""

from ctypes import byref, cast, create_string_buffer, string_at
from functools import lru_cache
from io import BytesIO
from threading import RLock

import freetype as ft
from fontTools.ttLib import TTFont
from PIL import Image

from .components import placed_offsets, shift_outline
from .gdi import UnsupportedOperation

# freetype-py shares one FT_Library, whose face list is not thread-safe:
# creating and destroying faces is serialized. Faces are destroyed by the
# garbage collector in whichever thread releases them, hence re-entrancy.
FREETYPE = RLock()
# FreeType's errors from running TrueType instructions, Invalid_Opcode to Too_Many_Instruction_Defs.
INSTRUCTION_ERRORS = range(0x80, 0x8E)


class UnrealizedFont(UnsupportedOperation):
    """A font GDI selects but cannot realize, or a glyph whose outline it cannot read; text in it draws nothing."""


class Face(ft.Face):
    def __del__(self):
        with FREETYPE:
            super().__del__()

    @classmethod
    def outlines(cls, data, index=0):
        """The face whose outlines FreeType scales, whatever bitmap strikes it has."""
        face = cls.from_bytes(data, index=index)
        if face.is_scalable:
            return face
        return cls.from_bytes(_without_strikes(data, index))


def load_glyph(face, index, flags) -> int:
    """Load a glyph, without hinting where the font program or the control value program fails: Windows then
    draws the outlines as they are. Return the flags that loaded it."""
    try:
        face.load_glyph(index, flags)
    except ft.FT_Exception as error:
        if flags & ft.FT_LOAD_NO_HINTING or error.errcode not in INSTRUCTION_ERRORS:
            raise
        flags |= ft.FT_LOAD_NO_HINTING
        face.load_glyph(index, flags)
    return flags


def load_placed(face, index, flags, composites, grids) -> None:
    """Load a glyph at the face's size as ``load_glyph`` does, with its components where GDI's scaler puts them.

    ``composites`` are the font's, None without any, and ``grids`` what ``offset_grids`` gives.
    """
    flags = load_glyph(face, index, flags)
    if composites is None or not composites.components(index):
        return
    loaded = {index: face.glyph.outline.points}

    def points(glyph):
        if glyph not in loaded:
            face.load_glyph(glyph, flags)
            loaded[glyph] = face.glyph.outline.points
        return loaded[glyph]

    # Without smoothing, the instructions fit the glyph's origin too.
    hinted, unsmoothed = not flags & ft.FT_LOAD_NO_HINTING, flags >> 16 & 15 == ft.FT_RENDER_MODE_MONO
    fitted, smoothed = hinted and unsmoothed, hinted and not unsmoothed
    # Smoothed glyphs are measured at the size's own scales, which are a little off for a font of whole pixels per em.
    scales = composites.scales(face.size, hinted=fitted)
    offsets = placed_offsets(composites, points, scales, grids=grids, fitted=fitted, smoothed=smoothed)
    shifts = composites.contour_shifts(index, offsets)
    if len(loaded) > 1:
        face.load_glyph(index, flags)
    if shifts is not None:
        shift_outline(face.glyph.outline, shifts)


@lru_cache(maxsize=32)
def draws_stubs(data, index) -> bool:
    """Whether dropout control fills the tips of a face's glyphs: unless the face's own programs, read here at 16
    pixels per em, turn dropout control on without them (``SCANTYPE`` 1 and 5)."""
    with FREETYPE:
        face = Face.outlines(data, index)
    face.set_char_size(16 * 64)
    try:
        face.load_glyph(0, ft.FT_LOAD_TARGET_MONO | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP)
    except ft.FT_Exception:
        return True
    # FreeType ignores dropouts where no program asks for them; Windows does not. CFF outlines fill reversed.
    unasked = ft.FT_OUTLINE_IGNORE_DROPOUTS | ft.FT_OUTLINE_REVERSE_FILL
    return bool(face.glyph.outline.flags & (unasked | ft.FT_OUTLINE_INCLUDE_STUBS))


@lru_cache(maxsize=8)
def _without_strikes(data, index):
    """A face without its bitmap strikes, whose outlines FreeType then scales.

    FreeType scales no glyph of a face with strikes whose only outline is
    .notdef's, as FontForge writes a bitmap font. Windows draws the outlines
    of such a face where no strike fits.
    """
    with TTFont(BytesIO(data), fontNumber=index, recalcBBoxes=False, recalcTimestamp=False) as font:
        for tag in ("EBLC", "EBDT", "EBSC", "CBLC", "CBDT", "sbix"):
            if tag in font:
                del font[tag]
        stream = BytesIO()
        font.save(stream)
    return stream.getvalue()


# The most pixels per em that FreeType sizes a face to.
MOST_PIXELS_PER_EM = 0xFFFF
# The most pixels across and down that its rasterizer takes in every version.
MOST_BITMAP_PIXELS = 0x7FFF
RASTER_OVERFLOW = 0x62


def unpack_bitmap(bitmap):
    """Copy FreeType's bitmap of one bit a pixel to 0 or 255 a byte, row-major.

    Read the raw buffer once rather than through freetype-py's per-byte
    ``buffer`` list.
    """
    width, rows, pitch = bitmap.width, bitmap.rows, bitmap.pitch
    if not width or not rows:
        return b""
    if pitch <= 0:
        # FreeType renders outlines downwards.
        raise RuntimeError(f"FreeType rendered a bitmap with pitch {pitch}")
    data = string_at(bitmap._FT_Bitmap.buffer, rows * pitch)
    return Image.frombytes("1", (width, rows), data, "raw", "1", pitch).convert("L").tobytes()


def draw_outline(outline):
    """The pixels of an outline that has some points: the left and top of its bitmap, y up, its size, and 0 or 255 a
    pixel, row-major.

    ``FT_Render_Glyph`` would draw the same in the face's glyph slot, but from FreeType 2.14 it refuses a bitmap more
    than ten times as large as the size set for the face, which says nothing of an outline that was scaled here.
    ``RASTER_OVERFLOW`` is still the error for one that is too large, or has too many edges in a row.
    """
    shape, box = outline._FT_Outline, ft.FT_BBox()
    ft.FT_Outline_Get_CBox(byref(shape), byref(box))
    (left, right), (bottom, top) = _pixel_centres(box.xMin, box.xMax), _pixel_centres(box.yMin, box.yMax)
    width, height = right - left, top - bottom
    if max(width, height) > MOST_BITMAP_PIXELS:
        raise ft.FT_Exception(RASTER_OVERFLOW)
    pitch = (width + 15) // 16 * 2
    bitmap = ft.FT_Bitmap(rows=height, width=width, pitch=pitch, num_grays=256, pixel_mode=ft.FT_PIXEL_MODE_MONO)
    data = create_string_buffer(pitch * height)
    bitmap.buffer = cast(data, type(bitmap.buffer))
    ft.FT_Outline_Translate(byref(shape), -64 * left, -64 * bottom)
    error = ft.FT_Outline_Get_Bitmap(ft.get_handle(), byref(shape), byref(bitmap))
    ft.FT_Outline_Translate(byref(shape), 64 * left, 64 * bottom)
    if error:
        raise ft.FT_Exception(error)
    return (left, top), (width, height), unpack_bitmap(ft.Bitmap(bitmap))


def _pixel_centres(low, high):
    """The pixels whose centres a stretch in 26.6 holds, from the first to past the last. Where it holds none, the one
    that has most of it, so that dropout control finds the pixel in the bitmap: as FreeType does it."""
    first, end = low + 31 >> 6, high + 32 >> 6
    if first == end:
        before = (low + 31) % 64 + (high + 32) % 64 < 63
        return first - before, end + (not before)
    return first, end
