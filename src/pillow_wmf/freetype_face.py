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
from .components import SIXTEENTHS, UNROUNDED, WHOLE, shift_outline, sized_offsets, to_grid
from .font_queries import controls_scan, deciding
from .font_scaler import fix_div, fix_mul
from .font_tables import FONT_ERRORS, reading_font
from .gdi import UnsupportedOperation
from .outline_scan import raw_contours

# freetype-py shares one FT_Library, whose face list is not thread-safe:
# creating and destroying faces is serialized. Faces are destroyed by the
# garbage collector in whichever thread releases them, hence re-entrancy.
# So are loads that run instructions, whose interpreter is the library's too.
FREETYPE = RLock()
# FreeType's errors from running TrueType instructions, Invalid_Opcode to Too_Many_Instruction_Defs.
INSTRUCTION_ERRORS = range(0x80, 0x8E)
# What instructions leave in the tags of points they moved, FT_CURVE_TAG_TOUCH_BOTH.
TOUCHED = 0x18
# The most pixels an em for which FreeType fits PostScript outlines to the grid.
_LARGEST_FITTED = 2000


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


def design_contours(face, index, composites, offsets, pieces=8) -> tuple[list, dict]:
    """The contours of a glyph's outline that the face has loaded in font units, as ``raw_contours`` gives them.

    FreeType rounds the points of parts with a scale to whole units, and these are not rounded. ``offsets`` are what
    ``contour_offsets`` gives. Those parts are returned, too, as ``Composites.scaled`` finds them. The face may then
    have another glyph loaded.
    """
    contours = list(raw_contours(face.glyph.outline, pieces))
    parts = _scaled_parts(face, index, composites)
    for number, (part, points) in parts.items():
        across, up, _, _ = offsets[number]
        exact = (part.exact(*point) for point in points)
        contours[number] = [
            ((x + across, y + up), tag) for (x, y), (_, tag) in zip(exact, contours[number], strict=True)
        ]
    return contours, parts


def _scaled_parts(face, index, composites) -> dict:
    """What ``Composites.scaled`` finds; the face may then have another glyph loaded."""

    def contours(part):
        load_glyph(face, part, ft.FT_LOAD_NO_SCALE | ft.FT_LOAD_NO_BITMAP)
        outline = face.glyph.outline
        starts = [0, *(end + 1 for end in outline.contours)]
        return [outline.points[start:end] for start, end in pairwise(starts)]

    return {} if composites is None else composites.scaled(index, contours)


def load_placed(face, index, flags, composites, grids, *, whole=False) -> None:
    """Load a glyph at the face's size as ``load_glyph`` does, with its components where GDI's scaler puts them.

    ``composites`` are the font's, None without any, and ``grids`` what ``offset_grids`` gives. The copy of a font with
    glyphs for the parts of others, see ``holding``, has instructions that round offsets to them. A font of ``whole``
    pixels per em has its instructions see the size in them.
    """
    if composites is None or not composites.components(index):
        load_glyph(face, index, flags)
        return
    parts = _scaled_parts(face, index, composites)
    face.load_glyph(index, flags | ft.FT_LOAD_NO_HINTING)
    plain = face.glyph.outline.points
    flags = load_glyph(face, index, flags)
    size, applied, origins, ppem = face.size, (UNROUNDED, UNROUNDED), UNROUNDED, None
    scales = size.x_scale, size.y_scale
    # The control value program may turn instructions off. Then FreeType rounds no offset. Instructions may also move
    # points back to where they were, but leave a mark on them.
    outline = face.glyph.outline
    if outline.points != plain or any(tag & TOUCHED for tag in outline.tags):
        if whole:
            scales = tuple(fix_div(pixels << 6, face.units_per_EM) for pixels in (size.x_ppem, size.y_ppem))
            plain = _at_scales(face, index, flags, scales, plain)
        unsmoothed = flags >> 16 & 15 == ft.FT_RENDER_MODE_MONO
        if face.num_glyphs > composites.count:
            applied, ppem = (WHOLE, WHOLE) if unsmoothed else grids, (size.x_ppem, size.y_ppem)
        elif unsmoothed or grids == (WHOLE, WHOLE):
            _load_rounded(face, index, flags)
            applied = WHOLE, WHOLE
        else:
            fine = grids[0] == SIXTEENTHS
            rounded = _rounded_across(face, index, flags, composites, scales, plain, fine)
            applied = WHOLE if rounded else UNROUNDED, WHOLE
        # FreeType keeps a rounded origin only where instructions may move points across.
        moved = any(x != at for (x, _), (at, _) in zip(face.glyph.outline.points, plain, strict=True))
        if moved and composites.instructed_origin(index):
            origins = WHOLE
    placing = sized_offsets(*scales, applied=applied, grids=grids, origins=origins, ppem=ppem)
    shifts = composites.contour_shifts(index, placing)
    if shifts is not None and grids[0] == SIXTEENTHS and (ppem or applied == (UNROUNDED, WHOLE) != grids):
        origin = fix_mul(composites.origin(index), scales[0])
        rounded = to_grid(origin, origins) - origin
        moves = _moves(face.glyph.outline, [(x - rounded, y) for x, y in plain])
        if ppem:
            # Not those of the instructions that round offsets.
            placing = sized_offsets(*scales, applied=(UNROUNDED, UNROUNDED), grids=grids, origins=origins)
            wanted = composites.contour_shifts(index, placing) or ((0, 0),) * len(shifts)
            moves = [
                [move + across - all_across for move in contour]
                for contour, (across, _), (all_across, _) in zip(moves, shifts, wanted, strict=False)
            ]
        shifts = _aligned(shifts, moves)
    if shifts is not None:
        shift_outline(face.glyph.outline, shifts)
    if parts:
        unsmoothed = grids[0] == WHOLE and flags >> 16 & 15 == ft.FT_RENDER_MODE_MONO
        _scale_once(face.glyph.outline, parts, *scales, unsmoothed=unsmoothed)


