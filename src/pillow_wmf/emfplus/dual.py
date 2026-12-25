"""The GDI records that GDI+ writes beside its own in a dual file, for programs that know only GDI.

``Fallback`` makes them for one drawing record at a time, from the state and
the objects in force. ``dual`` makes a dual file of one with EMF+ records only.

GDI+ draws the fallback as it draws on any device context, so the calls go to
an ``emf.Recorder``, which writes what GDI does when it records them. A drawing
that this cannot repeat is refused.

The state of that device context is in ``dual_canvas``. What draws on it is in
``dual_fills``, ``dual_strokes``, ``dual_pictures`` and ``dual_text``.
"""

from collections.abc import Iterable
from dataclasses import astuple, replace
from math import ceil, floor

from ..binary import FormatError, Limits
from ..emf import Metafile
from ..emf import RecordType as EmfRecordType
from ..emf.constants import PublicComment, public_comment
from ..emf.fixed import RestoreDC
from ..emf.plus_header import has_fallback
from ..emf.recorder import BLACK_PEN, EMPTY_BOX, Recorder
from ..emf.recorder_bounds import reversed_box, united
from ..emf.records import record_type as emf_record_type
from ..emf.transform import check_device
from ..emf.variable import Comment
from ..gdi import Handle, UnsupportedOperation
from ..mapping import IDENTITY_TRANSFORM, ReferenceDevice
from ..options import check_metafile, check_options
from ..playback import Omission, Omissions
from ..system_fonts import SystemFontCollection
from ..text import FontCollection
from . import aliased, drawing, fixed, system
from .areas import UNLIMITED, Area, Box
from .clipping import Clipping
from .constants import CombineMode, RecordType, RegionNodeType
from .coordinates import Coordinates, Device
from .dual_canvas import WHITE_BRUSH
from .dual_fills import Fills
from .dual_leftovers import CLOSING, Leftovers, closing_transfer
from .dual_lines import Lines
from .dual_meta_regions import MetaRegions
from .dual_metafiles import Drawings, DrawnBitmap, DualMetafile, metafile_rows
from .dual_objects import ObjectPlaces
from .dual_origins import DualFile, Origin
from .dual_pictures import Pictures
from .dual_program import Program
from .dual_refusals import NoRecords
from .dual_text import Texts
from .effects import ColorCurve, ColorLookupTable, Effect, read_effect
from .gdi_records import without_runs
from .graphics import Graphics
from .image_files import recorded_image
from .image_records import ImagePainter
from .images import Bitmap, Image, MetafileImage
from .inks import PatternInk
from .interpreter import interpreted
from .object_table import written
from .outline import bounds
from .pens import Pen
from .penstyle import PenStyle
from .player import Player, comment_data
from .records import Record, UnknownRecord, record_type
from .regions import Region
from .single import EPSILON, IDENTITY, RectF, add, pixels_around
from .state import State
from .stream import Payload
from .table import ObjectTable
from .validation import accepted, file_header
from .writer import DRAWING, Writer

COLOR_CURVE_SIZE = 12
# Of these comments, GDI plays or converts one that GDI+ passes over.
PICTURES = PublicComment.MULTIFORMATS, PublicComment.WINDOWS_METAFILE


