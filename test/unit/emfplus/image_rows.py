"""What image files come to, for the tests that compare them."""

import pytest

from pillow_wmf.emfplus.image_files import load_image
from pillow_wmf.emfplus.images import Bitmap
from pillow_wmf.emfplus.pixels import UnreadableImage


def rows(data):
    image = load_image(Bitmap.from_file(data))
    return [image.row(y) for y in range(image.height)]


def undrawn(data):
    with pytest.raises(UnreadableImage):
        load_image(Bitmap.from_file(data))
    return True
