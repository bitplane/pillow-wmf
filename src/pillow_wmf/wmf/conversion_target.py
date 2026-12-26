"""The DC that an EMF plays into to become a WMF."""

from ..budget import GeometryBudget
from ..constants import GM_ADVANCED
from ..limits import DEFAULT_LIMITS
from ..mapping import Mapping
from ..surface import Surface
from ..transfer import TRANSFER_CALLS
from . import fixed
from .bindings import RECORDS
from .conversion_bitmaps import Transfers
from .conversion_clip import ROWS, FineClips, RaggedClip
from .conversion_objects import Slots
from .conversion_text import Texts
from .conversion_units import Units
from .target_figures import Figures
from .target_regions import Regions

KEPT_STATE = frozenset(
    (
        "set_background_mode",
        "set_polygon_fill_mode",
        "set_rop2",
        "set_stretch_mode",
        "set_text_alignment",
        "set_text_color",
        "set_background_color",
        "set_mapper_flags",
        "set_text_character_extra",
    )
)


class Target(Figures, Regions):
    """The DC that the EMF plays into. It follows the DC's state, and drawing writes records.

    The classes for objects, for figures and for the clip and regions are in the modules ``target_...``.
    """

    def __init__(self, mode, device, header, *, fonts, limits, fineness, origin=(0, 0)):
        limits = DEFAULT_LIMITS if limits is None else limits
        self._start(
            Surface(1, 1, (255, 255, 255)),
            limits,
            GeometryBudget.within(limits, *device.pixels),
            fonts,
            False,
        )
        self.units = Units(mode, device, header, fineness=fineness, origin=origin)
        self._reset_clips = {}  # Those that took the place of a clip, but have none, by their identity.
        self.lose = None  # Set by the player.
        self.lost = None  # The error for the first thing that it was told.
        self.too_far = False  # Some number was too large for a WMF.
        self._page_box = None  # The pixels of the picture.
        self.ground = None  # What it shows so far.
        # The number of the record that is played: of all, with those of metafiles within the EMF, and in its own one.
        self.place = -1, -1
        self._state.mapping = Mapping.pixels(
            device=self.units.screen, graphics_mode=GM_ADVANCED, surface_width=self.units.screen.pixels[0]
        )
        self.records = []
        # The clip of many rectangles that the records have now, if any, and the width of the pen, after saved ones.
        self._levels = [(None, 0)]
        self.slots = Slots(self.write)
        self.transfers = Transfers(self)
        self.texts = Texts(self)
        self._stock = {}
        self._pen = None  # The handle of the pen that is selected.
        self._penless = False  # The WMF has no pen selected, whatever that of the EMF is.
        self._far_path = False  # Curves in the path have points that GDI has no numbers for.
        self._own_objects = False  # The WMF has others selected than the EMF.
        self._brush = None  # Likewise, but None for a stock brush, which has no pattern.
        self._font = None
        self._makers = {}  # What gives the record for the pen of a handle under the transform of the moment.
        self._pens = {}  # The arguments that they were made of.
        self._fonts = {}  # The fonts of handles in logical units.
        self._first = {}  # The records that they were made with.
        self._shown = {}  # The records of the pen and the font that the WMF has selected.
        self._drawing = None  # The name of the call.
        self._flat = False  # The figure is a line.
        self.fine_clips = FineClips(self) if fineness >= 2 * ROWS else None
        self._clip_edges = {}, {}  # Where the edges of clips are in 28.4, by the pixels they became.
        self._outlined = False  # The WMF can't have the pen that the last record needs, so it takes its outlines.
        self.position = None  # The current position that the records so far give the WMF.

    def show_page(self, header):
        """The clip box that a picture of the frame has as it starts. It is None for an empty one."""
        self._page_box = self.units.page_box(header)
        return self.get_clip_box()

    def _prepare_effect(self, call):
        if call.name in TRANSFER_CALLS:
            return None
        return super()._prepare_effect(call)

    def _apply_state_call(self, call, prepared, result):
        super()._apply_state_call(call, prepared, result)
        if call.name in KEPT_STATE and call.name != "set_text_character_extra":
            record = RECORDS[call.name]
            value, *_ = call.kwargs.values()
            size = 0xFFFFFFFF if call.name in ("set_text_color", "set_background_color", "set_mapper_flags") else 0xFFFF
            self.write(record(value & size))

    def whole_records(self):
        """The records with the rectangles of all clips."""
        for record in self.records:
            if isinstance(record, RaggedClip):
                yield from record.records()
            else:
                yield record

    # Saved DCs

    def _capture_saved_state(self):
        return super()._capture_saved_state(), self._pen, self._brush, self._font, self._shown, self.position

    def _restore_saved_state(self, state):
        state, self._pen, self._brush, self._font, self._shown, self.position = state
        super()._restore_saved_state(state)

    @property
    def clip_bytes(self):
        return 0

    def end_nested(self, handles):
        for handle in handles:
            self._forget(handle)

    def _apply_save_dc(self, call, prepared, result):
        self.write(fixed.SaveDC())

    def _apply_restore_dc(self, call, prepared, result):
        level = call.kwargs["saved_dc"]
        # From the last one, as the DC of whoever plays the WMF can have saved states already.
        level -= len(self._saved) + 1 if level > 0 else 0
        self.write(fixed.RestoreDC(level))

    # Bitmaps

    def _apply_transfer(self, call, prepared, result):
        self.transfers.write(call)

    def _apply_gradient_fill(self, call, prepared, result):
        self.transfers.write_gradient(call)

    # Text

    def _prepare_ext_text_out(self, a):
        return super()._prepare_ext_text_out(a) if self._state.recording_path else None

    def _apply_ext_text_out(self, call, prepared, result):
        a = call.kwargs
        if self._state.recording_path and a["text"]:
            self._text_to_path(*prepared, a["options"])
        else:
            self.texts.write(a)

    _apply_text_out = _apply_ext_text_out
