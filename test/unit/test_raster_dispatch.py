"""Operation coverage is owned by handlers, not a second accepted-name list."""

from pillow_wmf import RasterContext
from pillow_wmf.gdi import OPERATION_NAMES
from pillow_wmf.raster_state import STATE_CALLS
from pillow_wmf.transfer import TRANSFER_CALLS, TransferPreparation


def test_raster_handlers_cover_the_gdi_interface():
    handlers = {name.removeprefix("_apply_") for name in vars(RasterContext) if name.startswith("_apply_")}
    assert not handlers & (STATE_CALLS | TRANSFER_CALLS)
    assert handlers - {"state_call", "transfer"} | STATE_CALLS | TRANSFER_CALLS == OPERATION_NAMES
    assert all(callable(getattr(TransferPreparation, name)) for name in TRANSFER_CALLS)
