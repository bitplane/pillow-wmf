"""Play an EMF as GDI+ draws it on a bitmap, ``Graphics::DrawImage`` with a metafile.

A file that starts with an EMF+ header plays its EMF+ records, whether or not
it is dual. Its GDI records play only after ``GetDC``, until the next EMF+
comment. Any other file plays its GDI records alone.

Unlike a file played by GDI, the EMF+ in it is never ignored in silence: what
cannot be drawn exactly is an omission, as in ``emf.player``.
"""

from dataclasses import astuple, replace
from functools import partial

from ..binary import FormatError, Limits, ResourceLimitError
from ..budget import hold_memory
from ..emf import RecordType as EmfRecordType
from ..emf.file import Metafile
from ..emf.records import record_type as emf_record_type
from ..gdi import UnsupportedOperation
from ..limits import CHARACTER_BYTES, GLYPH_BYTES, IMAGE_COPIES, IMAGE_PLAYER_BYTES, SLOT_BYTES
from ..playback import Omission, PlaybackError
from . import aliased, drawing, fixed, system
from .antialias import grid_of
from .areas import Area
from .brushes import Brush, SolidBrush
from .compositing import SOURCE_COPY, Compositing
from .constants import CombineMode
from .coordinates import SHIFTED, Coordinates, Device
from .driver_strings import driver_string_layers
from .gdi_records import GdiRecords
from .graphics import Graphics
from .image_records import ImagePainter
from .images import Image, MetafileImage
from .inks import Ink, PatternInk, SolidInk
from .interpreter import STATE_CHANGES, Interpreter, comment_data
from .metafile_images import Steps, play_metafile_image
from .nesting import Nesting, Placement
from .objects import Font, ImageAttributes, StringFormat
from .pens import Pen
from .placement import Rect, emf_plus_transform, gdi_rectangle
from .records import Record
from .saves import SavedStates
from .single import RectF
from .state import State

IN_METAFILE = "in its metafile, "


