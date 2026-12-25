"""A meta region of a program as a part of its clip, which the drawings of a dual file can undo."""

from ..binary import Limits
from ..clip import RegionMask
from ..constants import GM_ADVANCED, RGN_AND, RGN_COPY, RGN_DIFF
from ..emf import Metafile, RecordType
from ..emf.recorder import Recorder
from ..emf.recorder_bounds import region_pixels
from ..emf.recorder_regions import UNCLIPPED
from ..emf.records import Record, UnknownRecord, record_type
from ..objects import RegionGeometry
from ..world import Transform
from .gdi_records import GdiRecords

SELECTIONS = RecordType.EXTSELECTCLIPRGN, RecordType.SELECTCLIPPATH


class MetaRegions:
    """Follows the records of a program, to leave its SetMetaRgn out.

    The clip stays as it is then, and what the program selects after that has to end at the region, too.
    """

    def __init__(self, metafile: Metafile, like: Recorder, limits: Limits, fit: Transform):
        """``fit`` goes from the reference device to the pixels of the regions, which are those of ``like``."""
        self.recorder = Recorder(device=like.device, fonts=like.fonts)
        self.player = GdiRecords(metafile, self.recorder, limits=limits, rect=(0, 0, 1, 1))
        self.player.transform.fit = self.player.transform.device = fit
        self.recorder.set_graphics_mode(GM_ADVANCED)
        self.player.set_transform(-1, RecordType.HEADER)
        self.region: RegionMask | None = None
        self.saved: list[RegionMask | None] = []

    @staticmethod
    def among(metafile: Metafile) -> bool:
        return any(record_type(record) == RecordType.SETMETARGN for record in metafile.records)

    def after(self, index: int, record: Record | UnknownRecord) -> tuple[bool, tuple[tuple[int, RegionGeometry], ...]]:
        """Whether the next record stays, and the regions to select after it, each with its mode."""
        kind = record_type(record)
        if kind == RecordType.COMMENT:
            return True, ()
        if kind == RecordType.SETMETARGN and (clip := self._clip()) is not None:
            self.region = clip if self.region is None else clip.intersection(self.region)
        selected = getattr(record, "mode", RGN_COPY) if kind in SELECTIONS else None  # A damaged record has none.
        if selected not in (None, RGN_AND, RGN_COPY) and self._clip() is None:
            self._select(UNCLIPPED)  # Not the reference device: the picture may be larger.
        depth = len(self.player.levels)
        self.player.play_record(index, record)
        self.recorder.records.clear()
        if kind == RecordType.SAVEDC:
            self.saved.append(self.region)
        elif kind == RecordType.RESTOREDC and (left := len(self.player.levels)) < depth:
            self.region = self.saved[left]
            del self.saved[left:]
        if kind == RecordType.SETMETARGN:
            return False, ()
        if self.region is None:
            return True, ()
        if kind == RecordType.OFFSETCLIPRGN:  # The region would move with the clip.
            clip = self._clip()
            return False, () if clip is None else (_selected(RGN_COPY, clip.intersection(self.region)),)
        if selected in (None, RGN_AND, RGN_DIFF):
            return True, ()
        return True, (_selected(RGN_AND, self.region),)

    def _select(self, region: RegionMask) -> None:
        handle = self.recorder.create_region(RegionGeometry(tuple(region.rectangles())))
        self.recorder.ext_select_clip_region(handle, RGN_COPY)
        self.recorder.delete_object(handle)

    def _clip(self) -> RegionMask | None:
        """The pixels of the clip that the program has selected since the last SetMetaRgn, if any."""
        state = self.recorder._state
        return None if state.clip.mask is None else region_pixels(state.clip.mask, state.clip_box)


def _selected(mode: int, region: RegionMask) -> tuple[int, RegionGeometry]:
    return mode, RegionGeometry(tuple(region.rectangles()))
