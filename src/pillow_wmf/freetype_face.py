"""Faces and glyphs as FreeType loads them, which one lock shares among threads."""

from ctypes import Structure, byref, c_int, c_long, c_uint, string_at
from fractions import Fraction
from functools import lru_cache
from io import BytesIO
from itertools import pairwise
from threading import RLock

import freetype as ft
from fontTools.ttLib import TTFont
from PIL import Image

from .binary import FormatError
from .components import shift_outline, sized_offsets
from .font_queries import controls_scan, deciding
from .font_scaler import fix_mul
from .font_tables import FONT_ERRORS, reading_font
from .gdi import UnsupportedOperation
from .outline_scan import raw_contours

# freetype-py shares one FT_Library, whose face list is not thread-safe:
# creating and destroying faces is serialized. Faces are destroyed by the
# garbage collector in whichever thread releases them, hence re-entrancy.
# So are loads that run instructions, whose interpreter is the library's too.
FREETYPE = RLock()
# The most pixels an em for which FreeType fits PostScript outlines to the grid.
_LARGEST_FITTED = 2000


class UnrealizedFont(UnsupportedOperation):
    """A font GDI selects but cannot realize; text in it draws nothing."""


class _SizeRequest(Structure):
    """FreeType's ``FT_Size_RequestRec``, which freetype-py leaves out."""

    _fields_ = (("type", c_int), ("width", c_long), ("height", c_long), ("across", c_uint), ("down", c_uint))


# FT_SIZE_REQUEST_TYPE_SCALES: the size is given as its two scales.
_SCALES = 4


class Face(ft.Face):
    def __del__(self):
        with FREETYPE:
            super().__del__()

    def load_glyph(self, index, flags=ft.FT_LOAD_DEFAULT) -> None:
        """Load a glyph, without an outline where FreeType cannot read it.

        GDI+ leaves out such a glyph and keeps its advance. GDI draws nothing at all of a text with one. We leave out
        only the glyph there too, on purpose.
        """
        try:
            super().load_glyph(index, flags)
        except ft.FT_Exception:
            slot, units = self._FT_Face.contents.glyph.contents, flags & ft.FT_LOAD_NO_SCALE
            slot.format, slot.outline.n_points, slot.outline.n_contours = ft.FT_GLYPH_FORMAT_OUTLINE, 0, 0
            slot.advance.x = self.get_advance(index, flags | ft.FT_LOAD_NO_HINTING) >> (0 if units else 10)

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


def fine_points(face, index) -> list[tuple[Fraction, int]]:
    """The points in font units of a glyph with a PostScript outline, which the face then has loaded.

    Those of a style of a variable font lie between whole units. FreeType cuts them off to whole ones, except when it
    fits the glyph to a grid, which moves points up and down alone. So those across are from the largest grid that it
    fits to.
    """
    steps = max(1, _LARGEST_FITTED * 64 // face.units_per_EM)
    used, size = face._FT_Face.contents.size, ft.FT_Size()
    error = ft.FT_New_Size(face._FT_Face, byref(size)) or ft.FT_Activate_Size(size)
    if error:
        raise ft.FT_Exception(error)
    try:
        face.scale(steps << 16, steps << 16)
        load_glyph(face, index, ft.FT_LOAD_NO_AUTOHINT | ft.FT_LOAD_NO_BITMAP)
        fitted = face.glyph.outline.points
    finally:
        ft.FT_Activate_Size(used)
        ft.FT_Done_Size(size)
    load_glyph(face, index, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
    points = face.glyph.outline.points
    if len(points) != len(fitted):
        return points
    return [(Fraction(x, steps), y) for (x, _), (_, y) in zip(fitted, points, strict=True)]


def hinting_target(smoothing) -> int:
    """FreeType's way of hinting for a smoothing: None, "gray" or "cleartype"."""
    return {None: ft.FT_LOAD_TARGET_MONO, "gray": ft.FT_LOAD_TARGET_NORMAL, "cleartype": ft.FT_LOAD_TARGET_LCD}[
        smoothing
    ]


def load_glyph(face, index, flags) -> None:
    with FREETYPE:
        face.load_glyph(index, flags)


def design_contours(face, index, composites, offsets, pieces=8) -> list:
    """The contours of a glyph's outline that the face has loaded in font units, as ``raw_contours`` gives them.

    FreeType rounds the points of parts with a scale to whole units, and these are not rounded. ``offsets`` are what
    ``contour_offsets`` gives. The face may then have another glyph loaded.
    """
    contours = list(raw_contours(face.glyph.outline, pieces))
    parts = _scaled_parts(face, index, composites)
    for number, (part, points) in parts.items():
        across, up, _, _ = offsets[number]
        exact = (part.exact(*point) for point in points)
        contours[number] = [
            ((x + across, y + up), tag) for (x, y), (_, tag) in zip(exact, contours[number], strict=True)
        ]
    return contours


def _scaled_parts(face, index, composites) -> dict:
    """What ``Composites.scaled`` finds; the face may then have another glyph loaded."""

    def contours(part):
        load_glyph(face, part, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        outline = face.glyph.outline
        starts = [0, *(end + 1 for end in outline.contours)]
        return [outline.points[start:end] for start, end in pairwise(starts)]

    return {} if composites is None else composites.scaled(index, contours)


def load_fitted(face, index, flags, fitted) -> bool:
    """Load a glyph with the points where instructions ``fitted`` them; see ``FontPrograms``. Whether it has as many."""
    face.load_glyph(index, flags | ft.FT_LOAD_NO_HINTING)
    outline = face.glyph.outline._FT_Outline
    if outline.n_points != len(fitted.points):
        return False
    for number, ((x, y), on) in enumerate(zip(fitted.points, fitted.on, strict=True)):
        point = outline.points[number]
        point.x, point.y = x, y
        outline.tags[number] = outline.tags[number] & ~1 | on
    return True


def load_placed(face, index, flags, composites, grids) -> None:
    """Load a glyph at the face's size as ``load_glyph`` does, with its components where GDI's scaler puts them.

    ``composites`` are the font's, None without any, and ``grids`` what ``offset_grids`` gives. For a glyph as its
    instructions fit it, see ``load_fitted``.
    """
    if composites is None or not composites.components(index):
        load_glyph(face, index, flags)
        return
    parts = _scaled_parts(face, index, composites)
    load_glyph(face, index, flags | ft.FT_LOAD_NO_HINTING)
    scales = face.size.x_scale, face.size.y_scale
    shifts = composites.contour_shifts(index, sized_offsets(*scales, grids=grids))
    if shifts is not None:
        shift_outline(face.glyph.outline, shifts)
    if parts and face.glyph.outline.n_contours:
        _scale_once(face.glyph.outline, parts, *scales)


def _scale_once(outline, parts, x_scale, y_scale) -> None:
    """Move the points of an outline's scaled ``parts`` from where FreeType rounded them, to the size and then after
    each scale, to where they lie if they are only rounded in the end."""
    data = outline._FT_Outline
    ends = [-1, *(data.contours[number] for number in range(data.n_contours))]
    for number, (part, points) in parts.items():
        for point, (x, y) in enumerate(points, ends[number] + 1):
            applied = part.rounded(fix_mul(x, x_scale), fix_mul(y, y_scale))
            across, up = part.exact(x, y)
            data.points[point].x += fix_mul(across, x_scale) - applied[0]
            data.points[point].y += fix_mul(up, y_scale) - applied[1]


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


@lru_cache(maxsize=32)  # One for each font of a document, most often.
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