def _scale_once(outline, parts, x_scale, y_scale, *, unsmoothed) -> None:
    """Move the points of an outline's scaled ``parts`` from where FreeType rounded them, to the size and then after
    each scale, to where they lie if they are only rounded in the end; see ``mirrored_place`` for ``unsmoothed`` text.
    """
    data = outline._FT_Outline
    ends = [-1, *(data.contours[number] for number in range(data.n_contours))]
    for number, (part, points) in parts.items():
        for point, (x, y) in enumerate(points, ends[number] + 1):
            sized = fix_mul(x, x_scale), fix_mul(y, y_scale)
            applied = part.rounded(*sized)
            across, up = part.exact(x, y)
            place = part.mirrored_place(*sized) if unsmoothed and part.mirrored else fix_mul(across, x_scale)
            data.points[point].x += place - applied[0]
            data.points[point].y += fix_mul(up, y_scale) - applied[1]


def _at_scales(face, index, flags, scales, plain):
    """Where the points of a loaded glyph, now at ``plain``, are at other scales without instructions."""
    usual = face.size.x_scale, face.size.y_scale
    if scales == usual:
        return plain
    face.scale(*scales)
    face.load_glyph(index, flags | ft.FT_LOAD_NO_HINTING)
    plain = face.glyph.outline.points
    face.scale(*usual)
    load_glyph(face, index, flags)
    return plain


def _moves(outline, plain) -> list[list[int]]:
    """How far instructions have moved the points of each contour across, which without them are at ``plain``."""
    moves = [x - at for (x, _), (at, _) in zip(outline.points, plain, strict=True)]
    return [moves[start:end] for start, end in pairwise((0, *(end + 1 for end in outline.contours)))]


def _aligned(shifts, moves):
    """The shifts of contours, some of which ClearType's instructions have put on a sixteenth of a pixel across: the
    one nearest to where GDI has them before."""
    aligned = []
    for (across, down), contour in zip(shifts, moves, strict=False):
        if len(set(contour)) == 1 and 0 < abs(contour[0]) <= SIXTEENTHS // 2:
            across = to_grid(across - contour[0], SIXTEENTHS)
        aligned.append((across, down))
    return tuple(aligned)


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


def _rounded_across(face, index, flags, composites, scales, plain, fine) -> bool:
    """Whether the offsets across a smoothed glyph are in whole pixels. It is loaded, and has its points at ``plain``
    without instructions.

    FreeType rounds them from 2.14 on where the font's instructions may move points across. The instructions may, too.
    """
    offsets = sized_offsets(*scales, applied=(UNROUNDED, WHOLE))
    shifts = composites.contour_shifts(index, offsets, origins=False) or ()
    moves = _moves(face.glyph.outline, plain)
    # ClearType's instructions round to sixteenths, which moves points less than this rounding mostly does.
    if not any(
        across and min(map(abs, contour)) > min(SIXTEENTHS // 2, abs(across) - 1) * fine
        for (across, _), contour in zip(shifts, moves, strict=False)
    ):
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
