"""One set of names for both formats, where ``pillow_wmf.wmf`` and ``pillow_wmf.emf`` have a set each."""

from abc import ABCMeta

from . import emf, wmf
from .emf.records import UnknownRecord as UnknownEmfRecord
from .gdi import GDI
from .limits import DEFAULT_LIMITS
from .playback import Omission
from .wrapped import unwrapped

RECORDERS = {"wmf": wmf.Recorder, "emf": emf.Recorder}


class _Either(metaclass=ABCMeta):  # noqa: B024 - each format's class is registered, and nothing derives from it.
    """A front for the class of each format, whose objects count as its instances."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        if _Either not in cls.__bases__:
            raise TypeError(f"Derive from the {cls.__bases__[0].__name__} in pillow_wmf.wmf or pillow_wmf.emf instead")


class Metafile(_Either):
    """A WMF or an EMF: a header and records. Which it is follows from what it is made from."""

    def __new__(cls, header, *args, **kwargs):
        return (emf if isinstance(header, emf.Header) else wmf).Metafile(header, *args, **kwargs)

    @staticmethod
    def build(records, **options) -> wmf.Metafile | emf.Metafile:
        """Build a new file of the format of its records, by the ``build`` of that format. Without records it is a WMF."""
        records = tuple(records)
        enhanced = bool(records) and isinstance(records[0], emf.Record | UnknownEmfRecord)
        return (emf if enhanced else wmf).Metafile.build(records, **options)

    @staticmethod
    def from_bytes(
        data: bytes,
        *,
        limits: wmf.Limits | None = None,
        validate_checksum: bool = False,
        stop_at_invalid_size: bool = False,
    ) -> wmf.Metafile | emf.Metafile:
        """Decode a file of either format, compressed (.wmz, .emz) or not. ``to_bytes`` never compresses.

        Of a clipboard file (.clp) or a metafile that still has its clipboard
        or OLE header, only the metafile is kept. The size and the mapping mode
        in such a header are lost, which ``render`` and ``Image.open`` use.

        A wrong checksum in the placeable header of a WMF doesn't affect the
        picture, so it is kept as it is and shows in ``placeable.checksum_valid``.
        ``validate_checksum`` refuses it instead, as ``wmf.Metafile`` does by default.
        ``stop_at_invalid_size`` ends an EMF at a record of an invalid size,
        as native playback does, instead of raising.
        """
        data, limits, _ = unwrapped(data, limits or DEFAULT_LIMITS)
        if isinstance(data, bytes) and emf.accepts(data):
            return emf.Metafile.from_bytes(data, limits=limits, stop_at_invalid_size=stop_at_invalid_size)
        return wmf.Metafile.from_bytes(data, limits=limits, validate_checksum=validate_checksum)


Metafile.register(wmf.Metafile)
Metafile.register(emf.Metafile)


class Recorder(_Either):
    """A recorder of the GDI calls made on it as a "wmf" or an "emf", with the options of that format's recorder."""

    def __new__(cls, format: str = "wmf", **options):
        if format not in RECORDERS:
            raise ValueError(f"Unknown metafile format: {format!r}")
        return RECORDERS[format](**options)


for _recorder in RECORDERS.values():
    Recorder.register(_recorder)


def play(
    metafile: wmf.Metafile | emf.Metafile,
    backend: GDI,
    *,
    strict: bool = False,
    limits: wmf.Limits | None = None,
    rect: tuple[int, int, int, int] | None = None,
) -> tuple[Omission, ...]:
    """Play into a supplied context as GDI does; return diagnostics for unsupported work.

    The picture frame of an EMF is fitted to ``rect`` in the backend's device
    pixels, by default its own size at the origin. A WMF has no frame and
    plays by the mapping that the backend has.
    """
    if isinstance(metafile, emf.Metafile):
        return emf.play(metafile, backend, strict=strict, limits=limits, rect=rect)
    if rect is not None:
        raise TypeError("Only an EMF has a frame to fit to a rectangle")
    return wmf.play(metafile, backend, strict=strict, limits=limits)
