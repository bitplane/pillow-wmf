"""What transfers read their pixels from."""


class Source:
    """A picture of ``width`` by ``height`` pixels, with defaults for what only some have."""

    width: int
    height: int
    # A byte per pixel, 0 where run-length data left a gap.
    coverage: bytes | None = None
    # Whether it has any pixels to give. An invalid one draws nothing.
    valid = True
    # Whether ``scan`` gives rows above and below the picture, instead of its edge rows again.
    virtual_rows = False

    @property
    def filled(self) -> tuple[int, int, int, int]:
        """The left, top, right and bottom of the part that is not black for want of a source."""
        return 0, 0, self.width, self.height

    def pixel(self, x: int, y: int) -> tuple[int, int, int]:
        raise NotImplementedError

    def row_pixels(self, columns: range, y: int):
        """The pixels of some columns of a row, which lie within the picture."""
        return (self.pixel(x, y) for x in columns)

    def reduced_rows(self, columns: range, rows: range):
        """A function from one of ``rows`` to the RGB bytes of ``columns``, or None where ``pixel`` is to be used."""
        return None
