"""Admit one starting or active browser conversation per cabinet process."""

from contextlib import contextmanager


class SessionBusyError(RuntimeError):
    pass


_active = False


@contextmanager
def session_slot():
    # All callers run on the runner's event-loop thread. No await occurs between
    # the check and reservation; reject immediately instead of queuing model loads.
    global _active
    if _active:
        raise SessionBusyError("PixelPilot is busy; disconnect the active browser session first")
    _active = True
    try:
        yield
    finally:
        _active = False
