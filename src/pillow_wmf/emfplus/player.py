"""Play an EMF as GDI+ draws it on a bitmap, ``Graphics::DrawImage`` with a metafile.

A file that starts with an EMF+ header plays its EMF+ records, whether or not
it is dual. Its GDI records play only after ``GetDC``, until the next EMF+
comment. Any other file plays its GDI records alone.

Unlike a file played by GDI, the EMF+ in it is never ignored in silence: what
cannot be drawn exactly is an omission, as in ``emf.player``.
"""

from collections.abc import Callable
from dataclasses import astuple, dataclass, replace
from functools import partial

from ..binary import FormatError, Limits, ResourceLimitError
from ..emf import RecordType as EmfRecordType
from ..emf.file import Metafile
from ..emf.records import ENVELOPE_SIZE
from ..emf.records import record_type as emf_record_type
from ..gdi import UnsupportedOperation
from ..playback import Omission, PlaybackError, PlaybackLimitError
from ..wmf.file import Metafile as WmfMetafile
from . import aliased, drawing, fixed, system
from .antialias import grid_of
from .areas import EMPTY, Area
from .brushes import Brush, SolidBrush
from .clipping import Clipping
from .compositing import SOURCE_COPY, Compositing
from .constants import CombineMode, CompositingMode, CompositingQuality, InterpolationMode, RecordType, SmoothingMode
from .coordinates import SHIFTED, Coordinates, Device
from .driver_strings import TextMode
from .encodings import ClipRects
from .gdi_records import GdiRecords
from .graphics import Graphics
from .image_effects import WaitingEffect
from .image_records import IMAGES, ImagePainter
from .images import Image, MetafileImage
from .inks import Ink
from .metafile_images import Nesting, Placement, play_metafile_image
from .objects import Font, ImageAttributes, StringFormat
from .paths import Path
from .pens import Pen
from .placement import Rect, emf_plus_transform, frame_world, gdi_rectangle
from .records import Record, UnknownRecord, interpret_record, record_type
from .regions import Region
from .saves import SavedStates
from .single import IDENTITY, Matrix, RectF
from .stream import IDENTIFIER, Payload
from .strings import string_layers
from .table import ObjectTable
from .validation import accepted, file_header
from .writer import DRAWING

VERSION_1_1_REVISION = 0xDBC01002  # Older files store whether to anti-alias, not the mode.
NOTHING = system.SetTSClip(ClipRects.integers(()))  # What GDI+ makes of one with too little data.


def opaque(argb: int) -> bool:
    return argb >> 24 == 255


@dataclass(frozen=True)
class State:
    """What EMF+ records save and restore.

    A container begins with everything at its default but the clip and the
    rendering origin. Images and text are clipped by ``clip.area`` as well: its
    ``box`` and ``runs`` are all that a source of pixels needs.
    """

    coordinates: Coordinates = Coordinates()
    smoothing: int = SmoothingMode.DEFAULT
    interpolation: int = InterpolationMode.BILINEAR
    compositing: int = CompositingMode.SOURCE_OVER
    quality: int = CompositingQuality.DEFAULT
    clip: Clipping = Clipping.within(EMPTY)
    text: TextMode = TextMode()
    origin: tuple[int, int] = (0, 0)  # Of hatches, in pixels of the target.


