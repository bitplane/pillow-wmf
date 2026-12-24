"""A WMF recorder for fixtures with records that Windows would not write."""

from pillow_wmf.trace import TraceContext
from pillow_wmf.wmf import Recorder


class VerbatimRecorder(Recorder):
    """Writes every call as it is given, also one that fails for its bitmap or creates nothing."""

    def prepare(self, call):
        return self._recorded(TraceContext.prepare(self, call))