class Player(Interpreter):
    """One metafile playing on a ``Graphics``."""

    def __init__(
        self,
        metafile: Metafile,
        graphics: Graphics,
        *,
        strict: bool,
        limits: Limits | None,
        rect: Rect | None = None,
        placement: Placement | None = None,
        outer: State | None = None,
        nesting: Nesting | None = None,
    ):
        """``placement`` takes the place of ``rect`` for a metafile in another file, whose state is ``outer``.

        The rectangle for GDI and the clip can differ then.
        """
        outer = outer if outer is not None else State()
        super().__init__(metafile, limits if limits is not None else Limits(), graphics.geometry)
        self.graphics = graphics
        self.nesting = nesting if nesting is not None else Nesting()
        if placement is None:
            rect = rect if rect is not None else (0, 0, graphics.surface.width, graphics.surface.height)
            coordinates = Coordinates()
            if self.header is not None:
                coordinates = Coordinates(container=emf_plus_transform(metafile.header, rect))
            placement = Placement.whole(graphics, rect, coordinates)
        self.clip = placement.clip.area  # Of the GDI records. The state has that of EMF+.
        self.bitmap = placement.bitmap
        self.context = placement.context(graphics)
        world = placement.world
        self.gdi = GdiRecords(
            metafile,
            self.context,
            strict=strict,
            limits=self.limits,
            rect=gdi_rectangle(placement.rect),
            parent=astuple(world) if world is not None else None,
            interpolation=outer.interpolation,
        )
        self.omissions = self.gdi.omissions
        self.images = ImagePainter(graphics)
        self.state = replace(outer, clip=placement.clip)
        if self.header is not None:
            coordinates = replace(placement.coordinates, device=Device.of(self.header))
            self.state = State(coordinates, clip=placement.clip.contain())
        self.saved: SavedStates[State] = SavedStates()
        # Whether a GDI record has played since the last copy. A bitmap is drawn even if it stays empty, unless EMF+
        # records choose when.
        self.drawn = self.lent and self.bitmap is not None
        # A metafile that the record just played draws, which is to play before the next one.
        self.waiting: MetafileImage | None = None

    def run(self) -> tuple[Omission, ...]:
        """Play the file, and in turn the metafiles within it."""
        play_steps(self.steps())
        return self.omissions.result()

    def steps(self) -> Steps[None]:
        if self.clip.empty:
            return
        if self.gdi.begin():
            for index, record in enumerate(self.metafile.records_unless(self.passes_over)):
                if record is None:
                    continue
                data = comment_data(record)
                if data is None:
                    goes_on = self.play_record(index, record)
                else:
                    goes_on = self.header is None or (yield from self.play_comment(index, data))
                if not goes_on:
                    break
            else:
                self.gdi.stopped(len(self.metafile.records))
        self.release_dc()
        self.graphics.release(self.context)

    def passes_over(self, kind: int) -> bool:
        """Whether a record of this type does nothing: one for GDI, while EMF+ records draw."""
        return not self.lent and kind not in (EmfRecordType.COMMENT, EmfRecordType.EOF)

    def play_record(self, index: int, record) -> bool:
        """Play a record for GDI; False where the playback ends."""
        if emf_record_type(record) == EmfRecordType.EOF:
            return False
        if not self.lent:
            return True
        self.drawn = True
        return self.gdi.play_record(index, record)

    def release_dc(self) -> None:
        """Copy what GDI has drawn to the picture."""
        if self.drawn:
            if self.bitmap is not None:
                self.bitmap.draw(self.graphics, self.context, self.state)
            else:
                self.graphics.composite(self.context)
            self.drawn = False

    # EMF+ records

    def play_comment(self, index: int, data: bytes) -> Steps[bool]:
        """Play the records of a comment. Returns False where the playback ends."""
        self.release_dc()
        for record in self.effective(index, data):
            self.play_emf_plus(index, record)
            if self.waiting is not None:
                image, self.waiting = self.waiting, None
                yield self.draw_metafile(index, record, image)
        return self.intact

    def play_emf_plus(self, index: int, record: Record) -> None:
        if isinstance(record, (fixed.Save, fixed.BeginContainer, fixed.BeginContainerNoParams)):
            if isinstance(record, fixed.Save):
                self.save(record.stack_index, container=False)
            else:
                self.begin_container(record)
        elif isinstance(record, (fixed.Restore, fixed.EndContainer)):
            container = isinstance(record, fixed.EndContainer)
            self.state = self.saved.restore(record.stack_index, container=container) or self.state
        elif (change := STATE_CHANGES.get(type(record))) is not None:
            with self.geometry.activate():
                self.state = replace(self.state, **change(self, record))
        elif isinstance(record, system.SerializableObject):
            self.effect.set(record.guid, record.effect())
        elif isinstance(record, fixed.GetDC):
            self.lent = True
        elif isinstance(record, system.MultiFormatStart):
            self.choosing = True
        elif (draw := DRAWINGS.get(type(record))) is not None and (reason := draw(self, record)):
            self.omit(index, record, reason)

    @property
    def clip_bytes(self) -> int:
        """How many bytes the clip takes, with those of the saved states."""
        last = self.saved.last
        return self.state.saved_clips + self.state.clip.beyond(State().clip if last is None else last.clip)

    def save(self, index: int, *, container: bool) -> None:
        clips = self.clip_bytes
        self.geometry.keep(clips, len(self.saved))
        self.saved.save(index, self.state, container=container)
        self.state = replace(self.state, saved_clips=clips)

    def begin_container(self, record: fixed.BeginContainer | fixed.BeginContainerNoParams) -> None:
        coordinates = self.state.coordinates
        if isinstance(record, fixed.BeginContainer):
            inner = coordinates.contain_rectangle(record.destination, record.source, record.unit)
        else:
            inner = coordinates.contain()
        if inner is None:
            self.saved.forget(record.stack_index)
            return
        self.save(record.stack_index, container=True)
        with self.geometry.activate():
            clip = self.state.clip.contain()
        self.state = State(inner, clip=clip, origin=self.state.origin, saved_clips=self.state.saved_clips)

    # Drawing records. They return why one cannot be drawn exactly. One without its objects has no effect.

    def clear(self, record: fixed.Clear) -> str | None:
        stage = replace(self.stage(SolidBrush(record.color)), grid=None)
        return self.paint([(aliased.clear, stage)], SOURCE_COPY)

    def draw_shape(self, record: Record) -> str | None:
        shape, named = aliased.SHAPES[type(record)], None
        if shape.names is not None:
            field, kind = shape.names
            if (named := self.objects.get(getattr(record, field), kind)) is None:
                return None
        work = []
        if shape.fill is not None and (brush := self.brush(record)) is not None:
            work.append((partial(aliased.fill, record, named=named), self.stage(brush)))
        if shape.stroke is not None and (pen := self.objects.get(record.pen, Pen)) is not None:
            work.append((partial(aliased.stroke, record, pen, named=named), self.stage(pen.brush)))
        return self.paint(work, self.state.blend)

    def draw_text(self, record: drawing.DrawDriverString | drawing.DrawString) -> str | None:
        brush, font = self.brush(record), self.objects.get(record.font, Font)
        if brush is None or font is None:
            return None
        compositing = self.state.blend
        mode = self.state.text
        coordinates = self.state.coordinates
        page, _ = coordinates.device.page(coordinates.unit, coordinates.scale)
        with self.geometry.activate():
            engine, stage = self.graphics.text, self.stage(brush)
            how = {"page": page, "copy": compositing.copy}
            try:
                stage.ink.begin(None)  # Here a texture is refused, before anything is painted.
                if isinstance(record, drawing.DrawString):
                    from .strings import string_layers  # Most files have none to lay out.

                    hold_memory(CHARACTER_BYTES * len(record.text))
                    format = self.objects.get(record.format, StringFormat)
                    how["clipped"] = self.area_within
                    layers = string_layers(engine, record, format, font, stage, mode, **how)
                else:
                    hold_memory(GLYPH_BYTES * len(record.glyphs))
                    layers = driver_string_layers(engine, record, font, stage, mode, **how)
            except UnsupportedOperation as error:
                return str(error)
            self.graphics.paint_text(layers, compositing)
        return None

    def draw_image(self, record: Record) -> str | None:
        effect = None
        if isinstance(record, drawing.DrawImagePoints):
            effect = self.effect.take(used=record.effect)
        image = self.objects.get(record.image, Image)
        if image is None:
            return None
        clip = self.state.clip.area
        if clip.empty:
            return None
        if isinstance(image, MetafileImage):
            self.waiting = image
            return None
        return self.images.draw(
            record,
            image,
            self.objects.get(record.attributes, ImageAttributes),
            world_to_device=self.state.coordinates.matrix,
            interpolation=self.state.interpolation,
            pixel_offset=self.state.coordinates.pixel_offset,
            compositing=self.state.blend,
            clip=clip,
            effect=effect,
            grid=self.graphics.image_grid(self.state.smoothing),
        )

    def draw_metafile(self, index: int, record: Record, image: MetafileImage) -> Steps[None]:
        """Play a metafile where an image would go. If anything is missing from it, nothing is drawn.

        A file that lacks an image is incomplete itself, so if this is within another, that one's image goes as well.
        Only the outermost file has to undo it.
        """
        self.graphics.charge_metafile()
        nesting = self.nesting_of(image)
        before = self.graphics.snapshot() if not self.nesting.depth else None
        self.graphics.release(self.context)  # It holds nothing: this record's comment has taken it all.
        try:
            missing = yield from play_metafile_image(
                record,
                image,
                self.graphics,
                limits=self.limits,
                nesting=nesting,
                state=self.state,
            )
        except ResourceLimitError:
            raise
        except (FormatError, PlaybackError) as error:
            reason = f"the metafile in it cannot be played: {error}"
        else:
            if not missing:
                return
            # Of all the metafiles that it is in, the reason names the outermost and the innermost.
            reason = IN_METAFILE + missing[0].reason.rpartition(IN_METAFILE)[2]
        if before is not None:
            self.graphics.restore(before)
        self.omit(index, record, reason)

    def nesting_of(self, image: MetafileImage) -> Nesting:
        """The nesting of a metafile in this one, with what this one keeps until that has played.

        The clips of all files that wait may take what those of saved states may in one. They also keep no more
        decoded images than one file does, as those can be decoded again.
        """
        outer = self.nesting
        handles = SLOT_BYTES * self.metafile.header.handle_count
        kept = outer.kept + IMAGE_PLAYER_BYTES + handles + IMAGE_COPIES * len(image.data)
        if kept > self.graphics.waiting_bytes:
            raise ResourceLimitError("Metafiles nest too deeply for the memory they may take")
        clips = outer.clips + self.clip_bytes + self.context.clip_bytes
        self.geometry.keep(clips)
        pixels = outer.pixels + self.images.trim(self.limits.max_bitmap_pixels - outer.pixels)
        return Nesting(outer.depth + 1, kept, clips, pixels)

    def stage(self, brush: Brush) -> aliased.Stage:
        """Where and how shapes draw with a brush in the current state."""
        coordinates = self.state.coordinates
        device = coordinates.device
        return aliased.Stage(
            coordinates.matrix,
            self.state.clip.area,
            self.ink(brush),
            device.dpi_x,
            grid=grid_of(self.state.smoothing),
            dpi_y=device.dpi_y,
        )

    def area_within(self, rect: RectF) -> Area:
        """The clip, also limited to a rectangle in the record's coordinates."""
        return self.state.clip.set_rectangle(rect, CombineMode.INTERSECT, self.state.coordinates.matrix).area

    def paint(self, work, compositing: Compositing) -> str | None:
        """Paint (pixels of a stage, stage) pairs, all or none of them."""
        left, top, right, bottom = self.state.clip.area.box
        if left >= right or top >= bottom:
            return None
        with self.geometry.activate():
            try:
                painted = [(pixels(stage), stage) for pixels, stage in work]
                for spans, stage in painted:
                    self.graphics.paint(spans, stage.ink, stage.grid, compositing)
            except UnsupportedOperation as error:
                return str(error)
        return None

    def ink(self, brush: Brush) -> Ink:
        if isinstance(brush, SolidBrush):
            return SolidInk(brush.color)
        coordinates = self.state.coordinates
        return PatternInk(
            brush,
            coordinates.matrix,
            self.state.origin,
            centered=coordinates.pixel_offset in SHIFTED,
            dpi=(coordinates.device.dpi_x, coordinates.device.dpi_y),
            load=self.images.pixels,
        )


