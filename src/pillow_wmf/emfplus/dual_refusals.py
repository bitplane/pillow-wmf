"""What has no GDI records in a dual file yet."""

from ..gdi import UnsupportedOperation


class NoRecords(UnsupportedOperation):
    def __str__(self) -> str:
        return f"No GDI records for a dual file yet: {self.args[0]}"
