"""The graphics state of a player of EMF+ records."""

from dataclasses import dataclass

from .areas import EMPTY
from .clipping import Clipping
from .compositing import Compositing
from .constants import CompositingMode, CompositingQuality, InterpolationMode, SmoothingMode
from .coordinates import Coordinates
from .text_engine import TextMode


@dataclass(frozen=True)
class State:
    """What EMF+ records save and restore.

    A container begins with everything at its default but the clip and the
    rendering origin. Images and text are clipped by ``clip.area`` as well: its
    ``box`` and ``runs`` are all that a source of pixels needs.
    """

    coordinates: Coordinates = Coordinates()
    smoothing: int = SmoothingMode.DEFAULT
    interpolation: int = InterpolationMode.BILINEAR
    compositing: int = CompositingMode.SOURCE_OVER
    quality: int = CompositingQuality.DEFAULT
    clip: Clipping = Clipping.within(EMPTY)
    text: TextMode = TextMode()
    origin: tuple[int, int] = (0, 0)  # Of hatches, in pixels of the target.
    saved_clips: int = 0  # The bytes that the clips in the saved states below this one take.

    @property
    def blend(self) -> Compositing:
        return Compositing.of(self.compositing, self.quality)