class Fallback(Texts, Pictures):
    """Draws EMF+ records on a ``Recorder`` as GDI+ does, keeping its brushes from one to the next.

    ``surface`` is the picture in pixels, for what has no other limits. Without
    ``as_windows``, what GDI+ loses on the way is drawn as its EMF+ record shows it.
    """

    def draw(self, record: Record, state: State, objects: ObjectTable) -> tuple:
        """The GDI records of a drawing record. ``state`` has a clip without the limits of a target."""
        before = len(self.gdi.records)
        draw = self._DRAW.get(type(record))
        if draw is None:
            raise NoRecords(f"EMF+ {record.kind.name}")
        draw(self, record, state, objects)
        return tuple(self.gdi.records[before:])

    def draw_metafile(self, metafile: DualMetafile) -> tuple:
        """The GDI records of a metafile that is drawn as an image."""
        before = len(self.gdi.records)
        if not metafile.shown:
            return ()
        if metafile.emf_plus:
            self.lend()
        self._start()
        if metafile.turned and not metafile.emf_plus:
            self.gdi.save_dc()
            self.gdi.set_icm_mode(1)
            if not self.as_windows or metafile.played():
                self._drawn_bitmap(metafile.drawn())
            self.clipped = None
            self.gdi.restore_dc(-1)
            return tuple(self.gdi.records[before:])
        metafile.record(self.gdi, self._draw_within, self._limit)
        # What EMF+ records draw in it restores the device context for the file around it, too.
        if metafile.emf_plus:
            self.saves -= 1
            self.started = False
        return tuple(self.gdi.records[before:])

    def _draw_within(self, records: Iterable[Record], player: Drawings) -> tuple[int, Handle | None]:
        """Draw the records of a metafile, with the objects that it begins with.

        Tell how many states they leave saved, and the font that is to be deleted after them.
        """
        before = self.pen, self.brush, self.font, self._font, self.left, self._load, self.saves, self.within
        outer_fonts = self._fonts
        outer, self.surface = self.surface, player.surface or self.surface
        self.within = player
        self._made = True  # GDI+ creates a white brush here, too.
        self.pen, self.brush, self.font = own = self.stock(BLACK_PEN), self.stock(WHITE_BRUSH), player.gdi.font
        self.started, self.saves, self._font, self.left = False, 0, None, Leftovers()
        self._load = player.images.pixels  # GDI+ decodes images again to play them.
        self._fonts, played = [], False
        for record in records:
            self.started = player.started
            if isinstance(record, fixed.GetDC):
                if played and self.as_windows:
                    continue  # GDI has had the device context for the last drawing, a metafile, already.
                self.lend()
                player.started = False
                continue
            if self.as_windows:
                self.left = player.leftovers
                self._keep_font(len(player.saved))
            if isinstance(record, (fixed.Restore, fixed.EndContainer)):
                continue
            if isinstance(record, DrawnBitmap):
                self._drawn_bitmap(record)
                player.started, self.clipped, played = self.started, None, False
                continue
            chosen = [player.gdi.selected.get(item.kind, item) for item in own]
            self.pen, self.brush, self.font = (item or start for item, start in zip(chosen, own, strict=True))
            if isinstance(record, drawing.DrawImagePoints) and (effect := player.effect.take(used=record.effect)):
                image = player.objects.get(record.image, Image)
                if isinstance(image, Bitmap):
                    if changed := self.changed_image(record, image, effect, player.state):
                        self.draw_bitmap(*changed, player.state, player.objects)
                    player.started, self.clipped, played = self.started, None, False
                    continue
            self.draw(record, player.state, player.objects)
            played = isinstance(player.objects.get(getattr(record, "image", None), Image), MetafileImage)
            player.started, self.clipped = self.started, None
        self._keep_font(0)
        made, saves = self._font, self.saves
        self.pen, self.brush, self.font, self._font, self.left, self._load, self.saves, self.within = before
        self.surface, self._fonts = outer, outer_fonts
        return saves, made and made[1]

    def _shape(self, record: Record, state: State, objects: ObjectTable) -> None:
        shape, source = aliased.SHAPES[type(record)], record
        if shape.names is not None:
            field, kind = shape.names
            if (source := objects.get(getattr(record, field), kind)) is None:
                return
        figures = shape.figures(source)
        matrix = state.coordinates.matrix
        if shape.fill is not None and (brush := objects.brush(record)) is not None:
            color = self._ink(brush, state)
            if shape.fill is aliased.fill_rectangles:
                self._fill_rectangles(figures, color, state)
            elif shape.fill is aliased.fill_region:
                self._fill_region(figures, color, state)
            elif isinstance(record, drawing.FillEllipse) and min(source.rect[2:]) == 0:
                pass  # GDI+ takes no notice of an ellipse without area.
            elif len(figures.points) > 2 and aliased.drawable(box := bounds(figures.points, matrix)):

                def filled(scale):
                    return [Lines.of(figures, matrix, scale)]

                around = pixels_around(box)
                if isinstance(color, PatternInk):
                    self._paint_shape(color, state, around, figures, matrix)
                else:
                    self._fill(self._shown(color, state, around), state, around, filled)
        if shape.stroke is not None and (pen := objects.get(record.pen, Pen)) is not None:
            ink, style = self._ink(pen.brush, state), PenStyle.of(pen)
            if shape.stroke is aliased.stroke_rectangles:
                for rect in figures:
                    if rect[2] > EPSILON and rect[3] > EPSILON:
                        around = aliased.rectangle(rect)
                        x, y, width, height = bounds(around.points, matrix)
                        end = pixels_around((x - 2, y - 2, width + 4, height + 4))
                        self._stroke(ink, around, style, matrix, state, end=end if self.as_windows else None)
            elif figures.points and aliased.drawable(bounds(figures.points, matrix)):
                self._stroke(ink, figures, style, matrix, state)

    def _image(self, record: Record, state: State, objects: ObjectTable) -> None:
        image = objects.get(record.image, Image)
        if image is None:
            return
        if not isinstance(image, Bitmap):
            player = self.within
            metafile = DualMetafile(
                record, image, state, player.graphics, player.limits, player.gdi, as_windows=self.as_windows
            )
            self.draw_metafile(metafile)
            return
        self._bitmap(record, self._load(image), state, objects)

    _DRAW = {
        fixed.Clear: Fills._clear,
        **dict.fromkeys(aliased.SHAPES, _shape),
        drawing.DrawString: Texts._text,
        drawing.DrawDriverString: Texts._text,
        drawing.DrawImage: _image,
        drawing.DrawImagePoints: _image,
    }


