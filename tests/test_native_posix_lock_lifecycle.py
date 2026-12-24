"""Exercise the POSIX lock with isolated files and synchronized processes."""

import errno
import multiprocessing
import os
import sys
from pathlib import Path

import pytest

from fpdb_3_legacy import interlocks

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="requires real flock")


def _lock_worker(directory, connection):
    interlocks.LOCK_FILE_DIRECTORY = directory
    interlocks.owner_file_path = lambda name: str(Path(directory) / f"{name}.owner")
    lock = interlocks.InterProcessLockFcntl("wave2-test")
    try:
        while True:
            command = connection.recv()
            if command == "quit":
                break
            try:
                if command.startswith("acquire:"):
                    result = lock.acquire(command.split(":", 1)[1])
                elif command == "release":
                    lock.release()
                    result = None
                else:
                    raise ValueError(command)
                connection.send(("ok", result, lock._has_lock, lock.heldBy, lock.lockfd is not None))
            except Exception as exc:
                connection.send(("error", type(exc).__name__, str(exc)))
    finally:
        lock.release()
        connection.close()


def _request(connection, command):
    connection.send(command)
    assert connection.poll(10), f"worker timed out on {command}"
    return connection.recv()


def _waiting_worker(directory, connection):
    interlocks.LOCK_FILE_DIRECTORY = directory
    interlocks.owner_file_path = lambda name: str(Path(directory) / f"{name}.owner")
    lock = interlocks.InterProcessLockFcntl("wave2-test")
    original = interlocks.fcntl.flock

    def signal_before_wait(handle, operation):
        if operation == interlocks.fcntl.LOCK_EX:
            connection.send("opened")
        return original(handle, operation)

    interlocks.fcntl.flock = signal_before_wait
    try:
        lock.acquire("waiter", wait=True)
        connection.send("acquired")
        connection.recv()
    finally:
        lock.release()
        connection.close()


