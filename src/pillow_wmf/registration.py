"""What tells Pillow of the metafile formats. A program pays for the rest of the package once it opens or saves one."""

from functools import partial
from importlib import import_module

from PIL import Image
from PIL import WmfImagePlugin as WmfImagePlugin  # First, as its entries would else replace those made here.

from .signatures import is_emf, is_wmf, is_wrapper

COMPRESSED_EXTENSIONS = (".wmz", ".emz")
CLIPBOARD_EXTENSION, SPOOL_EXTENSION = ".clp", ".spl"


def _call(module, name, *arguments):
    return getattr(import_module(f".{module}", __package__), name)(*arguments)


def _may_be_wmf(prefix):
    # What is compressed or in a wrapper shows when it is opened.
    return is_wmf(prefix) or is_wrapper(prefix)


def _may_be_emf(prefix):
    return is_emf(prefix) or is_wrapper(prefix)


def register():
    for format, kind, accepts, extensions in (
        ("WMF", "WmfImageFile", _may_be_wmf, [".wmf", ".wmz", CLIPBOARD_EXTENSION]),
        ("EMF", "EmfImageFile", _may_be_emf, [".emf", ".emz", SPOOL_EXTENSION]),
    ):
        Image.register_open(format, partial(_call, "plugin", kind), accepts)
        Image.register_save(format, partial(_call, "saving", "save", format))
        Image.register_save_all(format, partial(_call, "saving", "save_all", format))
        Image.register_extensions(format, extensions)
        Image.register_mime(format, f"image/{format.lower()}")
    # A spool file starts as an icon does. Pillow's plugin for those comes to an error in most, after which no other is
    # asked, while this one leaves icons alone.
    if "ICO" in Image.ID and Image.ID.index("ICO") < Image.ID.index("EMF"):
        Image.ID.remove("EMF")
        Image.ID.insert(Image.ID.index("ICO"), "EMF")
