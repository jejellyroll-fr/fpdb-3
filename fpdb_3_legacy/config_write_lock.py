"""Serialize configuration updates across the desktop and HUD processes."""

from __future__ import annotations

import hashlib
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from .interlocks import InterProcessLock

_threads = threading.RLock()
_local = threading.local()


@contextmanager
def config_write_lock(path: str | os.PathLike[str]):
    """A reentrant lock per configuration path, shared with the HUD process."""
    key = hashlib.sha256(os.fsencode(Path(path).resolve())).hexdigest()
    with _threads:
        held: set[str] = getattr(_local, "held", set())
        if key in held:
            yield
            return
        lock = InterProcessLock(name=f"fpdb-config-{key}")
        deadline = time.monotonic() + 15
        while not lock.acquire("Config write", wait=False):
            if time.monotonic() >= deadline:
                raise TimeoutError("Configuration is being written by another process")
            time.sleep(0.05)
        _local.held = held | {key}
        try:
            yield
        finally:
            _local.held = held
            lock.release()
