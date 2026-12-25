"""Images saved as metafiles by the package itself, to see that Windows draws their pixels.

A colour image twice enlarged, and dithered black and white at its own size. In EMF also with a colour
profile in which red and blue change places, which is to change nothing, and with every opacity over other colours.
"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

from colour_space_fixtures import profile
from PIL import Image

from pillow_wmf import TraceContext, emf, play, wmf
from pillow_wmf.saving import emf_bytes, wmf_bytes


def images():
    pixels = bytes(v for y in range(64) for x in range(64) for v in (x * 4, y * 4, (x ^ y) * 4))
    colour = Image.frombytes("RGB", (64, 64), pixels)
    yield "rgb", colour
    yield "dithered", colour.resize((128, 128), Image.Resampling.NEAREST).convert("1")


def saved_wmf(image):
    data = wmf_bytes(image)
    trace = TraceContext()
    play(wmf.Metafile.from_bytes(data), trace)
    return SimpleNamespace(calls=trace.calls, to_bytes=lambda: data)


def wmf_cases():
    for name, image in images():
        yield f"saved-image-{name}", saved_wmf(image)


def saved_emf(image, **options):
    return emf.Metafile.from_bytes(emf_bytes(image, (300, 300), **options))


def translucent():
    _, image = next(images())
    image.putalpha(Image.frombytes("L", image.size, bytes(x * 4 + y % 4 for y in range(64) for x in range(64))))
    return image


def squares():
    """An image with a palette of 64 colours, each in a square."""
    image = Image.frombytes("P", (64, 64), bytes(y // 8 * 8 + x // 8 for y in range(64) for x in range(64)))
    image.putpalette(bytes(v for i in range(64) for v in (i % 8 * 36, i // 8 * 36, 252 - i * 4)))
    return image


def stacked(*metafiles):
    """The pictures of several saved images of one size, each over the one before."""
    pictures = tuple(record for metafile in metafiles for record in metafile.records[:-1])
    records = *pictures, metafiles[0].records[-1]
    return emf.Metafile.from_bytes(replace(metafiles[0], records=records).to_bytes(canonical=True))


def emf_cases():
    for name, image in images():
        yield f"saved-image-{name}", saved_emf(image)
    _, image = next(images())
    yield "saved-image-profile", saved_emf(image, icc_profile=profile(), description=("pillow-wmf", "Swapped"))
    # With the masks that Windows writes too, which LibreOffice takes for an opaque bitmap.
    with patch("pillow_wmf.emf.recorder_bitmaps.without_masks", lambda *bitmap: bitmap):
        layers = (
            saved_emf(squares(), icc_profile=profile()),
            saved_emf(translucent()),
            saved_emf(translucent(), icc_profile=profile()),
        )
    yield "saved-image-alpha", stacked(*layers)
