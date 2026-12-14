from .pixels import StoredPixels


def load_image(bitmap):
    return StoredPixels.from_bitmap(bitmap)
