"""The GDI records of a metafile that a dual file has as an image.

GDI+ plays the metafile on the device context of the new file as it does on a
picture (see ``metafile_images``), and GDI writes the calls down.
"""

import struct
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import replace

from ..binary import Limits
from ..constants import (
    ALTERNATE,
    BLACKONWHITE,
    COLORONCOLOR,
    GM_ADVANCED,
    OPAQUE,
    R2_COPYPEN,
    SRCCOPY,
    STOCK_OBJECT,
    SYSTEM_FONT,
)
from ..emf import Metafile, RecordType
from ..emf.constants import CommentIdentifier, PublicComment
from ..emf.player import Playback
from ..emf.recorder import Recorder
from ..emf.records import record_type
from ..emf.transform import frame_pixels
from ..gdi import Handle, UnsupportedOperation
from ..numeric import float32_down
from ..text import STOCK_FONTS
from .clipping import Clipping
from .constants import MetafileType
from .coordinates import Coordinates, Device
from .drawing import DrawDriverString, DrawImage, DrawImagePoints, DrawString
from .fixed import Clear, GetDC
from .gdi_records import DEFAULT_PALETTE
from .graphics import Graphics
from .image_geometry import source_to_world
from .image_records import destination
from .images import MetafileImage
from .interpreter import comment_data
from .metafile_images import own_extent, place
from .placement import Rect, gdi_rectangle
from .player import Player
from .records import Record, UnknownRecord
from .shared_records import true_type_stock_font
from .state import State
from .system import MultiFormatStart, SerializableObject
from .validation import file_header
from .writer import DRAWING

# Those that GDI resets before it plays a file on another one's device context.
RESET_OBJECTS = WHITE_BRUSH, BLACK_PEN, DEVICE_DEFAULT_FONT = 0, 7, 14
CLIP_STROKE_PRECIS = 2
# Records that go into the new file as they are. How Windows changes others for it is not known.
KEPT = {
    RecordType[name]
    for name in [
        "ARC",
        "BEGINPATH",
        "CHORD",
        "CREATEBRUSHINDIRECT",
        "CREATEDIBPATTERNBRUSHPT",
        "CREATEMONOBRUSH",
        "CREATEPEN",
        "DELETEOBJECT",
        "ELLIPSE",
        "ENDPATH",
        "EOF",
        "EXCLUDECLIPRECT",
        "EXTSELECTCLIPRGN",
        "INTERSECTCLIPRECT",
        "OFFSETCLIPRGN",
        "PIE",
        "POLYGON",
        "POLYLINE16",
        "RECTANGLE",
        "RESTOREDC",
        "ROUNDRECT",
        "SAVEDC",
        "SELECTCLIPPATH",
        "SELECTOBJECT",
        "SELECTPALETTE",
        "SETBKCOLOR",
        "SETBRUSHORGEX",
        "SETDIBITSTODEVICE",
        "SETMAPMODE",
        "SETMETARGN",
        "SETTEXTCOLOR",
        "SETVIEWPORTEXTEX",
        "SETVIEWPORTORGEX",
        "SETWINDOWEXTEX",
        "SETWINDOWORGEX",
        "SETWORLDTRANSFORM",
        "STRETCHDIBITS",
    ]
}
# EMF+ records of which it isn't known what GDI+ makes in a metafile.
UNKNOWN = {Clear, GetDC, DrawString, DrawDriverString, SerializableObject, MultiFormatStart}


def unknown(what: str) -> UnsupportedOperation:
    return UnsupportedOperation(f"No GDI records for a dual file yet: a metafile {what} drawn as an image")


