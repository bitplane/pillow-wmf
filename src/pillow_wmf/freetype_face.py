"""Faces and glyphs as FreeType loads them, which one lock shares among threads."""

from ctypes import Structure, byref, c_int, c_long, c_uint, cast, create_string_buffer, string_at
from functools import lru_cache
from io import BytesIO
from threading import RLock

import freetype as ft
from fontTools.ttLib import TTFont
from PIL import Image

from .binary import FormatError
from .components import UNROUNDED, WHOLE, shift_outline, sized_offsets
from .font_queries import controls_scan, deciding
from .font_scaler import fix_div, fix_mul
from .font_tables import FONT_ERRORS, reading_font
from .gdi import UnsupportedOperation

# freetype-py shares one FT_Library, whose face list is not thread-safe:
# creating and destroying faces is serialized. Faces are destroyed by the
# garbage collector in whichever thread releases them, hence re-entrancy.
# So are loads that run instructions, whose interpreter is the library's too.
FREETYPE = RLock()
# FreeType's errors from running TrueType instructions, Invalid_Opcode to Too_Many_Instruction_Defs.
INSTRUCTION_ERRORS = range(0x80, 0x8E)
# What instructions leave in the tags of points they moved, FT_CURVE_TAG_TOUCH_BOTH.
TOUCHED = 0x18


class UnrealizedFont(UnsupportedOperation):
    """A font GDI selects but cannot realize, or a glyph whose outline it cannot read; text in it draws nothing."""


class _SizeRequest(Structure):
    """FreeType's ``FT_Size_RequestRec``, which freetype-py leaves out."""

    _fields_ = (("type", c_int), ("width", c_long), ("height", c_long), ("across", c_uint), ("down", c_uint))


# FT_SIZE_REQUEST_TYPE_SCALES: the size is given as its two scales.
_SCALES = 4


class Face(ft.Face):
    def __del__(self):
        with FREETYPE:
            super().__del__()

    def scale_across(self, scale) -> None:
        """Set the 16.16 scale of design units to 26.6 pixels across, which a size in 26.6 pixels per em rounds."""
        self.scale(scale, self.size.y_scale)

    def scale(self, across, up) -> None:
        """Set both of those scales."""
        error = ft.FT_Request_Size(self._FT_Face, byref(_SizeRequest(_SCALES, across, up, 0, 0)))
        if error:
            raise ft.FT_Exception(error)

    @classmethod
    def from_bytes(cls, data, index=0):
        """The face, or ``UnsupportedOperation`` where FreeType refuses the font."""
        try:
            return super().from_bytes(data, index=index)
        except ft.FT_Exception as error:
            raise UnsupportedOperation(f"FreeType cannot read the font: {error}") from error

    @classmethod
    def outlines(cls, data, index=0):
        """The face whose outlines FreeType scales, whatever bitmap strikes it has."""
        face = cls.from_bytes(data, index=index)
        if face.is_scalable:
            return face
        return cls.from_bytes(_without_strikes(data, index))


def hinting_target(smoothing) -> int:
    """FreeType's way of hinting for a smoothing: None, "gray" or "cleartype"."""
    return {None: ft.FT_LOAD_TARGET_MONO, "gray": ft.FT_LOAD_TARGET_NORMAL, "cleartype": ft.FT_LOAD_TARGET_LCD}[
        smoothing
    ]


def load_glyph(face, index, flags) -> int:
    """Load a glyph, without hinting where the font program or the control value program fails: Windows then
    draws the outlines as they are. Return the flags that loaded it."""
    try:
        with FREETYPE:
            face.load_glyph(index, flags)
    except ft.FT_Exception as error:
        if flags & ft.FT_LOAD_NO_HINTING or error.errcode not in INSTRUCTION_ERRORS:
            raise
        flags |= ft.FT_LOAD_NO_HINTING
        face.load_glyph(index, flags)
    return flags


def load_placed(face, index, flags, composites, grids, *, whole=False) -> None:
    """Load a glyph at the face's size as ``load_glyph`` does, with its components where GDI's scaler puts them.

    ``composites`` are the font's, None without any, and ``grids`` what ``offset_grids`` gives. A font of ``whole``
    pixels per em has its instructions see the size in them.
    """
    if composites is None or not composites.components(index):
        load_glyph(face, index, flags)
        return
    face.load_glyph(index, flags | ft.FT_LOAD_NO_HINTING)
    plain = face.glyph.outline.points
    flags = load_glyph(face, index, flags)
    size, applied = face.size, (UNROUNDED, UNROUNDED)
    scales = size.x_scale, size.y_scale
    # The control value program may turn instructions off. Then FreeType rounds no offset. Instructions may also move
    # points back to where they were, but leave a mark on them.
    outline = face.glyph.outline
    if outline.points != plain or any(tag & TOUCHED for tag in outline.tags):
        if whole:
            scales = tuple(fix_div(pixels << 6, face.units_per_EM) for pixels in (size.x_ppem, size.y_ppem))
        if flags >> 16 & 15 == ft.FT_RENDER_MODE_MONO:
            _load_rounded(face, index, flags)
            applied = WHOLE, WHOLE
        else:
            applied = WHOLE if _rounded_across(face, index, flags, composites, scales, plain) else UNROUNDED, WHOLE
    shifts = composites.contour_shifts(index, sized_offsets(*scales, applied=applied, grids=grids))
    if shifts is not None:
        shift_outline(face.glyph.outline, shifts)


