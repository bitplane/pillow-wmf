"""What transfers read their pixels from."""


class Source:
    """A picture of ``width`` by ``height`` pixels, with defaults for what only some have."""

    width: int
    height: int
    # A byte per pixel, 0 where run-length data left a gap.
    coverage: bytes | None = None
    # Whether it has any pixels to give. An invalid one draws nothing.
    valid = True
    # Whether it holds its pixels, and gives them in ``rows``, ``run``, ``column`` and ``gather``.
    direct = False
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

    def rows(self, top: int, stop: int) -> bytes:
        """The RGB bytes of whole rows."""
        raise NotImplementedError

    def run(self, y: int, left: int, stop: int) -> bytes:
        """The RGB bytes of some columns of a row."""
        raise NotImplementedError

    def column(self, x: int, top: int, stop: int) -> list[bytes]:
        """The reds, the greens and the blues of some rows of a column."""
        raise NotImplementedError

    def gather(self, places, outside: bytes) -> bytes:
        """The RGB bytes of the pixels at some (column, row), with ``outside`` for each that is beside the picture."""
        width, height = self.width, self.height
        return b"".join([bytes(self.pixel(x, y)) if 0 <= x < width and 0 <= y < height else outside for x, y in places])