class Player:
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
        self.limits = limits if limits is not None else Limits()
        self.metafile = metafile
        self.graphics = graphics
        self.nesting = nesting if nesting is not None else Nesting.of(self.limits)
        self.header = file_header(metafile)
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
        gdi_rect = gdi_rectangle(placement.rect)
        parent = astuple(world) if world is not None else None
        left, top, right, bottom = gdi_rect
        # Upright on the target, a file drawn whole or within another one fits its frame onto itself.
        # Less its last pixel, a destination one pixel wide is empty.
        if world is None and self.bitmap is None and right > left and bottom > top:
            gdi_rect, parent = tuple(metafile.header.frame), frame_world(metafile.header, placement.rect)
        self.gdi = GdiRecords(
            metafile,
            self.context,
            strict=strict,
            limits=self.limits,
            rect=gdi_rect,
            parent=parent,
            interpolation=outer.interpolation,
        )
        self.omissions = self.gdi.omissions
        self.objects = ObjectTable(self.limits)
        self.images = ImagePainter(graphics)
        self.effect = WaitingEffect()
        self.state = replace(outer, clip=placement.clip)
        if self.header is not None:
            coordinates = replace(placement.coordinates, device=Device.of(self.header))
            self.state = State(coordinates, clip=placement.clip.contain())
        self.saved: SavedStates[State] = SavedStates(self.limits)
        # Whether GDI records play, and whether one has since the last copy.
        self.lent = self.header is None
        # A bitmap is drawn even if it stays empty, unless EMF+ records choose when.
        self.drawn = self.lent and self.bitmap is not None
        # GDI+ ignores all records after the start of a choice of formats, also those that would choose one.
        self.choosing = False

    def run(self) -> tuple[Omission, ...]:
        if self.clip.empty:
            return ()
        if self.gdi.begin():
            records = enumerate(self.metafile.records)
            if all(self.play_record(index, record) for index, record in records):
                self.gdi.stopped()
        self.release_dc()
        self.graphics.release(self.context)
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
            if self.bitmap is not None:
                self.bitmap.draw(self.graphics, self.context, self.state)
            else:
                self.graphics.composite(self.context)
            self.drawn = False

    # EMF+ records

    def play_comment(self, index: int, kind: int, data: bytes) -> bool:
        payload = Payload.from_bytes(data, limits=self.limits)
        for record in payload.records:
            record_kind = record_type(record)
            if self.choosing:
                # This one counts before it plays.
                self.lent |= record_kind == RecordType.GETDC
                continue
            if record_kind == RecordType.OBJECT:
                self.objects.add(record)
                continue
            read = record
            if isinstance(record, UnknownRecord):
                read = interpret_record(record.type, record.flags, record.data, self.limits)
                if read is None and record_kind == RecordType.SETTSCLIP:
                    read = NOTHING
            if accepted(read):
                self.play_emf_plus(index, kind, read)
            else:
                self.effect.refused(record)
        if not payload.valid:
            self.omissions.omit(index, kind, "Invalid EMF+ record size; playback stops")
        return payload.valid

    def play_emf_plus(self, index: int, kind: int, record: Record) -> None:
        if isinstance(record, (fixed.Save, fixed.BeginContainer, fixed.BeginContainerNoParams)):
            if self.saved.full:
                raise PlaybackLimitError(f"Record {index}: saved-state limit exceeded")
            if isinstance(record, fixed.Save):
                self.saved.save(record.stack_index, self.state, container=False)
            else:
                self.begin_container(record)
        elif isinstance(record, (fixed.Restore, fixed.EndContainer)):
            container = isinstance(record, fixed.EndContainer)
            self.state = self.saved.restore(record.stack_index, container=container) or self.state
        elif (change := STATE_CHANGES.get(type(record))) is not None:
            with self.graphics.geometry.activate():
                self.state = replace(self.state, **change(self, record))
        elif isinstance(record, system.SerializableObject):
            self.effect.set(record.guid, record.effect(self.limits))
        elif isinstance(record, fixed.GetDC):
            self.lent = True
        elif isinstance(record, system.MultiFormatStart):
            self.choosing = True
        elif (record.kind in DRAWING or isinstance(record, fixed.StrokeFillPath)) and (reason := self.draw(record)):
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
        with self.graphics.geometry.activate():
            self.state = State(inner, clip=self.state.clip.contain(), origin=self.state.origin)

    def draw(self, record: Record) -> str | None:
        """Draw a record, or return why it cannot be drawn exactly. One without its objects has no effect."""
        if isinstance(record, fixed.Clear):
            return self.paint(
                replace(self.stage(), grid=None), [(aliased.clear, SolidBrush(record.color))], SOURCE_COPY
            )
        if isinstance(record, (drawing.DrawDriverString, drawing.DrawString)):
            return self.draw_text(record)
        if isinstance(record, IMAGES):
            return self.draw_image(record)
        fills = isinstance(record, (*aliased.FILLS, fixed.StrokeFillPath))
        strokes = isinstance(record, (*aliased.STROKES, fixed.StrokeFillPath))
        path = region = None
        if hasattr(record, "path") and (path := self.objects.get(record.path, Path)) is None:
            return None
        if hasattr(record, "region") and (region := self.objects.get(record.region, Region)) is None:
            return None
        work = []
        if fills and (brush := self.brush(record)) is not None:
            work.append((partial(aliased.fill, record, path=path, region=region), brush))
        if strokes and (pen := self.objects.get(record.pen, Pen)) is not None:
            is_opaque = isinstance(pen.brush, SolidBrush) and opaque(pen.brush.color)
            work.append((partial(aliased.stroke, record, pen, opaque=is_opaque, path=path), pen.brush))
        compositing = Compositing.of(self.state.compositing, self.state.quality)
        return self.paint(self.stage(), work, compositing)

    def draw_text(self, record: drawing.DrawDriverString | drawing.DrawString) -> str | None:
        brush, font = self.brush(record), self.objects.get(record.font, Font)
        if brush is None or font is None:
            return None
        compositing = Compositing.of(self.state.compositing, self.state.quality)
        mode = self.state.text
        coordinates = self.state.coordinates
        page, _ = coordinates.device.page(coordinates.unit, coordinates.scale)
        with self.graphics.geometry.activate():
            engine, stage = self.graphics.text, self.stage()
            solid = isinstance(brush, SolidBrush)
            color, ink = (brush.color, None) if solid else (0, self.ink(brush, stage.matrix))
            how = {"page": page, "copy": compositing.copy, "ink": ink}
            try:
                if ink is not None:
                    ink.begin(None)  # Here a texture is refused, before anything is painted.
                if isinstance(record, drawing.DrawString):
                    format = self.objects.get(record.format, StringFormat)
                    how["clipped"] = self.stage_within
                    layers = string_layers(engine, record, format, font, color, stage, mode, **how)
                else:
                    layers = engine.layers(record, font, color, stage, mode, **how)
            except UnsupportedOperation as error:
                return str(error)
            self.graphics.paint_text(layers, compositing)
        return None

    def brush(self, record: Record) -> Brush | None:
        if getattr(record, "color_brush", False):
            return SolidBrush(record.brush)
        return self.objects.get(record.brush, Brush)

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
            return self.draw_metafile(record, image)
        return self.images.draw(
            record,
            image,
            self.objects.get(record.attributes, ImageAttributes),
            world_to_device=self.state.coordinates.matrix,
            interpolation=self.state.interpolation,
            pixel_offset=self.state.coordinates.pixel_offset,
            compositing=Compositing.of(self.state.compositing, self.state.quality),
            clip=clip,
            effect=effect,
        )

    def draw_metafile(self, record: Record, image: MetafileImage) -> str | None:
        """Play a metafile where an image would go. If anything is missing from it, nothing is drawn."""
        self.graphics.charge_metafile()
        before = self.graphics.snapshot()
        try:
            missing = play_metafile_image(
                record,
                image,
                self.graphics,
                limits=self.limits,
                nesting=self.nesting,
                state=self.state,
            )
        except ResourceLimitError:
            raise
        except (FormatError, PlaybackError) as error:
            missing = f"the metafile in it cannot be played: {error}"
        if not missing:
            return None
        self.graphics.restore(before)
        return missing if isinstance(missing, str) else f"in its metafile, {missing[0].reason}"

    def stage(self) -> aliased.Stage:
        """Where and how shapes draw in the current state."""
        area = self.state.clip.area
        coordinates = self.state.coordinates
        device = coordinates.device
        return aliased.Stage(
            coordinates.matrix,
            area.box,
            device.dpi_x,
            region=None if area.bands is None else area,
            grid=grid_of(self.state.smoothing),
            dpi_y=device.dpi_y,
        )

    def stage_within(self, rect: RectF) -> aliased.Stage:
        """The same with a clip that is also limited to a rectangle in the record's coordinates."""
        clip = self.state.clip.set_rectangle(rect, CombineMode.INTERSECT, self.state.coordinates.matrix)
        area = clip.area
        return replace(self.stage(), clip=area.box, region=None if area.bands is None else area)

    def paint(self, stage: aliased.Stage, work, compositing: Compositing) -> str | None:
        """Paint (pixels of a stage, brush) pairs, all or none of them."""
        left, top, right, bottom = stage.clip
        if left >= right or top >= bottom:
            return None
        with self.graphics.geometry.activate():
            try:
                painted = []
                for pixels, brush in work:
                    if isinstance(brush, SolidBrush):
                        paint = partial(self.graphics.paint, color=brush.color)
                        painted.append((paint, pixels(stage)))
                    else:
                        ink = self.ink(brush, stage.matrix)
                        painted.append((partial(self.graphics.paint_ink, ink=ink), pixels(replace(stage, ink=ink))))
                for paint, spans in painted:
                    paint(spans, grid=stage.grid, compositing=compositing)
            except UnsupportedOperation as error:
                return f"{error} are not yet supported"
        return None

    def ink(self, brush: Brush, matrix: Matrix) -> Ink:
        coordinates = self.state.coordinates
        return Ink(
            brush,
            matrix,
            self.state.origin,
            centered=coordinates.pixel_offset in SHIFTED,
            dpi=(coordinates.device.dpi_x, coordinates.device.dpi_y),
            load=self.images.pixels,
        )

    def smoothing(self, record: fixed.SetAntiAliasMode) -> dict:
        old = self.header.version < VERSION_1_1_REVISION
        mode = SmoothingMode.NONE + record.anti_alias if old else record.mode
        return {"smoothing": mode}

    def clip_rectangle(self, record: fixed.SetClipRect) -> dict:
        state = self.state
        return {"clip": state.clip.set_rectangle(record.rect, record.combine, state.coordinates.matrix)}

    def clip_path(self, record: fixed.SetClipPath) -> dict:
        if (path := self.objects.get(record.path, Path)) is None:
            return {}
        matrix = IDENTITY if record.device_units else self.state.coordinates.matrix
        return {"clip": self.state.clip.set_path(path, record.combine, matrix)}

    def clip_region(self, record: fixed.SetClipRegion) -> dict:
        if (region := self.objects.get(record.region, Region)) is None:
            return {}
        return {"clip": self.state.clip.set_region(region, record.combine, self.state.coordinates.matrix)}

    def terminal_graphics(self, record: system.SetTSGraphics) -> dict:
        """Modes, and a matrix straight to pixels. The palette is for targets that have one.

        GDI+ stores all values without the checks of the records for one mode.
        """
        matrix = Matrix(*record.matrix)
        return {
            "origin": record.origin,
            "interpolation": record.filter_type,
            "coordinates": replace(self.state.coordinates, pixel_offset=record.pixel_offset_mode, direct=matrix),
            "smoothing": record.smoothing_mode,
            "compositing": record.compositing_mode,
            "quality": record.compositing_quality,
            "text": TextMode(record.text_rendering_hint, record.text_contrast),
        }

    def terminal_clip(self, record: system.SetTSClip) -> dict:
        return {"clip": self.state.clip.limit(Area.rectangles(record.rects.rectangles))}

    def offset_clip(self, record: fixed.OffsetClip) -> dict:
        return {"clip": self.state.clip.offset(record.dx, record.dy, self.state.coordinates.matrix)}


