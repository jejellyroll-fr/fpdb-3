"""Exercise Windows lock error handling without claiming native Windows coverage."""

import errno
import os
import sys
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.hh_batch import staging


@pytest.mark.parametrize("blocking", [False, True])
def test_invalid_windows_lock_handle_is_not_retried(tmp_path, monkeypatch, blocking):
    calls = []

    def locking(_handle, _mode, _length):
        calls.append("lock")
        raise OSError(errno.EBADF, "invalid handle")

    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(locking=locking, LK_NBLCK=1))
    monkeypatch.setattr(staging, "time", SimpleNamespace(sleep=lambda _: pytest.fail("unexpected retry")))
    with (tmp_path / "lock").open("w+b") as stream:
        with pytest.raises(OSError) as exc:
            staging._lock_windows(stream.fileno(), blocking=blocking)
    assert exc.value.errno == errno.EBADF
    assert calls == ["lock"]


@pytest.mark.parametrize("blocking", [False, True])
def test_windows_lock_contention_is_retried_only_when_blocking(tmp_path, monkeypatch, blocking):
    positions, waits = [], []

    def locking(handle, _mode, _length):
        positions.append(os.lseek(handle, 0, os.SEEK_CUR))
        if len(positions) == 1:
            os.lseek(handle, 1, os.SEEK_SET)
            raise OSError(errno.EACCES, "locked")

    monkeypatch.setitem(sys.modules, "msvcrt", SimpleNamespace(locking=locking, LK_NBLCK=1))
    monkeypatch.setattr(staging, "time", SimpleNamespace(sleep=waits.append))
    with (tmp_path / "lock").open("w+b") as stream:
        assert staging._lock_windows(stream.fileno(), blocking=blocking) is blocking
    assert positions == ([0, 0] if blocking else [0])
    assert waits == ([0.05] if blocking else [])