def halves_up(outline, design, size):
    """Give the points that FreeType rounds a half down to, the 26.6 unit up that GDI's scaler rounds it to.

    Only where the instructions left the point there or moved it by whole pixels: they round what else they move, or
    place it between other points.
    """
    if len(outline.points) != len(design):
        return
    for i, place in enumerate(design):
        point = outline._FT_Outline.points[i]
        for axis, scale in (("x", size.x_scale), ("y", size.y_scale)):
            exact = place[axis == "y"] * scale
            if exact < 0 and exact % 0x10000 == 0x8000 and (getattr(point, axis) - (exact >> 16)) % 64 == 0:
                setattr(point, axis, getattr(point, axis) + 1)


def _load_rounded(face, index, flags) -> None:
    """Load an unsmoothed glyph again, with its offsets in whole pixels before its own instructions see them.

    Before FreeType 2.14 only the older interpreter rounds them across, which is otherwise the same without smoothing.
    It takes what the control value program left from the load before.
    """
    library, name = ft.get_handle(), (b"truetype", b"interpreter-version")
    usual, older = c_uint(), c_uint(35)
    with FREETYPE:
        # FreeType may be built with one interpreter only. Then these fail, and change nothing.
        ft.FT_Property_Get(library, *name, byref(usual))
        ft.FT_Property_Set(library, *name, byref(older))
        try:
            load_glyph(face, index, flags)
        finally:
            ft.FT_Property_Set(library, *name, byref(usual))


def _rounded_across(face, index, flags, composites, scales, plain) -> bool:
    """Whether the offsets across a smoothed glyph are in whole pixels. It is loaded, and has its points at ``plain``
    without instructions.

    FreeType rounds them from 2.14 on where the font's instructions may move points across. The instructions may, too.
    """
    points, contours = face.glyph.outline.points, face.glyph.outline.contours
    scale, slack = fix_div(scales[0], face.size.x_scale), 2 * (scales[0] != face.size.x_scale)
    still = [abs(x - fix_mul(at, scale)) <= slack for (x, _), (at, _) in zip(points, plain, strict=True)]
    offsets = sized_offsets(*scales, applied=(UNROUNDED, WHOLE))
    shifts = composites.contour_shifts(index, offsets) or ()
    moved = (
        across and not any(still[start : end + 1])
        for start, end, (across, _) in zip((0, *(end + 1 for end in contours)), contours, shifts, strict=False)
    )
    if not any(moved):
        return False
    # If they were in whole pixels before, rounding them changes nothing.
    unsmoothed = flags & ~(15 << 16) | ft.FT_LOAD_TARGET_MONO
    load_glyph(face, index, unsmoothed)
    points = face.glyph.outline.points
    _load_rounded(face, index, unsmoothed)
    rounded = face.glyph.outline.points == points
    load_glyph(face, index, flags)
    return rounded


@lru_cache(maxsize=4096)
def dropout_control(data, index, glyph, across, down, *, rotated=False, stretched=False, sized=True) -> dict[str, bool]:
    """Whether a glyph has dropout control, whether that fills the tips of its strokes, and whether it is "smart":
    the arguments of ``scan_outline`` and ``smoothed_mask``.

    The face's programs and the glyph's own decide, by the pixels per em ``across`` and ``down``, and for glyphs whose
    axes are not the device's (``rotated``), or that are not upright with equal scales (``stretched``). Where they leave
    it to the rasterizer, glyphs have it up to 32 pixels per em, tips included.
    """
    unasked = {"dropout": down <= 32, "stubs": True, "smart": False}
    try:
        with FREETYPE:
            face = _deciding(data, index, rotated, stretched, sized)
            if face is None:
                return unasked
            # Sized for each glyph, so that the face's programs run again: FreeType 2.14 leaves a glyph that has no
            # program with what the one of the glyph before asked for.
            face.set_char_size(max(1, across) * 64, max(1, down) * 64, 72, 72)
            face.load_glyph(glyph, ft.FT_LOAD_TARGET_MONO | ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP)
            flags = face.glyph.outline.flags
    except ft.FT_Exception:
        return unasked
    if flags & ft.FT_OUTLINE_IGNORE_DROPOUTS:
        # FreeType's default, too, where no program asks.
        return {**unasked, "dropout": False} if _controls_scan(data, index) else unasked
    stubs, smart = (bool(flags & flag) for flag in (ft.FT_OUTLINE_INCLUDE_STUBS, ft.FT_OUTLINE_SMART_DROPOUTS))
    return {"dropout": True, "stubs": stubs, "smart": smart}


@lru_cache(maxsize=8)
def _deciding(data, index, rotated, stretched, sized):
    """A face for ``dropout_control`` alone, whose lock guards it, or None if no program asks for dropout control."""
    try:
        with reading_font():
            copy = deciding(data, index, rotated=rotated, stretched=stretched, sized=sized)
    except FormatError:
        return Face.outlines(data, index)
    return None if copy is None else Face.outlines(copy)


@lru_cache(maxsize=32)
def _controls_scan(data, index):
    try:
        return controls_scan(data, index)
    except FONT_ERRORS:
        return False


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