def _coordinates(change: Callable[[Coordinates, Record], Coordinates]) -> Callable[[Player, Record], dict]:
    return lambda player, record: {"coordinates": change(player.state.coordinates, record)}


# Records that change the state, besides those that save and restore it.
STATE_CHANGES = {
    fixed.SetAntiAliasMode: Player.smoothing,
    fixed.SetInterpolationMode: lambda player, record: {"interpolation": record.mode},
    fixed.SetRenderingOrigin: lambda player, record: {"origin": (record.x, record.y)},
    fixed.SetCompositingMode: lambda player, record: {"compositing": record.mode},
    fixed.SetCompositingQuality: lambda player, record: {"quality": record.quality},
    fixed.SetPixelOffsetMode: _coordinates(lambda old, record: old.with_pixel_offset(record.mode)),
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
    fixed.ResetClip: lambda player, record: {"clip": player.state.clip.reset()},
    fixed.SetClipRect: Player.clip_rectangle,
    fixed.SetClipPath: Player.clip_path,
    fixed.SetClipRegion: Player.clip_region,
    fixed.OffsetClip: Player.offset_clip,
    fixed.SetTextRenderingHint: lambda player, record: {"text": replace(player.state.text, hint=record.hint)},
    fixed.SetTextContrast: lambda player, record: {"text": player.state.text.with_contrast(record.contrast)},
    system.SetTSGraphics: Player.terminal_graphics,
    system.SetTSClip: Player.terminal_clip,
}