class _Records(Playback):
    """An EMF whose records GDI writes into the file that is being made, as they are, also those outside the clip."""

    fit_rounding = staticmethod(float32_down)  # As in ``gdi_records``.

    def __init__(self, metafile: Metafile, recorder: Recorder, rect: Rect, limits: Limits):
        super().__init__(metafile, recorder, strict=True, limits=limits, rect=rect)
        self.origin = rect[:2]

    def begin(self) -> bool:
        gdi = self.backend
        gdi.set_graphics_mode(GM_ADVANCED)
        gdi.set_layout(0)
        gdi.set_meta_region()
        for stock in RESET_OBJECTS:
            gdi.select_object(self.lookup(-1, RecordType.HEADER, STOCK_OBJECT | stock))
        gdi.set_background_color(0xFFFFFF)
        gdi.set_text_color(0)
        gdi.set_background_mode(OPAQUE)
        gdi.set_polygon_fill_mode(ALTERNATE)
        gdi.set_rop2(R2_COPYPEN)
        gdi.set_stretch_mode(BLACKONWHITE)
        gdi.set_text_alignment(0)
        gdi.set_brush_origin(0, 0)
        gdi.set_miter_limit(10)
        gdi.move_to(0, 0)
        self.set_transform(-1, RecordType.HEADER)
        return True

    @contextmanager
    def around(self) -> Iterator[None]:
        """What comes before and after the records, or what GDI+ draws instead of them."""
        gdi = self.backend
        gdi.save_dc()
        gdi.save_dc()
        self.begin()
        gdi.set_layout(0)
        gdi.set_brush_origin(*self.origin)
        font = gdi.create_font(replace(true_type_stock_font(SYSTEM_FONT), clip_precision=CLIP_STROKE_PRECIS))
        gdi.select_object(font)
        box = frame_pixels(self.metafile.header)
        gdi.gdi_comment(struct.pack("<II4iI", CommentIdentifier.PUBLIC, PublicComment.BEGINGROUP, *box, 0))
        yield
        gdi.gdi_comment(struct.pack("<II", CommentIdentifier.PUBLIC, PublicComment.ENDGROUP))
        gdi.restore_dc(-1)
        for handle in self.slots:
            if isinstance(handle, Handle):
                gdi.delete_object(handle)
        gdi.restore_dc(-1)
        gdi.select_object(gdi.get_stock_object(SYSTEM_FONT))
        gdi.delete_object(font)

    def play(self) -> None:
        for index, record in enumerate(self.metafile.records):
            kind = record_type(record)
            stock = getattr(record, "object_index", 0) if kind == RecordType.SELECTOBJECT else 0
            if kind not in KEPT or stock & STOCK_OBJECT and stock & ~STOCK_OBJECT in STOCK_FONTS:
                raise unknown("with other records than are known")
            if kind == RecordType.SELECTPALETTE and record.object_index == DEFAULT_PALETTE:
                continue  # GDI+ keeps palettes to itself.
            if kind == RecordType.STRETCHDIBITS:
                if record.rop != SRCCOPY:
                    raise unknown("with other bitmaps than copied ones")
                self.backend.set_stretch_mode(COLORONCOLOR)
            if not self.play_record(index, record):
                break
        if self.levels:
            raise unknown("that saves more states than it restores")


class _Drawings(Player):
    """The EMF+ records of one, whose drawings are to be recorded."""

    def __init__(
        self, metafile: Metafile, graphics: Graphics, limits: Limits, clip: Clipping, coordinates: Coordinates
    ):
        super().__init__(metafile, graphics, strict=True, limits=limits)
        self.state = State(replace(coordinates, device=Device.of(self.header)), clip=clip.contain())

    def ignored(self, index: int, record: Record | UnknownRecord) -> None:
        raise unknown("with an EMF+ record that GDI+ refuses")

    def drawings(self) -> Iterator[Record]:
        """Those that draw. ``state`` is what each is drawn in."""
        for index, record in enumerate(self.metafile.records):
            data = comment_data(record)
            if data is None:
                continue
            for item in self.effective(index, data):
                if type(item) in UNKNOWN:
                    raise unknown(f"with EMF+ {item.kind.name}")
                if item.kind in DRAWING:
                    yield item
                else:
                    self.play_emf_plus(index, item)


class DualMetafile:
    """A metafile in a dual file at the place where a record draws it."""

    def __init__(
        self,
        record: DrawImage | DrawImagePoints,
        image: MetafileImage,
        state: State,
        graphics: Graphics,
        limits: Limits,
    ):
        if getattr(record, "effect", False):
            raise unknown("with an effect")
        if image.metafile_type == MetafileType.WMF_PLACEABLE:
            raise unknown("with a placeable header")
        self.metafile = image.metafile(limits)
        if self.metafile.header.empty:
            raise unknown("without anything in it")
        if state.coordinates.world.kind or state.coordinates.container.kind or state.coordinates.direct is not None:
            raise unknown("under a transform")
        bounds, dpi = own_extent(image, self.metafile)
        # GDI+ writes this transform down, as if the program had multiplied it.
        area, self.matrix = source_to_world(record.source, destination(record), record.unit, dpi)
        where = place(area, self.matrix, bounds, state.coordinates, state.clip)
        if where is None:
            raise unknown("of which nothing shows")
        if where.world is not None or where.bitmap is not None:
            raise unknown("that is turned or mirrored")
        self.clip = state.clip
        if self.clip.area.bands is not None or not self.clipped and not self.clip.area.unlimited:
            raise unknown("within such a clip")
        if self.clipped and self.clip.area.encloses(where.rect):
            raise unknown("within such a clip")
        self.where, self.graphics, self.limits = where, graphics, limits
        self.emf_plus = file_header(self.metafile) is not None

    @property
    def clipped(self) -> bool:
        return not self.clip.area.unlimited

    def record(self, recorder: Recorder, draw: Callable[[Iterable[Record], Player], None]) -> None:
        """Record it on a device context that is saved. ``draw`` gets its EMF+ drawings, after which it is restored."""
        if not self.emf_plus:
            recorder.save_dc()
            recorder.set_icm_mode(1)
        if self.clipped:
            recorder.save_dc()
            recorder.intersect_clip_rect(*self.clip.area.box)
            recorder.set_meta_region()
        records = _Records(self.metafile, recorder, gdi_rectangle(self.where.rect), self.limits)
        with records.around():
            if self.emf_plus:
                # They are drawn as if the metafile began at the origin, but within the clip, wherever it goes.
                within = _Drawings(self.metafile, self.graphics, self.limits, self.clip, Coordinates())
                draw(within.drawings(), within)
            else:
                records.play()
        if self.clipped:
            recorder.restore_dc(-1)
        # The drawings leave another state saved.
        recorder.restore_dc(-2 if self.emf_plus else -1)
