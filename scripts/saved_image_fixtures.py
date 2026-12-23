"""Images saved as metafiles by the package itself, to see that Windows draws their pixels.

A colour image twice enlarged, and dithered black and white at its own size.
"""

from types import SimpleNamespace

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


def emf_cases():
    for name, image in images():
        yield f"saved-image-{name}", emf.Metafile.from_bytes(emf_bytes(image, (300, 300)))