def frame_pixels(frame: Box, pixels: tuple[int, int], millimetres: tuple[int, int]) -> Box:
    """The pixels that a picture frame reaches on a device of that size, as far as its size has 32 bits too."""
    left, top, right, bottom = (
        edge * count / (100 * size) for edge, count, size in zip(frame, pixels * 2, millimetres * 2, strict=True)
    )
    box = floor(left), floor(top), ceil(right) + 1, ceil(bottom) + 1
    return tuple(max(-(2**30), min(side, 2**30 - 1)) for side in box)


def _ordered(rect: RectF) -> RectF:
    x, y, width, height = rect
    if width < 0:
        x, width = add(x, width), -width
    if height < 0:
        y, height = add(y, height), -height
    return x, y, width, height


class _Conversion:
    """One file becoming a dual one."""

    def __init__(
        self,
        metafile: Metafile,
        fonts: FontCollection | None,
        limits: Limits | None,
        as_windows: bool,
        strict: bool,
    ):
        self.strict = strict
        self.lost: list[tuple[Origin, str]] = []  # The drawings without GDI records, and why.
        header = file_header(metafile)
        fonts = SystemFontCollection() if fonts is None else fonts
        if header is None or has_fallback(metafile):
            raise ValueError("Only a file with EMF+ records alone can become a dual one")
        check_device(metafile.header)
        self.source, self.header, self.as_windows = metafile, header, as_windows
        source = metafile.header
        self.recorder = Recorder(
            device=ReferenceDevice(tuple(source.device), tuple(source.millimetres), micrometres=source.micrometres),
            fonts=fonts,
            as_windows=as_windows,
        )
        self.recorder.keeps_font_scales = True  # GDI+ sizes the letters of a metafile by them.
        if reversed_box(source.frame):  # Of a drawing of nothing, which cannot be played. The frame does not matter.
            metafile = replace(metafile, header=replace(source, frame=(0, 0, 1, 1)))
        self.player = Player(metafile, Graphics(1, 1, fonts=fonts, limits=limits), strict=True, limits=limits)
        self.images = ImagePainter(self.player.graphics, recorded_image)
        self.fallback = Fallback(
            self.recorder,
            frame_pixels(source.frame, source.device, source.millimetres),
            self.player.graphics.text,
            self.images.pixels,
            as_windows,
        )
        confined = not as_windows and MetaRegions.among(metafile)
        limits = self.player.limits
        regions = MetaRegions(metafile, self.recorder, limits, IDENTITY_TRANSFORM) if confined else None
        self.program = Program(self.fallback, regions)
        clip = Clipping.within(UNLIMITED, None if as_windows else self.fallback.surface)
        self.player.state = State(Coordinates(device=Device.of(header)), clip=clip)
        self.writer = Writer(dual=True)
        self.places = ObjectPlaces()
        self.effect: system.SerializableObject | None = None  # Until the drawing that it is for.

    def run(self) -> Metafile:
        records, box = self._records()
        for index, record in records:
            self.writer.origin = Origin(index)
            data = comment_data(record)
            if data is not None:
                payload = Payload.from_bytes(data, limits=self.player.limits)
                if not payload.valid:
                    raise FormatError("An EMF+ comment is damaged")
                self.player.lent = False
                for number, item in enumerate(self.player.within_budget(payload.records)):
                    self.writer.origin = Origin(index, number, record_type(item))
                    self._try(item)
                self._write_effect()
            elif self.player.lent and emf_record_type(record) != EmfRecordType.EOF:
                if self.as_windows or not without_runs(record):
                    try:
                        self.writer.gdi(*self.program.copy(index, record))
                    except UnsupportedOperation as error:
                        raise self.writer.origin.error(self.source, str(error)) from error
            elif not self.as_windows and isinstance(record, Comment) and public_comment(record.data) not in PICTURES:
                self.writer.gdi(record)
        if box is not None:
            self.writer.gdi(*self.fallback.finish(box))
        # Without bounds, GDI+ only notices after the last comment that the device context has to be restored.
        # Closing the metafile undoes the saves that the program left.
        saves = len(self.program.saved)
        return self._file(self.fallback.lend() + ((RestoreDC(-saves),) if saves else ()))

    def _records(self) -> tuple[tuple, tuple[int, int, int, int] | None]:
        """The records without the closing ones, each with its number, and the bounds of the drawing if those have them."""
        records = self.source.records
        numbered = tuple(enumerate(records))
        end = max(index for index, record in enumerate(records) if comment_data(record) is not None)
        for start in range(max(end - CLOSING, 0), end):
            if transfer := closing_transfer(records[start:end]):
                box = transfer.x, transfer.y, transfer.width, transfer.height
                return numbered[:start] + numbered[end:], box
        return numbered, None

    def _try(self, record: Record | UnknownRecord) -> None:
        """Play an EMF+ record of one of the comments. One that is refused has no GDI records, if that is allowed."""
        try:
            if self.strict:
                self._play(record)
                return
            with self.fallback.attempt():
                self._play(record)
        except UnsupportedOperation as error:
            origin, reason = self.writer.origin, str(error)
            if self.strict:
                raise origin.error(self.source, reason) from error
            self.lost.append((origin, reason))

    def _play(self, record: Record | UnknownRecord) -> None:
        player, kind = self.player, record_type(record)
        draws = kind in DRAWING or kind == RecordType.STROKEFILLPATH  # Which GDI+ reads and never writes.
        if kind in (RecordType.HEADER, RecordType.ENDOFFILE):
            return
        if kind == RecordType.GETDC:
            self.writer.gdi_before(*self.fallback.lend())
        if player.choosing:  # GDI+ ignores all but the change to GDI.
            player.lent |= kind == RecordType.GETDC
            self.writer.add(record)
            return
        player.lent = False
        if kind != RecordType.DRAWIMAGEPOINTS:
            self._write_effect()
        if kind == RecordType.OBJECT:
            more = player.objects.pending
            player.objects.add(record)
            self.writer.add(self.places.store(record, more=more) if isinstance(record, system.Object) else record)
            return
        read = interpreted(record)
        if isinstance(read, system.SerializableObject):
            self.effect = read
            self._set_effect(read)
            return
        if isinstance(read, UnknownRecord):
            self.writer.add(record)
        else:
            if restores := self.as_windows and isinstance(read, fixed.Restore | fixed.EndContainer) and accepted(read):
                player.play_emf_plus(0, read)
                if deleted := self.fallback.at_depth(len(player.saved)):
                    self.writer.gdi(*deleted)
            *again, changed = self.places.use(read)
            self.writer.add(*again)
            self._write_effect()
            self.writer.add(record if changed is read else changed)
            if restores:
                return
        if not accepted(read):
            player.effect.refused(record)
            if draws:
                raise NoRecords(f"an EMF+ record {kind:#x} that GDI+ refuses")
        elif isinstance(image := self._image(read), MetafileImage):
            player.effect.take(used=False)  # GDI+ draws a metafile without it.
            self._draw_metafile(read, image)
        elif isinstance(read, drawing.DrawImagePoints) and (effect := player.effect.take(used=read.effect)):
            if isinstance(image, Bitmap):
                self._draw_changed(read, image, effect)
        elif draws:
            with player.graphics.geometry.activate():
                self.writer.gdi(*self.fallback.draw(read, player.state, player.objects))
                self._record_clip()
        elif not (isinstance(read, fixed.SetClipRect | fixed.SetClipRegion) and self._clip_reversed(read)):
            player.play_emf_plus(0, read)
            if self.as_windows:
                self.fallback.at_depth(len(player.saved))

    def _clip_reversed(self, record: fixed.SetClipRect | fixed.SetClipRegion) -> bool:
        """Clip to rectangles with negative sizes, if there are any.

        GDI+ clips to nothing then, unless there is a transform. A player that
        makes the picture larger or smaller has one.
        """
        state = self.player.state
        if self.as_windows or state.coordinates.matrix.kind:
            return False
        if isinstance(record, fixed.SetClipRect):
            old = Region.rect(*record.rect)
        elif (old := self.player.objects.get(record.region, Region)) is None:
            return False
        nodes = tuple(
            replace(node, value=_ordered(node.value)) if node.type == RegionNodeType.RECT else node
            for node in old.nodes
        )
        if nodes == old.nodes:
            return False
        if isinstance(record, fixed.SetClipRect):
            clip = state.clip.set_rectangle(nodes[0].value, record.combine, IDENTITY)
        else:
            clip = state.clip.set_region(replace(old, nodes=nodes), record.combine, IDENTITY)
        self.player.state = replace(state, clip=clip)
        return True

    def _image(self, record: Record) -> Image | None:
        if not isinstance(record, drawing.DrawImage | drawing.DrawImagePoints):
            return None
        return self.player.objects.get(record.image, Image)

    def _write_effect(self) -> None:
        if self.effect is not None:
            self.writer.add(self.effect)
            self.effect = None

    def _set_effect(self, record: system.SerializableObject) -> None:
        effect, player = record.effect(), self.player
        if record.guid == ColorLookupTable.guid and len(record.data) == COLOR_CURVE_SIZE:
            # GDI+ writes the parameters of a colour curve as if they were a table, which it cannot play then.
            effect = read_effect(ColorCurve.guid, record.data)
            player.effect.set(effect.guid, effect)
        else:
            player.effect.set(record.guid, effect)

    def _draw_changed(self, record: drawing.DrawImagePoints, image: Bitmap, effect: Effect) -> None:
        """GDI+ makes a new image of the pixels that an effect changes, and draws that as any other."""
        player, state = self.player, self.player.state
        with player.graphics.geometry.activate():
            changed = self.fallback.changed_image(record, image, effect, state)
            if changed is None:
                return
            moved, made = changed
            if self.as_windows:  # It writes that drawing, too, so that a player draws both.
                (named,) = self.places.use(moved)
                slot, objects = self.places.add(written(made, self.header.version, as_windows=True))
                self.places.touch(record.image)
                self.writer.add(*objects, replace(named, image=slot))
            self.writer.gdi(*self.fallback.draw_bitmap(moved, made, state, player.objects))
            self._record_clip()

    def _draw_metafile(self, record: drawing.DrawImage | drawing.DrawImagePoints, image: MetafileImage) -> None:
        player = self.player
        try:
            with self.fallback.attempt():
                metafile = DualMetafile(
                    record, image, player.state, player.graphics, player.limits, as_windows=self.as_windows
                )
                records = self._turned_records(record, image, metafile) or self.fallback.draw_metafile(metafile)
        except UnsupportedOperation:
            if self.as_windows:
                raise
            self.writer.gdi(*self._drawn_records(record, image, self.fallback.surface))
            return
        self.writer.gdi(*records)
        if not metafile.shown:
            return
        matrix = astuple(metafile.matrix)
        if getattr(record, "effect", False):
            matrix = tuple(value + 0.0 for value in matrix)  # GDI+ comes to this one without a negative zero.
        self.writer.add(
            fixed.MultiplyWorldTransform(matrix=matrix, append=False),
            fixed.SetWorldTransform(matrix=astuple(player.state.coordinates.world)),
        )

    def _turned_records(
        self, record: drawing.DrawImage | drawing.DrawImagePoints, image: MetafileImage, metafile: DualMetafile
    ) -> tuple:
        """The pixels of a metafile that GDI+ gives to GDI turned. What GDI draws so isn't what it draws upright.

        There are none for other metafiles, where nothing shows, or if they cannot be drawn here. ``as_windows`` the
        metafile is drawn upright on a bitmap.
        """
        if self.as_windows or not metafile.shown or metafile.emf_plus or metafile.where.world is None:
            return ()
        try:
            return self._drawn_records(record, image, metafile.box)
        except UnsupportedOperation:
            return ()

    def _drawn_records(
        self, record: drawing.DrawImage | drawing.DrawImagePoints, image: MetafileImage, limits: Box
    ) -> tuple:
        """The GDI records of the pixels that a metafile draws within these limits."""
        state = self.player.state
        box = (state.clip.area & Area(self.fallback.surface) & Area(limits)).box
        if box[0] >= box[2] or box[1] >= box[3]:
            return ()
        return self.fallback.draw_rows(metafile_rows(record, image, self.player, box), state, box)

    def _record_clip(self) -> None:
        """Clip to a path, and undo that, which has no effect on what follows."""
        if self.fallback.clipped is None or not self.as_windows:
            return
        path, region = (written(value, self.header.version, as_windows=True) for value in self.fallback.clipped)
        self.fallback.clipped = None
        slot, objects = self.places.add(path, owner="clip path")
        self.writer.add(*objects, fixed.SetClipPath(path=slot, combine=CombineMode.INTERSECT))
        slot, objects = self.places.add(region, once=True)
        self.writer.add(*objects, fixed.SetClipRegion(region=slot, combine=CombineMode.REPLACE))

    def _file(self, rest: tuple) -> Metafile:
        drawn, source = self.recorder.bounds, self.source.header
        drawn = united(*(None if reversed_box(box) else box for box in (source.bounds, drawn))) or EMPTY_BOX
        frame = source.frame
        if reversed_box(frame) and drawn != EMPTY_BOX:  # GDI draws what GDI+ doesn't see.
            frame = self.recorder.frame(drawn)
        made = self.writer.metafile(bounds=drawn, frame=frame)
        first = Comment(Payload((replace(self.header, dual=True),)).to_bytes())
        end = replace(made.records[-1], entries=self.recorder.palette_colors)
        added = sum(len(record.to_bytes()) for record in (*rest, end)) - len(made.records[-1].to_bytes())
        header = replace(
            source,
            bounds=drawn,
            frame=frame,
            size=made.header.size - made.header.record_size + source.record_size + added,
            record_count=made.header.record_count + len(rest),
            handle_count=made.header.handle_count,
            palette_count=len(end.entries),
        )
        return replace(made, header=header, records=(first, *made.records[1:-1], *rest, end), byte_count=header.size)


