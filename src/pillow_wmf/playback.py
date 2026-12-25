"""Playback bookkeeping shared by metafile players, independent of record formats."""

from dataclasses import dataclass
from enum import StrEnum

from .gdi import Call, InvalidOperation, UnsupportedOperation


class PlaybackMode(StrEnum):
    """Which Windows API a picture is drawn like."""

    GDI = "gdi"  # PlayMetaFile and PlayEnhMetaFile, which ignore EMF+ records.
    GDI_PLUS = "gdi+"  # GDI+'s Graphics::DrawImage on a bitmap, which plays them.
    GDI_PLUS_WINDOW = "gdi+window"  # The same in a window, where GDI draws on the picture itself.


def checked_gdiplus_version(version: int) -> int:
    """The version that GDI+ is started as, if it is one that exists."""
    if version not in (1, 2):
        raise ValueError(f"The version of GDI+ must be 1 or 2, not {version!r}")
    return version


class PlaybackError(ValueError):
    """A stream's handle references or backend results are invalid."""


class DrawingError(PlaybackError, RuntimeError):
    """Drawing failed part way through; the context holds partial art and cannot be used again."""


@dataclass(frozen=True)
class Omission:
    """A record the backend did not draw, or that a recording lacks; ``function`` is its format's record type.

    ``record_index`` counts the ``records`` of the metafile that was given. It
    is -1 for its header, and their number for data after them that is no record.
    """

    record_index: int
    function: int
    reason: str


class Omissions:
    """Collect unsupported records, or raise on the first one when strict."""

    def __init__(self, *, strict: bool):
        self.strict = strict
        self._omissions: list[Omission] = []

    def omit(self, index: int, function: int, reason: str) -> None:
        if self.strict:
            raise self.error(index, function, reason)
        self.note(index, function, reason)

    def note(self, index: int, function: int, reason: str) -> None:
        """Report what the picture looks the same without: that is no reason to refuse it, ``strict`` or not."""
        self._omissions.append(self.omission(index, function, reason))

    def omission(self, index: int, function: int, reason: str) -> Omission:
        return Omission(index, function, reason)

    def error(self, index: int, function: int, reason: str) -> UnsupportedOperation:
        found = self.omission(index, function, reason)
        return UnsupportedOperation(f"Record {found.record_index}: {found.reason}")

    def result(self) -> tuple[Omission, ...]:
        return tuple(self._omissions)


def saved_index(level: int, count: int) -> int | None:
    """Which of ``count`` saved states a RestoreDC names: from the first if positive, else from the last."""
    index = level - 1 if level > 0 else count + level
    return index if level and 0 <= index < count else None


class SaveLevels:
    """A file's save levels beside the backend's own identifiers, each with the player's state at the time.

    File levels count every save record, including those the backend omitted.
    Backend levels do not, and can also retain frames left by a restore the
    backend rejected. Restores are addressed by file level and translated.
    """

    def __init__(self):
        self._file: list[tuple[int | None, object]] = []
        self._backend: dict[int, int] = {}  # The position of each identifier, from the outermost level.

    def __len__(self) -> int:
        return len(self._file)

    def save(self, state: object = None) -> None:
        """Open a file level; it stays unsupported until ``saved`` records a result."""
        self._file.append((None, state))

    def saved(self, identifier) -> bool:
        """Record the backend's identifier for the newest level, if it is valid."""
        if (
            not isinstance(identifier, int)
            or isinstance(identifier, bool)
            or identifier <= 0
            or identifier in self._backend
        ):
            return False
        self._file[-1] = identifier, self._file[-1][1]
        self._backend[identifier] = len(self._backend)
        return True

    def restore(self, level: int) -> tuple[int | None, object] | None:
        """Pop file levels down to ``level``: absolute if positive, else relative.

        Returns the backend identifier, or ``None`` when that save was
        unsupported, and the state it was saved with. For a level the file
        never reached it returns ``None`` alone, leaving the levels untouched.
        """
        index = saved_index(level, len(self._file))
        if index is None:
            return None
        saved = self._file[index]
        del self._file[index:]
        return saved

    def backend_level(self, identifier: int, level: int) -> int:
        """The backend's reference for a restore the file addressed as ``level``."""
        return identifier if level > 0 else self._backend[identifier] - len(self._backend)

    def restored(self, identifier: int) -> None:
        """Drop the backend levels a successful restore released."""
        while self._backend.popitem()[0] != identifier:
            pass


class Player:
    """What the players of both formats share: calls to the ``backend``, and the ``omissions`` they leave."""

    # Distinguishes an object the backend could not create from an empty slot.
    UNAVAILABLE = object()

    def invoke(self, index, kind, name, arguments, *, fails: bool = False):
        """Whether the call took effect, and its result or the slot value that replaces it."""
        # A call that cannot be made is a mistake of the player's, which must not pass for one that fails in GDI.
        call = Call.unchecked(name, **arguments)
        try:
            return True, (self.backend.fail if fails else self.backend.invoke)(call)
        except InvalidOperation:
            return False, None  # GDI fails the call, and playback continues.
        except UnsupportedOperation as error:
            self.omissions.omit(index, kind, str(error))
            return False, self.UNAVAILABLE
