"""The records of an EMF that are played in another way for a WMF than for a picture."""

from dataclasses import replace

from ..binary import FormatError
from ..emf import variable as emf_variable
from ..emf.objects import region_rectangles
from ..emf.player import EmbeddedPlayback, Playback, culling_box, record_type
from ..emf.validation import accepted
from ..numeric import float32
from .conversion_ground import EnhancedGround
from .conversion_units import device_scales


class _Records:
    """Plays the records that a WMF needs in another way than a picture does."""

    playing = None

    def __init__(self, *args, **options):
        super().__init__(*args, **options)

    def omit(self, reason):
        self.omissions.note(*self.playing, reason)
        # Raising it here would fail the drawing call.
        self.backend.lost = self.backend.lost or self.omissions.error(*self.playing, reason)

    def nested(self, metafile, backend, **options):
        return EmbeddedConverter(metafile, backend, **options)

    def play_record(self, index, record):
        self.playing = index, record_type(record)
        self.backend.place = self.backend.place[0] + 1, index
        self.backend.record = record
        if isinstance(record, emf_variable.ExtSelectClipRgn) and accepted(record, self.transform.page.mode):
            self._note_edges(record)
        return super().play_record(index, record)

    def _note_edges(self, record):
        across, skewed, turned, down, x, y = self.transform.fit
        if record.region and self.backend.units.fineness > 1 and not (skewed or turned):
            try:
                rectangles = region_rectangles(record.region, transformed=True)
            except FormatError:
                return
            corners = (corner for box in rectangles for corner in (box[:2], box[2:]))
            self.backend.note_clip_edges(
                [(round(16 * (h * across + x)), round(16 * (v * down + y))) for h, v in corners]
            )


class Converter(_Records, Playback):
    """The EMF's player, which writes objects when the file makes them.

    Windows also writes records that it leaves out of a picture for their bounds.
    """

    def __init__(self, metafile, target, *, strict, limits=None):
        header = metafile.header
        left, top, right, bottom = header.frame
        upright = min(left, right), min(top, bottom), max(left, right), max(top, bottom)
        super().__init__(replace(metafile, header=replace(header, frame=upright)), target, strict=strict, limits=limits)
        scales = [float32(scale) for scale in device_scales(header.device, header.millimetres, target.units.screen)]
        # The frame keeps its place on the device, in the size it has in millimetres.
        self.transform.fit = self.transform.device = (
            scales[0],
            0.0,
            0.0,
            scales[1],
            *(float(-start) for start in target.units.origin),
        )
        target.lose = self.omit

    def begin(self):
        self.playing = -1, 1
        self.set_transform(-1, 1)
        target = self.backend
        target.start_position()
        if (box := target.show_page(self.metafile.header)) is not None:
            self.cull = culling_box(box, self.metafile.header)
            target.ground = EnhancedGround(self.metafile, self.transform.fit, target._bounds, target)
        return True


class EmbeddedConverter(_Records, EmbeddedPlayback):
    """A metafile in a comment of the EMF."""

    def begin(self):
        super().begin()
        self.cull = None
        return True

    def steps(self):
        yield from super().steps()
        self.backend.end_nested(self.slots)
