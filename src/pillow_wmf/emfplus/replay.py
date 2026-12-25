"""Play an EMF+ file into a ``Recorder``: its records, with the objects that they name, in the state they are drawn in.

This is the part of the recorder that takes records instead of calls, so it
uses what the calls are made of. A record stays as it is except for the slots
of its objects and the indexes of saved states, and the GDI records after GetDC
stay as they are. What GDI+ does nothing with is left out and noted.
"""

from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import astuple, replace
from math import isfinite

from ..budget import GeometryBudget, WorkClock, hold_memory
from ..constants import GM_ADVANCED
from ..emf import RecordType as EmfRecordType
from ..emf import bitmaps as gdi_bitmaps
from ..emf import fixed as gdi_fixed
from ..emf.constants import CREATION_TYPES, public_comment
from ..emf.file import Metafile, object_capacity
from ..emf.player import LOST, Playback
from ..emf.recorder import Recorder as GdiRecorder
from ..emf.records import record_type as emf_record_type
from ..emf.transform import natural_size
from ..emf.variable import Comment, ExtSelectClipRgn
from ..gdi import Handle, InvalidOperation, UnsupportedOperation
from ..limits import CHARACTER_BYTES, GLYPH_BYTES, Limits
from ..mapping import IDENTITY_TRANSFORM
from ..playback import Omission, Omissions
from ..wmf import Metafile as WindowsMetafile
from ..wmf import loader as wmf_loader
from . import aliased, drawing, fixed, system
from .constants import VERSION_1, CombineMode, MetafileType, RecordType, SmoothingMode, UnitType
from .coordinates import Device
from .drawn_bounds import image_bounds, shape_bounds, text_bounds
from .effects import EFFECT_CLASSES
from .gdi_records import too_short
from .graphics import Graphics
from .images import Image, MetafileImage
from .interpreter import STATE_CHANGES, Interpreter, comment_data
from .objects import Font, GraphicsObject, ImageAttributes, StringFormat
from .paths import Path
from .pens import Pen
from .placement import Rect, recorded_transform
from .recorder import FARTHEST, KEEP_DESTINATION, SMOOTH, Recorder
from .records import Record, UnknownRecord, record_type
from .regions import Region
from .saves import SavedStates
from .state import State
from .stream import Payload
from .table import ObjectTable
from .validation import NO_OBJECT, file_header
from .wmf_picture import as_enhanced, placeable_bounds

# By which GDI+ undoes what a program left, once each.
UNDOING = (
    gdi_fixed.SetMapMode,
    gdi_fixed.SetViewportOrgEx,
    gdi_fixed.SetWindowOrgEx,
    gdi_fixed.SetROP2,
    ExtSelectClipRgn,
)
# How many records at most make GDI find the bounds, before the last comment of a file of Windows.
CLOSING = 4 + len(UNDOING)
MODES = (
    fixed.SetAntiAliasMode,
    fixed.SetInterpolationMode,
    fixed.SetRenderingOrigin,
    fixed.SetCompositingMode,
    fixed.SetCompositingQuality,
    fixed.SetPixelOffsetMode,
    fixed.SetPageTransform,
    fixed.SetTextRenderingHint,
    fixed.SetTextContrast,
)
# The recorder does not follow the clip. These may name an object, in the field of this name.
CLIPS = {
    fixed.ResetClip: None,
    fixed.SetClipRect: None,
    fixed.SetClipPath: ("path", Path),
    fixed.SetClipRegion: ("region", Region),
    fixed.OffsetClip: None,
    system.SetTSClip: None,
}


def _closes(records: list) -> bool:
    """Whether these GDI records are those of ``CLOSING``, for which a recorder writes its own."""
    match records:
        case [gdi_fixed.SaveDC(), gdi_fixed.SetICMMode(), *undone, gdi_bitmaps.BitBlt(rop=rop), gdi_fixed.RestoreDC()]:
            return rop == KEEP_DESTINATION and all(isinstance(record, UNDOING) for record in undone)
    return False


