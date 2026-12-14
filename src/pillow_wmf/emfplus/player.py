"""Play an EMF as GDI+ draws it on a bitmap, ``Graphics::DrawImage`` with a metafile.

A file that starts with an EMF+ header plays its EMF+ records, whether or not
it is dual. Its GDI records play only after ``GetDC``, until the next EMF+
comment. Any other file plays its GDI records alone.

Unlike a file played by GDI, the EMF+ in it is never ignored in silence: what
cannot be drawn exactly is an omission, as in ``emf.player``.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial

from ..binary import Limits
from ..emf import RecordType as EmfRecordType
from ..emf.file import Metafile
from ..emf.records import ENVELOPE_SIZE
from ..emf.records import record_type as emf_record_type
from ..gdi import UnsupportedOperation
from ..playback import Omission, PlaybackError
from . import aliased, fixed, system
from .antialias import grid_of
from .brushes import Brush, SolidBrush
from .constants import CompositingMode, CompositingQuality, RecordType, SmoothingMode
from .coordinates import Coordinates, Device
from .gdi_records import GdiRecords
from .graphics import Graphics
from .paths import Path
from .pens import Pen
from .placement import Rect, emf_plus_transform, gdi_rectangle
from .records import Record, UnknownRecord, interpret_record, record_type
from .saves import SavedStates
from .single import Matrix
from .stream import IDENTIFIER, Payload
from .table import ObjectTable
from .validation import accepted, file_header
from .writer import DRAWING

VERSION_1_1_REVISION = 0xDBC01002  # Older files store whether to anti-alias, not the mode.
# Compositing without gamma correction.
PLAIN_QUALITY = (CompositingQuality.DEFAULT, CompositingQuality.HIGH_SPEED, CompositingQuality.ASSUME_LINEAR)


def opaque(argb: int) -> bool:
    return argb >> 24 == 255


@dataclass(frozen=True)
class State:
    """What EMF+ records save and restore.

    A container begins with everything at its default but the clip, which it
    cannot reset to more than it began with.
    """

    coordinates: Coordinates = Coordinates()
    smoothing: int = SmoothingMode.DEFAULT
    compositing: int = CompositingMode.SOURCE_OVER
    quality: int = CompositingQuality.DEFAULT
    clipped: bool = False
    container_clipped: bool = False


class Player:
    """One metafile playing on a ``Graphics``."""

    def __init__(
        self, metafile: Metafile, graphics: Graphics, *, strict: bool, limits: Limits | None, rect: Rect | None
    ):
        self.limits = limits if limits is not None else Limits()
        self.metafile = metafile
        self.graphics = graphics
        self.rect = rect if rect is not None else (0, 0, graphics.surface.width, graphics.surface.height)
        self.context = graphics.gdi_context()
        self.gdi = GdiRecords(metafile, self.context, strict=strict, limits=self.limits, rect=gdi_rectangle(self.rect))
        self.omissions = self.gdi.omissions
        self.header = file_header(metafile)
        self.objects = ObjectTable(self.limits)
        self.state = State()
        if self.header is not None:
            placement = emf_plus_transform(metafile.header, self.rect)
            self.state = State(Coordinates(Device.of(self.header), placement))
        self.saved: SavedStates[State] = SavedStates(self.limits)
        # Whether GDI records play, and whether one has since the last copy.
        self.lent = self.header is None
        self.drawn = False

    def run(self) -> tuple[Omission, ...]:
        surface = self.graphics.surface
        if self.rect != (0, 0, surface.width, surface.height):
            names = ("left", "top", "right", "bottom")
            self.context.intersect_clip_rect(**dict(zip(names, self.rect, strict=True)))
        if self.gdi.begin():
            records = enumerate(self.metafile.records)
            if all(self.play_record(index, record) for index, record in records):
                self.gdi.stopped()
            self.release_dc()
        return self.omissions.result()

    def play_record(self, index: int, record) -> bool:
        """Play a record of the file; False where the playback ends."""
        kind = emf_record_type(record)
        if kind == EmfRecordType.EOF:
            return False
        body = record.to_bytes()[ENVELOPE_SIZE:] if kind == EmfRecordType.COMMENT else b""
        data = body[4:]
        if data[:4] == IDENTIFIER:
            if self.header is None:
                return True
            self.release_dc()
            self.lent = False
            size = int.from_bytes(body[:4], "little")
            return not 4 < size <= len(data) or self.play_comment(index, kind, data[:size])
        if not self.lent:
            return True
        self.drawn = True
        return self.gdi.play_record(index, record)

    def release_dc(self) -> None:
        """Copy what GDI has drawn to the picture."""
        if self.drawn:
            self.graphics.composite(self.context)
            self.drawn = False

    # EMF+ records

    def play_comment(self, index: int, kind: int, data: bytes) -> bool:
        payload = Payload.from_bytes(data, limits=self.limits)
        for record in payload.records:
            if record_type(record) == RecordType.OBJECT:
                self.objects.add(record)
                continue
            if isinstance(record, UnknownRecord):
                record = interpret_record(record.type, record.flags, record.data, self.limits)
            if accepted(record):
                self.play_emf_plus(index, kind, record)
        if not payload.valid:
            self.omissions.omit(index, kind, "Invalid EMF+ record size; playback stops")
        return payload.valid

    def play_emf_plus(self, index: int, kind: int, record: Record) -> None:
        if isinstance(record, (fixed.Save, fixed.BeginContainer, fixed.BeginContainerNoParams)):
            if self.saved.full:
                raise PlaybackError(f"Record {index}: saved-state limit exceeded")
            if isinstance(record, fixed.Save):
                self.saved.save(record.stack_index, self.state, container=False)
            else:
                self.begin_container(record)
        elif isinstance(record, (fixed.Restore, fixed.EndContainer)):
            container = isinstance(record, fixed.EndContainer)
            self.state = self.saved.restore(record.stack_index, container=container) or self.state
        elif (change := STATE_CHANGES.get(type(record))) is not None:
            self.state = replace(self.state, **change(self, record))
        elif isinstance(record, fixed.GetDC):
            self.lent = True
        elif (record.kind in DRAWING or isinstance(record, MORE_DRAWING)) and (reason := self.draw(record)):
            self.omissions.omit(index, kind, f"EMF+ {record.kind.name}: {reason}")

    def begin_container(self, record: fixed.BeginContainer | fixed.BeginContainerNoParams) -> None:
        coordinates = self.state.coordinates
        if isinstance(record, fixed.BeginContainer):
            inner = coordinates.contain_rectangle(record.destination, record.source, record.unit)
        else:
            inner = coordinates.contain()
        if inner is None:
            self.saved.forget(record.stack_index)
            return
        self.saved.save(record.stack_index, self.state, container=True)
        clipped = self.state.clipped
        self.state = State(inner, clipped=clipped, container_clipped=clipped)

    def draw(self, record: Record) -> str | None:
        """Draw a record, or return why it cannot be drawn exactly yet. One without its objects has no effect."""
        if isinstance(record, fixed.Clear):
            if self.state.clipped:
                return "clipping is not yet supported"
            if not opaque(record.color):
                return "compositing is not yet supported"
            return self.paint(replace(self.stage(), grid=None), [(aliased.clear, record.color)])
        fills = isinstance(record, (*aliased.FILLS, fixed.StrokeFillPath))
        strokes = isinstance(record, (*aliased.STROKES, fixed.StrokeFillPath))
        if not fills and not strokes:
            return "not yet supported"
        path = None
        if hasattr(record, "path") and (path := self.objects.get(record.path, Path)) is None:
            return None
        work = []
        if fills and (brush := self.brush(record)) is not None:
            work.append((partial(aliased.fill, record, path=path), brush))
        if strokes and (pen := self.objects.get(record.pen, Pen)) is not None:
            is_opaque = isinstance(pen.brush, SolidBrush) and opaque(pen.brush.color)
            work.append((partial(aliased.stroke, record, pen, opaque=is_opaque, path=path), pen.brush))
        for _, brush in work:
            if reason := self.unsupported(brush):
                return reason
        return self.paint(self.stage(), [(pixels, brush.color) for pixels, brush in work])

    def brush(self, record: Record) -> Brush | None:
        if getattr(record, "color_brush", False):
            return SolidBrush(record.brush)
        return self.objects.get(record.brush, Brush)

    def stage(self) -> aliased.Stage:
        """Where and how shapes draw in the current state, which ``unsupported`` limits."""
        surface = self.graphics.surface
        left, top, right, bottom = self.rect
        clip = max(left, 0), max(top, 0), min(right, surface.width), min(bottom, surface.height)
        coordinates = self.state.coordinates
        device = coordinates.device
        return aliased.Stage(
            coordinates.matrix, clip, device.dpi_x, grid=grid_of(self.state.smoothing), dpi_y=device.dpi_y
        )

    def paint(self, stage: aliased.Stage, work) -> str | None:
        """Paint (pixels of a stage, colour) pairs, all or none of them."""
        left, top, right, bottom = stage.clip
        if left >= right or top >= bottom:
            return None
        with self.graphics.geometry.activate():
            try:
                painted = [(pixels(stage), color) for pixels, color in work]
            except UnsupportedOperation as error:
                return f"{error} are not yet supported"
            for spans, color in painted:
                self.graphics.paint(spans, color, stage.grid)
        return None

    def unsupported(self, brush: Brush) -> str | None:
        """Why shapes cannot be drawn exactly in this state yet, or None if they can."""
        state = self.state
        if not isinstance(brush, SolidBrush):
            return "only solid brushes are supported yet"
        if state.compositing != CompositingMode.SOURCE_OVER:
            return "compositing is not yet supported"
        # With anti-aliasing, partly covered pixels blend in any colour.
        blends = not opaque(brush.color) or grid_of(state.smoothing) is not None
        if blends and state.quality not in PLAIN_QUALITY:
            return "compositing quality is not yet supported"
        if state.clipped:
            return "clipping is not yet supported"
        return None

    def smoothing(self, record: fixed.SetAntiAliasMode) -> dict:
        old = self.header.version < VERSION_1_1_REVISION
        mode = SmoothingMode.NONE + record.anti_alias if old else record.mode
        return {"smoothing": mode}


def _clip(player: Player, record: Record) -> dict:
    return {"clipped": True}


def _coordinates(change: Callable[[Coordinates, Record], Coordinates]) -> Callable[[Player, Record], dict]:
    return lambda player, record: {"coordinates": change(player.state.coordinates, record)}


# Records that change the state. Others that set a mode matter only to drawing
# that is an omission anyway.
STATE_CHANGES = {
    fixed.SetAntiAliasMode: Player.smoothing,
    fixed.SetCompositingMode: lambda player, record: {"compositing": record.mode},
    fixed.SetCompositingQuality: lambda player, record: {"quality": record.quality},
    fixed.SetPixelOffsetMode: _coordinates(lambda old, record: replace(old, pixel_offset=record.mode)),
    fixed.SetPageTransform: _coordinates(lambda old, record: old.with_page(record.unit, record.scale)),
    fixed.SetWorldTransform: _coordinates(lambda old, record: old.with_world(Matrix(*record.matrix))),
    fixed.ResetWorldTransform: _coordinates(lambda old, record: old.with_world(Matrix())),
    fixed.MultiplyWorldTransform: _coordinates(
        lambda old, record: old.multiply(Matrix(*record.matrix), append=record.append)
    ),
    fixed.TranslateWorldTransform: _coordinates(
        lambda old, record: old.translate(record.dx, record.dy, append=record.append)
    ),
    fixed.ScaleWorldTransform: _coordinates(
        lambda old, record: old.scale_world(record.sx, record.sy, append=record.append)
    ),
    fixed.RotateWorldTransform: _coordinates(lambda old, record: old.rotate(record.angle, append=record.append)),
    fixed.ResetClip: lambda player, record: {"clipped": player.state.container_clipped},
    fixed.SetClipRect: _clip,
    fixed.SetClipPath: _clip,
    fixed.SetClipRegion: _clip,
    fixed.OffsetClip: _clip,
}
# Records beside DRAWING that matter to the picture.
MORE_DRAWING = (
    fixed.StrokeFillPath,
    fixed.MultiFormatSection,
    fixed.MultiFormatEnd,
    system.MultiFormatStart,
    system.SetTSGraphics,
    system.SetTSClip,
)


def play(
    metafile: Metafile,
    graphics: Graphics,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: Rect | None = None,
) -> tuple[Omission, ...]:
    """Draw a metafile as ``Graphics::DrawImage`` does; return diagnostics for unsupported work.

    The picture frame fills ``rect``, in pixels of ``graphics``, which defaults
    to all of it. An omission names the EMF record; that of an EMF+ record is
    the comment that holds it.
    """
    return Player(metafile, graphics, strict=strict, limits=limits, rect=rect).run()