def play(
    metafile: Metafile | WmfMetafile | bytes,
    graphics: Graphics,
    *,
    strict: bool = False,
    limits: Limits | None = None,
    rect: Rect | None = None,
) -> tuple[Omission, ...]:
    """Draw a metafile as ``Graphics::DrawImage`` does; return diagnostics for unsupported work.

    ``metafile`` is an ``emf.Metafile``, a ``wmf.Metafile``, or the bytes of
    either kind of file. A WMF plays as ``play_wmf`` plays it. The picture
    frame fills ``rect``, in pixels of ``graphics``, which defaults to all of
    it. An omission names the EMF record; that of an EMF+ record is the comment
    that holds it.
    """
    from ..emf import loader as emf_loader
    from .wmf_picture import play_wmf

    if isinstance(metafile, bytes) and emf_loader.accepts(metafile[: emf_loader.HEADER_BYTES]):
        metafile = emf_loader.read(metafile, limits)
    elif isinstance(metafile, bytes | WmfMetafile):
        return play_wmf(metafile, graphics, strict=strict, limits=limits, rect=rect)
    if not isinstance(metafile, Metafile):
        raise TypeError(f"Expected an emf.Metafile, a wmf.Metafile or bytes, not {type(metafile).__name__}")
    return Player(metafile, graphics, strict=strict, limits=limits, rect=rect).run()