def _of_another_program(record) -> bool:
    return isinstance(record, Comment) and public_comment(record.data) is None


class _Objects(ObjectTable):
    """The objects of the file. ``changed`` is told when a slot that was used has another one at its next use."""

    def __init__(
        self, limits: Limits, budget: GeometryBudget, changed: Callable[[GraphicsObject, GraphicsObject], None]
    ):
        super().__init__(limits, budget)
        self._changed = changed
        self._used: dict[int, GraphicsObject] = {}

    def get[T: GraphicsObject](self, index: int, kind: type[T]) -> T | None:
        value = super().get(index, kind)
        if value is not None and self._slots.get(index) is value:
            before = self._used.get(index, value)
            self._used[index] = value
            if before is not value:
                self._changed(before, value)
        return value


class Replay(Interpreter):
    """One EMF+ file playing into a recorder of the same resolution."""

    def __init__(self, metafile: Metafile, recorder: Recorder, *, strict: bool, limits: Limits):
        geometry = GeometryBudget.within(limits, *recorder.device.pixels)
        geometry.clock = WorkClock(geometry.bitmap_work)
        for allowance in (geometry, geometry.clock):
            allowance.grow(metafile.byte_count)
        super().__init__(metafile, limits, geometry)
        self.recorder = recorder
        self.omissions = Omissions(strict=strict)
        if recorder._as_windows:
            # A program of Windows changes an object, which keeps its slot. By value it is found again wherever it is.
            self.objects = _Objects(limits, geometry, recorder._table.replace)
        self.saved: SavedStates[int] = SavedStates()  # The tokens of the recorder
        self.written = recorder._writer.written
        self.gdi: Playback | None = None
        self.capacity = 1  # Of the GDI handle table
        self.following: tuple[int, object] | None = None  # The comment after the GDI records
        self.index = 0
        self.ended = False
        self.unplayed = False  # Whether it was said that GDI records are lost: once is enough.

    @property
    def state(self) -> State:
        return self.recorder._state

    def run(self) -> tuple[Omission, ...]:
        try:
            self.play()
        finally:
            self.finish()
        return self.omissions.result()

    def play(self) -> None:
        records = enumerate(self.metafile.records)
        comment = next(records)  # Where the header is.
        while comment is not None:
            index, record = comment
            for read in self.effective(index, comment_data(record)):
                self.play_emf_plus(index, read)
            section = self.section(records)
            if not self.intact or not (self.lend(section) if self.lent else self.pass_over(section)):
                return
            comment = self.following
        if not self.ended:
            self.metafile.report_stop(self.omissions, len(self.metafile.records))

    # The GDI records

    def section(self, records: Iterator[tuple[int, object]]) -> Iterator[tuple[int, object]]:
        """The GDI records up to the next EMF+ ones, without those that close a file."""
        self.following, held = None, deque()
        for index, record in records:
            if emf_record_type(record) == EmfRecordType.EOF:
                self.ended = True
                break
            if comment_data(record) is not None:
                self.following = index, record
                break
            held.append((index, record))
            if len(held) > CLOSING:
                yield held.popleft()
        while held and not _closes([record for _, record in held]):
            yield held.popleft()

    def draws_with_gdi(self) -> bool:
        """Whether GDI records play after a GetDC. This reads the file, which another ``Replay`` is to play then."""
        records = enumerate(self.metafile.records)
        data = comment_data(next(records)[1])
        while data is not None:
            payload = Payload.from_bytes(data, limits=self.limits)
            lent = any([record_type(record) == RecordType.GETDC for record in self.within_budget(payload.records)])
            played = [record for _, record in self.section(records) if not _of_another_program(record)]
            if not payload.valid:
                return False
            if lent and played:
                return True
            data = comment_data(self.following[1]) if self.following else None
        return False

    def lend(self, section: Iterator[tuple[int, object]]) -> bool:
        """Keep the GDI records after GetDC. False where the playback ends.

        They are played too, but only for the bounds and for the state that the recorder's own DC is left in.
        """
        self.recorder._begin_gdi()
        if self.gdi is None:
            self.gdi = self.gdi_playback(self.recorder._gdi)
        kept = []
        try:
            for index, record in section:
                kind = emf_record_type(record)
                if kind in CREATION_TYPES and object_capacity([record]) > self.metafile.header.handle_count:
                    self.omissions.note(index, kind, LOST + "an object that has no place in the table of the file")
                    continue
                kept.append(record)
                if not too_short(record) and not self.gdi.play_record(index, record):
                    self.omissions.note(index, kind, LOST + "what follows a record that ends the playback")
                    return False
        finally:
            self.recorder._end_gdi(kept)
            self.capacity = max(self.capacity, object_capacity(kept))
        return True

    def finish(self) -> None:
        """Go on with the handle table of the file, for GDI calls of the program after it."""
        if self.gdi is None:
            return
        slots = {handle.serial: slot for slot, handle in enumerate(self.gdi.slots) if isinstance(handle, Handle)}
        self.recorder._gdi.follow_table(slots, self.capacity)
        for omission in self.gdi.omissions.result():
            if not omission.reason.startswith(LOST):  # The records are all kept.
                self.unmeasured(omission.record_index, omission.function, omission.reason)

    def unmeasured(self, index: int, kind: int, reason: str) -> None:
        """Say that the bounds do without a record, if the frame of the file depends on them."""
        if self.recorder._frame is None:
            self.omissions.note(index, kind, f"The frame is made without this record: {reason}")

    def gdi_playback(self, dc: GdiRecorder) -> Playback:
        """The player of the GDI records, whose state lasts from one GetDC to the next."""
        dc.extend_limits(self.metafile.byte_count)
        playback = Playback(self.metafile, dc, strict=False, limits=self.limits)
        # GDI+ sets a DC up before it plays, so the records need nothing for that. Their pixels are those of the device.
        playback.transform.fit = playback.transform.device = IDENTITY_TRANSFORM
        dc.set_graphics_mode(GM_ADVANCED)
        return playback

    def pass_over(self, section: Iterator[tuple[int, object]]) -> bool:
        """Keep the comments of other programs among the GDI records that GDI+ doesn't play."""
        for index, record in section:
            if isinstance(record, gdi_fixed.RestoreDC) and self.ended:
                continue  # Closing the DC undoes the saves it still holds.
            if _of_another_program(record):
                self.recorder._writer.gdi(record)
            elif not self.unplayed:
                self.unplayed = True
                what = "the GDI records beside those of EMF+" if self.header.dual else "GDI records without a GetDC"
                self.omissions.note(index, emf_record_type(record), LOST + what)
        return True

    # The EMF+ records

    def lose(self, index: int, what: str) -> None:
        self.omissions.note(index, EmfRecordType.COMMENT, LOST + what)

    def ignored(self, index: int, record: Record | UnknownRecord) -> None:
        if self.choosing:
            return  # Said at the start of the choice.
        kind = record_type(record)
        if kind in RecordType:
            self.lose(index, f"EMF+ {RecordType(kind).name} record that GDI+ refuses")
        else:
            self.recorder._writer.add(record)

    def play_emf_plus(self, index: int, record: Record) -> None:
        self.index = index
        with self.geometry.activate():
            try:
                lost = self.record(record)
            except (UnsupportedOperation, InvalidOperation) as error:
                self.omit(index, record, str(error))
            else:
                if lost is not None:
                    self.lose(index, f"EMF+ {record.kind.name} record{lost}")
        # What is stored again and again, because the slots are taken in between, can be far more than the file.
        self.geometry.hold(self.recorder._writer.written - self.written)

    def record(self, record: Record) -> str | None:
        """Record it again. Returns what to say of it if it does nothing and is left out."""
        recorder, kind = self.recorder, type(record)
        if kind in RECORDINGS:
            return RECORDINGS[kind](self, record)
        if kind in CLIPS:
            return self.clip(record)
        if kind in STATE_CHANGES:
            self.change(record)
        elif isinstance(record, system.SerializableObject):
            self.effect.set(record.guid, record.effect())
            if record.guid not in EFFECT_CLASSES:
                return " of an unknown effect"
        elif isinstance(record, fixed.GetDC):
            self.lent = True
        elif isinstance(record, system.MultiFormatStart):
            self.choosing = True
            return " and all after it, which GDI+ does not play"
        elif isinstance(record, system.Comment):
            recorder._writer.add(record)
        elif not isinstance(record, system.Header | fixed.EndOfFile):
            return ""
        return None

    # The state

    def change(self, record: Record) -> None:
        if isinstance(record, fixed.SetAntiAliasMode):
            record = self.smoothing_record(record)
        before = self.state
        after = replace(before, **STATE_CHANGES[type(record)](self, record))
        if isinstance(record, MODES) and after == before:
            return
        if after.coordinates is before.coordinates and type(record) in TRANSFORMS:
            return  # GDI+ refuses the transform.
        self.recorder._change(after, record)

    def smoothing_record(self, record: fixed.SetAntiAliasMode) -> fixed.SetAntiAliasMode:
        """The record with both of its fields, as each version of GDI+ reads another one."""
        mode = self.smoothing(record)["smoothing"]
        if self.recorder.version == VERSION_1 and mode == SmoothingMode.ANTI_ALIAS_8X8:
            raise UnsupportedOperation("version 1.0 has only one kind of anti-aliasing")
        return replace(record, anti_alias=mode in SMOOTH, mode=mode)

    def clip(self, record: Record) -> str | None:
        objects = {}
        if (named := CLIPS[type(record)]) is not None:
            field, kind = named
            if (value := self.objects.get(getattr(record, field), kind)) is None:
                return MISSING
            objects[field] = value
        self.recorder._change(self.state, record, **objects)
        return None

    def save(self, record: fixed.Save | fixed.BeginContainer | fixed.BeginContainerNoParams) -> None:
        inside = self.state
        container, before = not isinstance(record, fixed.Save), inside.coordinates
        if container:
            if isinstance(record, fixed.BeginContainer):
                coordinates = before.contain_rectangle(record.destination, record.source, record.unit)
            else:
                coordinates = before.contain()
            if coordinates is None:
                self.saved.forget(record.stack_index)
                return
            inside = State(coordinates, origin=inside.origin)
        self.geometry.keep(0, len(self.saved))
        level = replace(record, stack_index=len(self.recorder._saved))
        token = self.recorder._save(level, inside, container=container)
        self.saved.save(record.stack_index, token, container=container)

    def restore(self, record: fixed.Restore | fixed.EndContainer) -> None:
        token = self.saved.restore(record.stack_index, container=isinstance(record, fixed.EndContainer))
        if token is not None:
            self.recorder._restore(token, type(record))

    # Drawing

    def draw(self, record: Record, box, **objects) -> None:
        """Whatever a file draws is within reach, or at least the bounds can go no farther."""
        if box is not None and any(isinstance(value, float) for value in box):
            x, y, width, height = box
            edges = x, y, x + width, y + height
            if all(map(isfinite, edges)):
                left, top, right, bottom = (min(max(edge, -float(FARTHEST)), float(FARTHEST)) for edge in edges)
                box = (left, top, right - left, bottom - top) if edges != (left, top, right, bottom) else box
            else:
                box = None
        self.recorder._draw(record, box, **objects)

    def clear(self, record: fixed.Clear) -> None:
        self.recorder.clear(record.color)

    def draw_shape(self, record: Record) -> str | None:
        shape, objects = aliased.SHAPES[type(record)], {}
        if shape.names is not None:
            field, kind = shape.names
            if (named := self.objects.get(getattr(record, field), kind)) is None:
                return MISSING
            objects[field] = named
        brush = self.brush(record) if shape.fill is not None else None
        pen = self.objects.get(record.pen, Pen) if shape.stroke is not None else None
        if brush is None and pen is None:
            return MISSING
        parts = [record]
        if isinstance(record, fixed.StrokeFillPath):  # GDI+ reads this record and never writes it.
            parts = [fixed.FillPath(0, path=0)] * (brush is not None) + [fixed.DrawPath(0, path=0)] * (pen is not None)
        for part in parts:
            if isinstance(part, fixed.FillRegion):
                self.recorder._fill_region(part, brush, named)
                continue
            tool = {"pen": pen} if hasattr(part, "pen") else {"brush": brush}
            box = shape_bounds(part, objects.get("path"), tool.get("pen"), self.state.coordinates)
            self.draw(part, box, **tool, **objects)
        return None

    def draw_image(self, record: drawing.DrawImage | drawing.DrawImagePoints) -> str | None:
        effect = None
        if isinstance(record, drawing.DrawImagePoints):
            effect = self.effect.take(used=record.effect)
            record = replace(record, effect=False)
        if (image := self.objects.get(record.image, Image)) is None:
            return MISSING
        if effect is not None and self.recorder.version == VERSION_1:
            raise UnsupportedOperation("version 1.0 has no effects")
        attributes = self.objects.get(record.attributes, ImageAttributes)
        box = image_bounds(record, self.state.coordinates)
        self.draw(replace(record, attributes=NO_OBJECT), box, image=image, attributes=attributes, effect=effect)
        return None

    def draw_text(self, record: drawing.DrawDriverString | drawing.DrawString) -> str | None:
        font, brush, format = self.objects.get(record.font, Font), self.brush(record), None
        if brush is None or font is None:
            return MISSING
        if isinstance(record, drawing.DrawString):
            hold_memory(CHARACTER_BYTES * len(record.text))
            format = self.objects.get(record.format, StringFormat)
            record = replace(record, format=NO_OBJECT)
        else:
            hold_memory(GLYPH_BYTES * len(record.glyphs))
        try:
            box, unknown = text_bounds(self.recorder.text, record, font, format, self.state), None
        except UnsupportedOperation as error:  # As for a font that is not there. The file wants no more than the name.
            box, unknown = None, error
        self.draw(record, box, font=font, brush=brush, format=format)
        if unknown is not None:
            self.unmeasured(self.index, EmfRecordType.COMMENT, str(unknown))
        return None


