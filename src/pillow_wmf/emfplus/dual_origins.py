"""Which records of a file those of a dual one come from, so that a caller can find what is reported about them."""

from bisect import bisect_left
from dataclasses import replace
from typing import NamedTuple

from ..emf import Metafile
from ..emf.records import record_type
from ..gdi import UnsupportedOperation
from ..playback import Omission, Omissions
from .constants import RecordType
from .player import comment_data


class Origin(NamedTuple):
    """A record of the file that a dual one is made from."""

    index: int
    item: int = -1  # Which EMF+ record of a comment it is, if it is one.
    kind: int | None = None

    def omission(self, metafile: Metafile, reason: str) -> Omission:
        if self.kind is not None:
            name = RecordType(self.kind).name if self.kind in RecordType else f"{self.kind:#x}"
            reason = f"EMF+ {name}: {reason}"
        return Omission(self.index, record_type(metafile.records[self.index]), reason)

    def error(self, metafile: Metafile, reason: str) -> UnsupportedOperation:
        lost = self.omission(metafile, reason)
        return Omissions(strict=True).error(lost.record_index, lost.function, lost.reason)


class DualFile(NamedTuple):
    """A dual file and what it was made from."""

    metafile: Metafile
    source: Metafile
    origins: tuple[tuple[Origin, ...], ...]  # Those of each record of ``metafile``, in order.
    lost: tuple[tuple[Origin, str], ...]  # The drawings that have no GDI records, and why.
    stop: tuple[Omission, ...]  # Where the ``source`` ends too early, if it does.

    def omissions(self) -> list[Omission]:
        """What is lost, by the records of the ``source``."""
        return [*(origin.omission(self.source, reason) for origin, reason in self.lost), *self.stop]

    def playing(self, *, strict: bool) -> Omissions:
        """What a player of the dual file reports, by the records of the ``source``."""
        return SourceOmissions(self, strict=strict)

    def omissions_within(self) -> list[Omission]:
        """What is lost, by the comments of the dual file, which still have the EMF+ records, for a ``source`` of our own."""
        records = enumerate(zip(self.metafile.records, self.origins, strict=True))
        comments = [
            (origins[-1][:2], index) for index, (record, origins) in records if origins and comment_data(record)
        ]
        found = []
        for origin, reason in self.lost:
            _, index = comments[bisect_left(comments, (origin[:2], 0))]
            found.append(replace(origin.omission(self.source, reason), record_index=index))
        return found


class SourceOmissions(Omissions):
    """The omissions of playing a dual file, by the records of its source."""

    def __init__(self, made: DualFile, *, strict: bool):
        super().__init__(strict=strict)
        self.made, self.told = made, set()

    def omission(self, index: int, function: int, reason: str) -> Omission:
        if index < 0:  # The header is the same.
            return super().omission(index, function, reason)
        return self.made.origins[index][-1].omission(self.made.source, reason)

    def note(self, index: int, function: int, reason: str) -> None:
        """Say it once of a record, which may have become many."""
        origin = self.made.origins[index][-1] if index >= 0 else None
        if (origin, reason) not in self.told:
            self.told.add((origin, reason))
            super().note(index, function, reason)
