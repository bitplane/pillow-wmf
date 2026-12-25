"""A non-rendering GDI backend retaining a diagnostic history of requested calls.

This does not emulate mapping, selected-object deletion quirks, clipping,
palette realization or pixel effects.
"""

from .execution import ExecutionContext


class TraceContext(ExecutionContext[None]):
    def __init__(self, *, trace_calls: bool = True) -> None:
        super().__init__(trace_calls=trace_calls)
