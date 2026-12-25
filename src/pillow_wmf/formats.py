"""One set of names for both formats, where ``pillow_wmf.wmf`` and ``pillow_wmf.emf`` have a set each."""

from abc import ABCMeta
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any, Literal, overload

from . import emf, wmf
from .emf.records import UnknownRecord as UnknownEmfRecord
from .limits import DEFAULT_LIMITS
from .mapping import ReferenceDevice
from .wrapped import unwrapped

if TYPE_CHECKING:
    from .text import FontCollection

RECORDERS = {"wmf": wmf.Recorder, "emf": emf.Recorder}


class _Either(metaclass=ABCMeta):  # noqa: B024 - each format's class is registered, and nothing derives from it.
    """A front for the class of each format, whose objects count as its instances."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        if _Either not in cls.__bases__:
            raise TypeError(f"Derive from the {cls.__bases__[0].__name__} in pillow_wmf.wmf or pillow_wmf.emf instead")


class Metafile(_Either):
    """A WMF or an EMF: a header and records. Which it is follows from what it is made from.

    Type checkers don't see that both are a ``Metafile``: annotate one with ``wmf.Metafile | emf.Metafile``.
    """

    @overload
    def __new__(cls, header: wmf.Header, *args: Any, **kwargs: Any) -> wmf.Metafile: ...
    @overload
    def __new__(cls, header: emf.Header, *args: Any, **kwargs: Any) -> emf.Metafile: ...
    def __new__(cls, header: wmf.Header | emf.Header, *args: Any, **kwargs: Any) -> wmf.Metafile | emf.Metafile:
        return (emf if isinstance(header, emf.Header) else wmf).Metafile(header, *args, **kwargs)

    @staticmethod
    def build(
        records: Iterable[wmf.Record | wmf.UnknownRecord] | Iterable[emf.Record | emf.UnknownRecord], **options: Any
    ) -> wmf.Metafile | emf.Metafile:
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
        in such a header are lost, which ``render`` and ``Image.open`` use. Of
        a spool file (.spl) it is the first page, with its fonts as comments, but
        not of one from Windows 95 or 98, which has its pages in other files.

        A wrong checksum in the placeable header of a WMF doesn't affect the
        picture, so it is kept as it is and shows in ``placeable.checksum_valid``.
        ``validate_checksum`` refuses it instead.
        ``stop_at_invalid_size`` ends the records at one of an invalid size, as
        native playback does, instead of raising. A WMF ends so only at one
        that is too small for its header, not where the file is cut.
        """
        data, limits = unwrapped(data, limits or DEFAULT_LIMITS)
        if isinstance(data, bytes) and emf.accepts(data):
            return emf.Metafile.from_bytes(data, limits=limits, stop_at_invalid_size=stop_at_invalid_size)
        return wmf.Metafile.from_bytes(
            data, limits=limits, validate_checksum=validate_checksum, stop_at_invalid_size=stop_at_invalid_size
        )


Metafile.register(wmf.Metafile)
Metafile.register(emf.Metafile)


class Recorder(_Either):
    """A recorder of the GDI calls made on it as a "wmf" or an "emf", with the options of that format's recorder.

    Type checkers don't see that both are a ``Recorder``: annotate one with ``wmf.Recorder | emf.Recorder``.
    """

    @overload
    def __new__(
        cls, format: Literal["wmf"] = "wmf", *, trace_calls: bool = False, as_windows: bool = False
    ) -> wmf.Recorder: ...
    @overload
    def __new__(
        cls,
        format: Literal["emf"],
        *,
        device: ReferenceDevice = ...,
        trace_calls: bool = False,
        fonts: "FontCollection | None" = None,
        as_windows: bool = False,
        page_width: int | None = None,
    ) -> emf.Recorder: ...
    @overload
    def __new__(
        cls, format: str, *, trace_calls: bool = False, as_windows: bool = False
    ) -> wmf.Recorder | emf.Recorder: ...
    def __new__(cls, format: str = "wmf", **options: Any) -> wmf.Recorder | emf.Recorder:
        if format not in RECORDERS:
            raise ValueError(f"Unknown metafile format: {format!r}")
        return RECORDERS[format](**options)


for _recorder in RECORDERS.values():
    Recorder.register(_recorder)