def dual(
    metafile: Metafile,
    *,
    fonts: FontCollection | None = None,
    limits: Limits | None = None,
    as_windows: bool = False,
    omissions: list[Omission] | None = None,
) -> Metafile:
    """The file with GDI records beside its EMF+ ones, which must be all that it has.

    GDI records that it has outside of a ``GetDC``, which GDI+ never draws, are
    left out. The comments of other programs stay, but not ``as_windows``.

    The GDI records show what the EMF+ ones do. With ``as_windows`` they are
    those that GDI+ makes, which lose some of it: a ``Clear`` is one pixel, for
    example. Text is laid out with ``fonts``, by default those of the system.

    A drawing whose GDI records are not known raises ``UnsupportedOperation``,
    or, if there is a list of ``omissions``, goes into that and gets none. Each
    names the comment in ``metafile`` that has the EMF+ record.
    """
    check_metafile(metafile, Metafile)
    check_options(fonts=fonts, limits=limits, omissions=omissions)
    made = with_origins(metafile, fonts=fonts, limits=limits, as_windows=as_windows, strict=omissions is None)
    if omissions is not None:
        omissions.extend(made.omissions())
    return made.metafile


def with_origins(
    metafile: Metafile,
    *,
    fonts: FontCollection | None = None,
    limits: Limits | None = None,
    as_windows: bool = False,
    strict: bool = True,
) -> DualFile:
    """What ``dual`` makes, with where its records come from. Unless it is ``strict``, drawings can be lost."""
    conversion = _Conversion(metafile, fonts, limits, as_windows, strict)
    made = conversion.run()
    origins = conversion.writer.origins
    origins[0] = (Origin(0),)  # Without its header first, a file is no EMF+ one.
    # The last ones only close the file.
    ending = [(Origin(len(metafile.records) - 1),)] * (len(made.records) - len(origins))
    stop = Omissions(strict=strict)
    metafile.report_stop(stop, len(metafile.records))
    return DualFile(made, metafile, (*origins, *ending), tuple(conversion.lost), stop.result())