DRAWINGS = {
    fixed.Clear: Player.clear,
    **dict.fromkeys(aliased.SHAPES, Player.draw_shape),
    drawing.DrawImage: Player.draw_image,
    drawing.DrawImagePoints: Player.draw_image,
    drawing.DrawString: Player.draw_text,
    drawing.DrawDriverString: Player.draw_text,
}


def play_steps(steps: Steps[None]) -> None:
    """Take steps, each of which plays a metafile that the one before has to wait for.

    They can lie thousands deep, where playing each in a call of its own would be too much for Python's stack.
    """
    playing = [steps]
    while playing:
        within = next(playing[-1], None)
        if within is None:
            playing.pop()
        else:
            playing.append(within)


def play(
    metafile: Metafile,
    graphics: Graphics,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: Rect | None = None,
) -> tuple[Omission, ...]:
    """Draw an EMF as ``Graphics::DrawImage`` does; return diagnostics for unsupported work.

    The picture frame fills ``rect``, in pixels of ``graphics``, which defaults
    to all of it. An omission names the EMF record; that of an EMF+ record is
    the comment that holds it.
    """
    if metafile.header.empty:
        return ()
    graphics.extend_limits(metafile.byte_count)
    return Player(metafile, graphics, strict=strict, limits=limits, rect=rect).run()
