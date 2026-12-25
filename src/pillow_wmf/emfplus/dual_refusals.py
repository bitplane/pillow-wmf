"""What has no GDI records in a dual file yet."""

from ..gdi import UnsupportedOperation


def refused(what: str) -> UnsupportedOperation:
    return UnsupportedOperation(f"No GDI records for a dual file yet: {what}")