class Placed(Replay):
    """An EMF+ file whose GDI records don't play, as a part of a recording that goes on in its state."""

    def __init__(self, metafile: Metafile, recorder: Recorder, *, rect: Rect, strict: bool, limits: Limits):
        super().__init__(metafile, recorder, strict=strict, limits=limits)
        self.rect = rect

    def run(self) -> tuple[Omission, ...]:
        with _begun(self.recorder) as recorder:
            recorder.set_clip_rect(corner_and_size(self.rect), CombineMode.INTERSECT)
            recorder.set_world_transform(astuple(recorded_transform(self.metafile.header, self.rect)))
            recorder.begin_container()
            return super().run()

    def lend(self, section: Iterator[tuple[int, object]]) -> bool:
        self.recorder._writer.get_dc(*(record for _, record in section))  # Only comments of other programs.
        return True


MISSING = " whose object is missing"
FINE_PAGE = 256  # Units to a pixel.
TRANSFORMS = {
    fixed.SetWorldTransform,
    fixed.ResetWorldTransform,
    fixed.MultiplyWorldTransform,
    fixed.TranslateWorldTransform,
    fixed.ScaleWorldTransform,
    fixed.RotateWorldTransform,
}
RECORDINGS = {
    fixed.Clear: Replay.clear,
    **dict.fromkeys(aliased.SHAPES, Replay.draw_shape),
    drawing.DrawImage: Replay.draw_image,
    drawing.DrawImagePoints: Replay.draw_image,
    drawing.DrawString: Replay.draw_text,
    drawing.DrawDriverString: Replay.draw_text,
    **dict.fromkeys((fixed.Save, fixed.BeginContainer, fixed.BeginContainerNoParams), Replay.save),
    **dict.fromkeys((fixed.Restore, fixed.EndContainer), Replay.restore),
}


