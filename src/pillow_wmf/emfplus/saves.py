"""The graphics states that EMF+ records save, and find again by index."""

from bisect import bisect_left
from operator import itemgetter

TABLE = 16  # The indexes that a new table has room for, and by how many it grows.


class SavedStates[T]:
    """A stack of states, and the table from the indexes in records to it.

    An index stands for the save that used it last, of either kind, and only
    until a record restores it. Restoring a state discards the later ones, so
    their indexes stand for nothing.
    """

    def __init__(self):
        self._stack: list[tuple[int, bool, T]] = []
        self._table: dict[int, int] = {}
        self._room = TABLE
        self._made = 0

    def __len__(self) -> int:
        return len(self._stack)

    @property
    def last(self) -> T | None:
        return self._stack[-1][2] if self._stack else None

    def save(self, index: int, state: T, *, container: bool) -> None:
        self._made += 1
        self._stack.append((self._made, container, state))
        self._note(index, self._made)

    def forget(self, index: int) -> None:
        """Let an index stand for nothing, as for a container that could not begin."""
        self._note(index, 0)

    def _note(self, index: int, name: int) -> None:
        if index >= self._room:
            if index >= self._room + TABLE:
                return  # Saved all the same, but out of reach.
            self._room += TABLE
        self._table[index] = name

    def restore(self, index: int, *, container: bool) -> T | None:
        """The state saved under an index, if it was saved in this way and is not discarded."""
        name = self._table.pop(index, 0)
        position = bisect_left(self._stack, name, key=itemgetter(0))
        if position == len(self._stack) or self._stack[position][:2] != (name, container):
            return None
        state = self._stack[position][2]
        del self._stack[position:]
        return state
