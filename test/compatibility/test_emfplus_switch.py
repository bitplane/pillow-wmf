"""Every kind of GDI record on the bitmap that GDI+ copies into its picture, which must miss nothing of it."""

from pathlib import Path

import pytest
from PIL import Image
from reference_cases import discover_pairs, uses_gdiplus

from pillow_wmf import FontCollection, Metafile, RasterContext, emf, play
from pillow_wmf.emfplus import Graphics
from pillow_wmf.emfplus.graphics import UNTOUCHED

HERE = Path(__file__).parent
PAIRS = {source: png for kind in ("emf", "wmf") for source, png in discover_pairs(HERE / kind)}
SOURCES = [source for source in PAIRS if not uses_gdiplus(source)]


@pytest.mark.parametrize("source", SOURCES, ids=lambda source: source.name)
def test_all_that_gdi_draws_reaches_the_picture(source, controlled_faces):
    with Image.open(PAIRS[source]) as reference:
        width, height = reference.size
    is_emf = source.suffix == ".emf"
    metafile = (emf.Metafile if is_emf else Metafile).from_bytes(source.read_bytes(), stop_at_invalid_size=True)
    options = {"rect": (0, 0, width, height)} if is_emf else {}
    fonts = FontCollection(controlled_faces)

    graphics = Graphics(width, height, background=(250, 240, 230), fonts=fonts)
    context = graphics.gdi_context()
    play(metafile, context, **options)
    graphics.composite(context)

    drawn = RasterContext(width, height, background=UNTOUCHED, fonts=fonts)
    play(metafile, drawn, **options)
    expected = [(250, 240, 230) if pixel == UNTOUCHED else pixel for pixel in drawn.image.get_flattened_data()]
    assert list(graphics.image.get_flattened_data()) == expected
