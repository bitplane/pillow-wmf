"""What playback does with an image that GDI+ mode refuses, whichever files it refuses."""

import pytest

from pillow_wmf.emfplus import image_files
from pillow_wmf.gdi import UnsupportedOperation


@pytest.fixture
def refusing(monkeypatch):
    """GDI+ mode refuses BMP files, as it does images in CMYK without Pillow's ImageCms."""

    def refuse(*_):
        raise UnsupportedOperation("images whose pixels are not known")

    monkeypatch.setattr(image_files, "load_bmp", refuse)
