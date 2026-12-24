"""Shared staged execution, handle ownership and backend save-stack bookkeeping."""

import inspect

from .binary import ResourceLimitError
from .gdi import GDI, OPERATION_NAMES, Call, Handle, InvalidOperation, PreparedCall, UnsupportedOperation
from .playback import DrawingError, saved_index

CREATED_KINDS = {
    "create_pen": "pen",
    "ext_create_pen": "pen",
    "create_brush": "brush",
    "create_font": "font",
    "create_palette": "palette",
    "create_region": "region",
    "create_pattern_brush": "brush",
    "create_dib_pattern_brush": "brush",
    "create_color_space": "color_space",
}
# GetStockObject indexes and the kind of object each names.
STOCK_OBJECT_KINDS = {
    **dict.fromkeys((0, 1, 2, 3, 4, 5, 18), "brush"),
    **dict.fromkeys((6, 7, 8, 19), "pen"),
    **dict.fromkeys((10, 11, 12, 13, 14, 16, 17), "font"),
    15: "palette",
    20: "color_space",
}
REFERENCES = {
    "select_object": {"handle": {"pen", "brush", "font", "region", "color_space"}},
    "delete_object": {"handle": {"pen", "brush", "font", "region", "palette", "color_space"}},
    "select_palette": {"handle": {"palette"}},
    "set_color_space": {"handle": {"color_space"}},
    "color_correct_palette": {"palette": {"palette"}},
    "select_clip_region": {"region": {"region"}},
    "ext_select_clip_region": {"region": {"region"}},
    # A pen is a brush to GDI's region fills, though not to SelectObject.
    "fill_region": {"region": {"region"}, "brush": {"brush", "pen"}},
    "frame_region": {"region": {"region"}, "brush": {"brush", "pen"}},
    "paint_region": {"region": {"region"}},
    "invert_region": {"region": {"region"}},
}
SIGNATURES = {name: inspect.signature(getattr(GDI, name)) for name in OPERATION_NAMES}
# Each operation's parameters after self, all positional-or-keyword, with their immutable defaults.
PARAMETERS = {
    name: tuple((parameter.name, parameter.default) for parameter in list(signature.parameters.values())[1:])
    for name, signature in SIGNATURES.items()
}


_NO_SNAPSHOT = object()


class ExecutionContext[SavedState](GDI):
    """Own one typed save stack; diagnostic call retention is optional."""

    def __init__(self, *, trace_calls: bool = False):
        self._calls: list[Call] | None = [] if trace_calls else None
        self._live: dict[int, Handle] = {}
        self._next_handle = 1
        self._saved: list[SavedState] = []
        self._revision = 0
        self._failed = False

    @property
    def calls(self) -> list[Call]:
        """The calls made, which a context keeps only if it was made with ``trace_calls=True``."""
        if self._calls is None:
            raise AttributeError(f"This {type(self).__name__} keeps no calls: make it with trace_calls=True")
        return self._calls

    @property
    def _save_depth(self):
        return len(self._saved)

    def _saved_index(self, level):
        index = saved_index(level, len(self._saved))
        if index is None:
            raise InvalidOperation("Invalid saved DC reference")
        return index

    def _capture_saved_state(self):
        """Trace-only contexts have no device state to retain."""
        return None

    def _restore_saved_state(self, state):
        pass

    def _prepare(self, call: Call) -> Call:
        if call.name not in SIGNATURES:
            raise UnsupportedOperation(call.name)
        if len(call.kwargs) != len(call.arguments):
            raise ValueError("Duplicate call arguments")
        given = call.kwargs
        parameters = PARAMETERS[call.name]
        arguments = {name: given.get(name, default) for name, default in parameters}
        if (
            len(given) > len(parameters)
            or not given.keys() <= arguments.keys()
            or inspect.Parameter.empty in arguments.values()
        ):
            # Let the signature word the error.
            SIGNATURES[call.name].bind(self, **given)
        for name, kinds in REFERENCES.get(call.name, {}).items():
            handle = arguments[name]
            if (
                call.name in {"select_clip_region", "ext_select_clip_region", "select_object", "select_palette"}
                and handle is None
            ):
                continue
            if (
                not isinstance(handle, Handle)
                or handle.owner is not self
                or (self._live.get(handle.serial) != handle and not self.is_null_object(handle))
            ):
                raise InvalidOperation(f"Invalid or deleted handle: {name}")
            if handle.kind not in kinds:
                raise InvalidOperation(f"Wrong object type for {call.name}.{name}")
        if call.name == "restore_dc":
            self._saved_index(arguments["saved_dc"])
        if call.name == "get_stock_object" and arguments["index"] not in STOCK_OBJECT_KINDS:
            raise InvalidOperation("Unknown stock object")
        if call.name == "set_font_xform" and (arguments["x_scale"] is None) != (arguments["y_scale"] is None):
            raise InvalidOperation("Font scales are set and cleared together")
        return call.with_defaults(arguments)

    def _result(self, call: Call) -> Handle | int | None:
        """Reserve a result value without publishing handles or save levels."""
        if call.name == "get_stock_object":
            return Handle(self._next_handle, STOCK_OBJECT_KINDS[call.kwargs["index"]], self)
        if call.name in CREATED_KINDS:
            return Handle(self._next_handle, CREATED_KINDS[call.name], self)
        if call.name == "save_dc":
            return self._save_depth + 1
        return None

    def _commit(self, call: Call, *, saved_state=_NO_SNAPSHOT) -> Handle | int | None:
        result = self._result(call)
        if call.name in CREATED_KINDS or call.name == "get_stock_object":
            self._live[result.serial] = result
            self._next_handle += 1
        elif call.name == "delete_object":
            handle = call.kwargs["handle"]
            if not self.is_null_object(handle):
                del self._live[handle.serial]
        elif call.name == "save_dc":
            self._saved.append(self._capture_saved_state() if saved_state is _NO_SNAPSHOT else saved_state)
        elif call.name == "restore_dc":
            index = self._saved_index(call.kwargs["saved_dc"])
            self._restore_saved_state(self._saved[index])
            del self._saved[index:]
        if self._calls is not None:
            self._calls.append(call)
        return result

    def invoke(self, call: Call) -> Handle | int | None:
        return self.apply(self.prepare(call))

    def _check_usable(self):
        if self._failed:
            raise RuntimeError("Context is unusable after a failed drawing effect")

    def prepare(self, call: Call) -> PreparedCall:
        self._check_usable()
        return PreparedCall(self, self._revision, self._prepare(call))

    def _check_prepared(self, prepared):
        self._check_usable()
        if not isinstance(prepared, PreparedCall) or prepared.owner is not self:
            raise InvalidOperation("Preparation belongs to another context")
        if prepared.revision != self._revision:
            raise InvalidOperation("Preparation is stale or has already been applied")

    def apply(self, prepared: PreparedCall) -> Handle | int | None:
        self._check_prepared(prepared)
        try:
            result = self._execute(prepared)
        except ResourceLimitError:
            self._failed = True
            raise
        except Exception as error:
            self._failed = True
            raise DrawingError(f"Failed drawing effect: {prepared.call.name}") from error
        self._revision += 1
        return result

    def _execute(self, prepared):
        return self._commit(prepared.call)
