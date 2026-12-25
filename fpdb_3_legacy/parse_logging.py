"""Context-local suppression of FPDB logs while parsing private histories."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

_private_parse = ContextVar("private_parse_logging", default=False)


def private_parse_logging_active() -> bool:
    """Return whether this execution context must suppress FPDB logs."""
    return _private_parse.get()


@contextmanager
def private_parse_logging():
    """Suppress FPDB logger output in this context, restoring it on exit."""
    token = _private_parse.set(True)
    try:
        yield
    finally:
        _private_parse.reset(token)


def scoped_private_hand_parse(method):
    """Protect direct processHand calls, including converter overrides."""
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        if not getattr(getattr(self, "error_handler", None), "redact_diagnostics", False) or private_parse_logging_active():
            return method(self, *args, **kwargs)
        with private_parse_logging():
            return method(self, *args, **kwargs)

    return wrapped