@contextmanager
def _begun(recorder: Recorder) -> Iterator[Recorder]:
    """The recorder with pixels as coordinates, those of a container if it is in one, and afterwards as it was."""
    token = recorder.save()
    try:
        recorder.reset_world_transform()
        recorder.set_page_unit(UnitType.PIXEL)
        recorder.set_page_scale(1.0)
        recorder.set_rendering_origin(0, 0)
        yield recorder
    finally:
        recorder.restore(token)


def _draw_whole(recorder: Recorder, image: MetafileImage, place: Rect | tuple[float, float]) -> None:
    """Draw a metafile as an image in pixels of the device, whatever the state of the recorder is.

    GDI+ leaves a unit of the page off an image with EMF+ records. In pixels
    that would grow with the picture, so the page is finer for those.
    """
    fine = image.metafile_type in (MetafileType.EMF_PLUS_ONLY, MetafileType.EMF_PLUS_DUAL)
    if recorder._writer.empty and recorder._state.coordinates.device.display and not fine:
        recorder.draw_image(image, place)
        return
    with _begun(recorder):
        recorder.begin_container()
        recorder.set_page_unit(UnitType.PIXEL)
        if fine:
            recorder.set_page_scale(1 / FINE_PAGE)
            place = tuple(value * FINE_PAGE for value in place)
        recorder.draw_image(image, place)