@pytest.fixture
def isolated_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(interlocks, "LOCK_FILE_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(interlocks, "owner_file_path", lambda name: str(tmp_path / f"{name}.owner"))
    return interlocks.InterProcessLockFcntl("wave2-test")


def test_release_is_idempotent_and_reacquirable(isolated_lock):
    lock = isolated_lock
    lock.release()
    assert (lock._has_lock, lock.heldBy, lock.lockfd) == (False, None, None)
    assert lock.acquire("first")
    inode = os.stat(lock.lock_file_name).st_ino
    assert interlocks.read_lock_owner(lock.name) == "first"
    lock.release()
    assert (lock._has_lock, lock.heldBy, lock.lockfd) == (False, None, None)
    assert interlocks.read_lock_owner(lock.name) is None
    assert os.stat(lock.lock_file_name).st_ino == inode
    lock.release()
    assert lock.acquire("second")
    lock.release()


def test_exception_in_protected_action_releases_lock(isolated_lock):
    lock = isolated_lock
    with pytest.raises(RuntimeError, match="protected action"):
        assert lock.acquire("owner")
        try:
            raise RuntimeError("protected action")
        finally:
            lock.release()
    assert lock.acquire("retry")
    lock.release()


def test_open_failure_does_not_claim_ownership(isolated_lock):
    isolated_lock.lock_file_name = str(Path(isolated_lock.lock_file_name) / "missing")
    with pytest.raises(OSError):
        isolated_lock.acquire("failed")
    isolated_lock.release()
    assert (isolated_lock._has_lock, isolated_lock.heldBy, isolated_lock.lockfd) == (False, None, None)
    assert interlocks.read_lock_owner(isolated_lock.name) is None


def test_existing_read_only_lock_file_can_be_acquired(isolated_lock):
    # A prior owner may have created the inode with umask 022. A different
    # user can read it, but cannot open it for writing.
    path = Path(isolated_lock.lock_file_name)
    path.touch()
    path.chmod(0o444)
    try:
        assert isolated_lock.acquire("reader")
        isolated_lock.release()
        assert path.stat().st_mode & 0o777 == 0o444
    finally:
        path.chmod(0o644)


def test_shared_existing_file_fallback_does_not_create(isolated_lock, monkeypatch):
    # Linux protected_regular rejects O_CREAT on another user's existing file
    # in a sticky directory, even when the requested access is read-only.
    path = Path(isolated_lock.lock_file_name)
    path.touch()
    original_open = os.open
    attempts = []

    def protected_open(filename, flags, *args, **kwargs):
        if os.fspath(filename) == str(path):
            attempts.append(flags)
            if flags & os.O_CREAT:
                raise PermissionError(errno.EACCES, "protected_regular")
        return original_open(filename, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", protected_open)
    assert isolated_lock.acquire("reader")
    isolated_lock.release()
    assert len(attempts) == 2
    assert attempts[0] & os.O_CREAT
    assert not attempts[1] & os.O_CREAT


def test_real_unlock_error_closes_descriptor_and_propagates(isolated_lock, monkeypatch):
    lock = isolated_lock
    assert lock.acquire("owner")
    fd = lock.lockfd
    original = interlocks.fcntl.flock

    def fail_unlock(handle, operation):
        if operation == interlocks.fcntl.LOCK_UN:
            raise OSError("unlock failed")
        return original(handle, operation)

    monkeypatch.setattr(interlocks.fcntl, "flock", fail_unlock)
    with pytest.raises(OSError, match="unlock failed"):
        lock.release()
    assert fd.closed
    assert (lock._has_lock, lock.heldBy, lock.lockfd) == (False, None, None)
    assert interlocks.read_lock_owner(lock.name) is None
    lock.release()
    monkeypatch.setattr(interlocks.fcntl, "flock", original)
    assert lock.acquire("retry")
    lock.release()


def test_unexpected_flock_error_is_not_reported_as_contention(isolated_lock, monkeypatch):
    def fail_flock(_handle, _operation):
        raise OSError(errno.EIO, "I/O error")

    monkeypatch.setattr(interlocks.fcntl, "flock", fail_flock)
    with pytest.raises(interlocks.LockUndeterminedError, match="I/O error"):
        isolated_lock.acquire("failed")
    isolated_lock.release()
    assert (isolated_lock._has_lock, isolated_lock.heldBy, isolated_lock.lockfd) == (False, None, None)


def test_release_does_not_remove_a_successors_note(isolated_lock, monkeypatch):
    lock = isolated_lock
    assert lock.acquire("first")
    release_impl = lock.release_impl

    def release_then_record_successor():
        release_impl()
        lock._record_owner("successor")

    monkeypatch.setattr(lock, "release_impl", release_then_record_successor)
    lock.release()
    assert interlocks.read_lock_owner(lock.name) == "successor"


def test_waiter_and_new_contender_share_the_same_inode(isolated_lock, tmp_path):
    lock = isolated_lock
    assert lock.acquire("first")
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    worker = context.Process(target=_waiting_worker, args=(str(tmp_path), child))
    worker.start()
    child.close()
    try:
        assert parent.poll(10)
        assert parent.recv() == "opened"
        lock.release()
        assert parent.poll(10)
        assert parent.recv() == "acquired"
        assert interlocks.read_lock_owner(lock.name) == "waiter"
        assert not lock.acquire("new contender")
        assert interlocks.read_lock_owner(lock.name) == "waiter"
    finally:
        lock.release()
        try:
            parent.send("quit")
        except (BrokenPipeError, OSError):
            pass
        worker.join(10)
        if worker.is_alive():
            worker.terminate()
            worker.join(5)
        parent.close()


def test_three_process_ownership_survives_failed_and_stale_cleanup(tmp_path):
    context = multiprocessing.get_context("spawn")
    workers = []
    connections = []
    try:
        for _ in range(3):
            parent, child = context.Pipe()
            worker = context.Process(target=_lock_worker, args=(str(tmp_path), child))
            worker.start()
            child.close()
            workers.append(worker)
            connections.append(parent)
        a, b, c = connections
        note = tmp_path / "wave2-test.owner"
        lock_file = tmp_path / "wave2-test.lck"
        assert _request(a, "acquire:A") == ("ok", True, True, "A", True)
        inode = lock_file.stat().st_ino
        assert _request(b, "acquire:B") == ("ok", False, False, None, False)
        assert _request(b, "release") == ("ok", None, False, None, False)
        assert note.read_text() == "A"
        assert _request(c, "acquire:C") == ("ok", False, False, None, False)
        assert _request(a, "release") == ("ok", None, False, None, False)
        assert _request(b, "acquire:B") == ("ok", True, True, "B", True)
        assert _request(a, "release") == ("ok", None, False, None, False)
        assert note.read_text() == "B"
        assert lock_file.stat().st_ino == inode
        assert _request(c, "acquire:C") == ("ok", False, False, None, False)
        assert _request(b, "release") == ("ok", None, False, None, False)
        assert _request(c, "acquire:C") == ("ok", True, True, "C", True)
        assert _request(c, "release") == ("ok", None, False, None, False)
        assert not note.exists()
    finally:
        for connection in connections:
            try:
                connection.send("quit")
            except (BrokenPipeError, OSError):
                pass
        for worker in workers:
            worker.join(10)
            if worker.is_alive():
                worker.terminate()
                worker.join(5)
        for connection in connections:
            connection.close()
