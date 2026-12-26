"""A DC's current position, from which LineTo and the other *To calls start."""

from dataclasses import dataclass

Point = tuple[int, int]


@dataclass(frozen=True)
class CurrentPosition:
    """A logical point, a 28.4 device point, or both; None is one to be worked out from the other.

    MoveTo sets the logical point alone, a line leaves both, and an arc or text only the device point it ends at.
    A new transform changes neither until something uses it: see ``DrawingState.use_transform``.
    """

    logical: Point | None = (0, 0)
    device: Point | None = (0, 0)

    def start(self, mapping) -> Point:
        """The 28.4 point that the next *To call starts from."""
        return self.device if self.device is not None else mapping.figure_point(*self.logical)

    def reported(self, mapping) -> Point:
        """The logical point, as GetCurrentPositionEx gives it."""
        return self.logical if self.logical is not None else mapping.text_end(self.device)

    def mapped_anew(self, inverted, fineness: int = 1) -> "CurrentPosition":
        """The position once another transform is used, which leaves the logical point.

        GDI maps the device point of an arc or text back as if its sixteenths of a pixel were whole pixels, and by the
        transform it last ``inverted``, at first none. Then the result is in units of the page, of which one that is
        recorded with a ``fineness`` has as many for each.
        """
        if self.logical is not None:
            return CurrentPosition(self.logical, None)
        if inverted is None:
            x, y = self.device
            return CurrentPosition((x * fineness, y * fineness), None)
        return CurrentPosition(inverted.device_logical_point(*self.device), None)
