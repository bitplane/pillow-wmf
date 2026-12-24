"""Raster requests just inside the limits of GDI's mapper.

``text-raster-strike-limits`` draws ``edges.fon``'s face whose strikes are
digitized for non-square pixels, with no mapper flags, and the controlled
raster face at PROOF_QUALITY, which offers its strikes unscaled, 66 pixels
taller than its tallest strike. Each run is opaque, so its cell and advances
show beside its glyphs. SetMapperFlags(1), or a pixel more at PROOF_QUALITY,
rules every strike out and Windows draws a system face instead; the unit
tests keep what it drew (``test_raster_fonts.py``).
"""

from verbatim_recorder import EagerRecorder as Recorder

from pillow_wmf import Font

RASTER, ASPECT = b"Pillow WMF Raster", b"Pillow WMF Raster Aspect"
NONANTIALIASED, PROOF = 3, 2


def _select(recorder, face, height, quality):
    font = Font(height=height, weight=400, quality=quality, face_name=face.ljust(32, b"\0"))
    recorder.select_object(recorder.create_font(font))


def cases():
    recorder = Recorder()
    recorder.set_background_mode(2)
    recorder.set_background_color(0x00FFFF)
    _select(recorder, ASPECT, 18, NONANTIALIASED)
    recorder.text_out(2, 2, b"AB|")
    _select(recorder, RASTER, 85, PROOF)
    recorder.text_out(2, 24, b"AB|")
    yield "text-raster-strike-limits", recorder
