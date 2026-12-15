"""Raster faces that GDI's mapper rules out, and the face drawn instead.

A raster face none of whose strikes suits a request gives way to another
face. ``text-raster-substitute`` rules out ``edges.fon``'s face whose strikes
are digitized for non-square pixels by SetMapperFlags(1), at a weight of 400
and of 0 and under the Roman and fixed Modern hints, and asks the controlled
raster face for a charset it lacks; its first row draws the same request as
the second without the flag. ``text-raster-substitute-proof`` asks the
controlled raster face at PROOF_QUALITY, which offers its strikes unscaled,
one pixel either side of the tallest strike's limit. Each run is opaque, so
its cell and advances show beside its glyphs.
"""

from pillow_wmf import Font, Recorder

RASTER, ASPECT = b"Pillow WMF Raster", b"Pillow WMF Raster Aspect"
NONANTIALIASED, PROOF = 3, 2


def _recorder():
    recorder = Recorder()
    recorder.set_background_mode(2)
    recorder.set_background_color(0x00FFFF)
    return recorder


def _select(recorder, face, height, *, weight=400, quality=NONANTIALIASED, pitch_and_family=0, charset=0):
    font = Font(
        height=height,
        weight=weight,
        quality=quality,
        pitch_and_family=pitch_and_family,
        charset=charset,
        face_name=face.ljust(32, b"\0"),
    )
    recorder.select_object(recorder.create_font(font))


def cases():
    recorder = _recorder()
    _select(recorder, ASPECT, 18)
    recorder.text_out(2, 2, b"AB|")
    recorder.set_mapper_flags(1)
    for y, weight, hint in ((22, 400, 0), (44, 0, 0), (64, 400, 0x12), (86, 400, 0x31)):
        _select(recorder, ASPECT, 16 if weight == 0 else 18, weight=weight, pitch_and_family=hint)
        recorder.text_out(2, y, b"AB|")
    recorder.set_mapper_flags(0)
    _select(recorder, RASTER, 14, charset=204)
    recorder.text_out(2, 110, b"AB|")
    yield "text-raster-substitute", recorder

    recorder = _recorder()
    for y, height in ((2, 85), (24, 86)):
        _select(recorder, RASTER, height, quality=PROOF)
        recorder.text_out(2, y, b"AB|")
    yield "text-raster-substitute-proof", recorder
