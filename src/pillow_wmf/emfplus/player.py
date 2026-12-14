"""Play an EMF as GDI+ draws it on a bitmap, ``Graphics::DrawImage`` with a metafile.

A file that starts with an EMF+ header plays its EMF+ records, whether or not
it is dual. Its GDI records play only after ``GetDC``, until the next EMF+
comment. Any other file plays its GDI records alone.

Unlike a file played by GDI, the EMF+ in it is never ignored in silence: what
cannot be drawn exactly is an omission, as in ``emf.player``.
"""

from dataclasses import dataclass, replace

from ..binary import Limits
from ..emf import RecordType as EmfRecordType
from ..emf.file import Metafile
from ..emf.records import ENVELOPE_SIZE
from ..emf.records import record_type as emf_record_type
from ..playback import Omission, PlaybackError
from ..world import Transform
from . import drawing, fixed, system
from .constants import CompositingMode, PixelOffsetMode, SmoothingMode, UnitType
from .gdi_records import GdiRecords
from .graphics import Graphics
from .placement import Rect, emf_plus_transform, gdi_rectangle
from .records import Record, UnknownRecord, interpret_record
from .stream import IDENTIFIER, Payload
from .validation import accepted, file_header
from .writer import DRAWING

IDENTITY = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
VERSION_1_1_REVISION = 0xDBC01002  # Older files store whether to anti-alias, not the mode.
ALIASED = (SmoothingMode.DEFAULT, SmoothingMode.HIGH_SPEED, SmoothingMode.NONE)
UNSHIFTED = (PixelOffsetMode.DEFAULT, PixelOffsetMode.HIGH_SPEED, PixelOffsetMode.NONE)


def opaque_rgb(argb: int) -> tuple[int, int, int] | None:
    """The colour without its alpha, or None if it is not opaque."""
    return (argb >> 16 & 255, argb >> 8 & 255, argb & 255) if argb >> 24 == 255 else None


@dataclass(frozen=True)
class State:
    """What EMF+ records save and restore. None stands for a transform that playback does not follow yet."""

    smoothing: int = SmoothingMode.DEFAULT
    pixel_offset: int = PixelOffsetMode.DEFAULT
    compositing: int = CompositingMode.SOURCE_OVER
    unit: int = UnitType.DISPLAY
    scale: float = 1.0
    world: Transform | None = IDENTITY
    clipped: bool = False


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
        self.transform = emf_plus_transform(metafile.header, self.rect) if self.header is not None else None
        self.state = State()
        self.saved: list[tuple[int, bool, State]] = []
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
            if isinstance(record, UnknownRecord):
                record = interpret_record(record.type, record.flags, record.data, self.limits)
            if accepted(record):
                self.play_emf_plus(index, kind, record)
        if not payload.valid:
            self.omissions.omit(index, kind, "Invalid EMF+ record size; playback stops")
        return payload.valid

    def play_emf_plus(self, index: int, kind: int, record: Record) -> None:
        if isinstance(record, (fixed.Save, fixed.BeginContainer, fixed.BeginContainerNoParams)):
            if len(self.saved) >= self.limits.max_saved_states:
                raise PlaybackError(f"Record {index}: saved-state limit exceeded")
            container = not isinstance(record, fixed.Save)
            self.saved.append((record.stack_index, container, self.state))
            if container:
                self.state = State(world=None, clipped=self.state.clipped)
        elif isinstance(record, (fixed.Restore, fixed.EndContainer)):
            self.restore(record.stack_index, isinstance(record, fixed.EndContainer))
        elif (change := STATE_CHANGES.get(type(record))) is not None:
            self.state = replace(self.state, **change(self, record))
        elif isinstance(record, fixed.GetDC):
            self.lent = True
        elif isinstance(record, drawing.FillRects) and (reason := self.unsupported_fill(record)) is None:
            color = opaque_rgb(record.brush)
            self.graphics.fill_rectangles(record.rects, color, self.transform, self.rect)
        elif record.kind in DRAWING or isinstance(record, UNSUPPORTED):
            reason = reason if isinstance(record, drawing.FillRects) else "not yet supported"
            self.omissions.omit(index, kind, f"EMF+ {record.kind.name}: {reason}")

    def restore(self, stack_index: int, container: bool) -> None:
        """Back to the state saved last under this index; without one the record has no effect."""
        for position in reversed(range(len(self.saved))):
            if self.saved[position][:2] == (stack_index, container):
                self.state = self.saved[position][2]
                del self.saved[position:]
                return

    def unsupported_fill(self, record: drawing.FillRects) -> str | None:
        """Why a fill cannot be drawn exactly yet, or None if it can."""
        state = self.state
        if not record.color_brush:
            return "brush objects are not yet supported"
        if opaque_rgb(record.brush) is None or state.compositing != CompositingMode.SOURCE_OVER:
            return "compositing is not yet supported"
        if state.clipped:
            return "clipping is not yet supported"
        if state.smoothing not in ALIASED:
            return "anti-aliasing is not yet supported"
        # A display's unit is the pixel, whatever the scale.
        pixels = state.unit == UnitType.DISPLAY and self.header.device_flags & 1
        if not pixels and (state.unit, state.scale) != (UnitType.PIXEL, 1.0):
            return "page units are not yet supported"
        if state.world != IDENTITY or state.pixel_offset not in UNSHIFTED:
            return "transforms are not yet supported"
        return None

    def smoothing(self, record: fixed.SetAntiAliasMode) -> dict:
        old = self.header.version < VERSION_1_1_REVISION
        mode = SmoothingMode.NONE + record.anti_alias if old else record.mode
        return {"smoothing": mode}

    def page_transform(self, record: fixed.SetPageTransform) -> dict:
        valid = UnitType.DISPLAY <= record.unit <= UnitType.MILLIMETER and 1e-9 <= record.scale <= 1e9
        return {"unit": record.unit, "scale": record.scale} if valid else {}


def _clip(player: Player, record: Record) -> dict:
    return {"clipped": True}


def _transform(player: Player, record: Record) -> dict:
    return {"world": None}


# Records that change the state. Others that set a mode matter only to drawing
# that is an omission anyway.
STATE_CHANGES = {
    fixed.SetAntiAliasMode: Player.smoothing,
    fixed.SetPixelOffsetMode: lambda player, record: {"pixel_offset": record.mode},
    fixed.SetCompositingMode: lambda player, record: {"compositing": record.mode},
    fixed.SetPageTransform: Player.page_transform,
    fixed.SetWorldTransform: lambda player, record: {"world": record.matrix},
    fixed.ResetWorldTransform: lambda player, record: {"world": IDENTITY},
    fixed.MultiplyWorldTransform: _transform,
    fixed.TranslateWorldTransform: _transform,
    fixed.ScaleWorldTransform: _transform,
    fixed.RotateWorldTransform: _transform,
    fixed.ResetClip: lambda player, record: {"clipped": False},
    fixed.SetClipRect: _clip,
    fixed.SetClipPath: _clip,
    fixed.SetClipRegion: _clip,
    fixed.OffsetClip: _clip,
}
# Records beside those that draw whose effect would be missing from the picture.
UNSUPPORTED = (
    fixed.MultiFormatSection,
    fixed.MultiFormatEnd,
    fixed.StrokeFillPath,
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