def _empty(rect: Rect | None) -> bool:
    """Whether nothing is drawn in this rectangle: a turned one is no mirror."""
    return rect is not None and not (rect[0] < rect[2] and rect[1] < rect[3])


def corner_and_size(rect: Rect) -> Rect:
    left, top, right, bottom = rect
    return left, top, right - left, bottom - top


def play(
    metafile: Metafile,
    recorder: Recorder,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: Rect | None = None,
) -> tuple[Omission, ...]:
    """Record an EMF again; return what is lost.

    The records of an EMF+ file for the resolution of the recorder go into its
    file: as they are if that is new and there is no ``rect``, or else in a
    container. Any other EMF is drawn as an image, which GDI+ places with other
    roundings than a file that it plays. So is a file for a container that has
    GDI records after GetDC, as those go by the state of a DC of their own.
    """
    recorder._ready()
    if metafile.header.empty or _empty(rect):
        return ()
    header = file_header(metafile)
    limits = limits if limits is not None else recorder.limits
    kept = header is not None and Device.of(header) == recorder._state.coordinates.device
    if kept and rect is None and recorder._writer.empty:
        return Replay(metafile, recorder, strict=strict, limits=limits).run()
    rect = rect or (0, 0, *natural_size(metafile.header))
    if kept and not Replay(metafile, recorder, strict=strict, limits=limits).draws_with_gdi():
        return Placed(metafile, recorder, rect=rect, strict=strict, limits=limits).run()
    kind = MetafileType.EMF
    if header is not None:
        kind = MetafileType.EMF_PLUS_DUAL if header.dual else MetafileType.EMF_PLUS_ONLY
    _draw_whole(recorder, MetafileImage(kind, metafile.to_bytes()), corner_and_size(rect))
    return ()


def play_wmf(
    data: bytes | WindowsMetafile,
    recorder: Recorder,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: Rect | None = None,
    map_mode: int | None = None,
) -> tuple[Omission, ...]:
    """Draw a WMF as an image: itself if it is placeable, or else the EMF that GDI+ makes of it to draw it."""
    limits = limits if limits is not None else recorder.limits
    data = data.to_bytes() if isinstance(data, WindowsMetafile) else data
    metafile = wmf_loader.read(data, limits)
    if placeable_bounds(data) is not None:
        if _empty(rect):
            return ()
        place = (0, 0) if rect is None else corner_and_size(rect)
        _draw_whole(recorder, MetafileImage.from_placeable(data), place)
        return ()
    graphics = Graphics(1, 1, fonts=recorder.fonts)  # Only its fonts count.
    picture, omissions = as_enhanced(data, metafile, graphics, limits, strict, map_mode)
    return omissions + play(picture, recorder, strict=strict, limits=limits, rect=rect)
