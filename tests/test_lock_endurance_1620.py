"""Exercise repeated native ownership transfers and recovery after process loss."""

import multiprocessing
import sys

import pytest

from tests.test_native_posix_lock_lifecycle import _lock_worker, _request

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="requires real POSIX flock")


def _transfer(participants, iteration, note):
    owner_index = iteration % len(participants)
    owner, _ = participants[owner_index]
    name = f"owner-{iteration}"
    assert _request(owner, f"acquire:{name}") == ("ok", True, True, name, True)
    for index, (contender, _) in enumerate(participants):
        if index != owner_index:
            assert _request(contender, "acquire:contender") == ("ok", False, False, None, False)
            assert _request(contender, "release") == ("ok", None, False, None, False)
            assert note.read_text() == name
    assert _request(owner, "release") == ("ok", None, False, None, False)
    assert not note.exists()


def test_native_lock_survives_repeated_transfers_and_owner_exit(tmp_path):
    context = multiprocessing.get_context("spawn")
    workers = []
    connections = []

    def start_worker():
        parent, child = context.Pipe()
        worker = context.Process(target=_lock_worker, args=(str(tmp_path), child))
        worker.start()
        child.close()
        workers.append(worker)
        connections.append(parent)
        return parent, worker

    try:
        participants = [start_worker() for _ in range(3)]
        note = tmp_path / "wave2-test.owner"
        lock_file = tmp_path / "wave2-test.lck"
        _transfer(participants, 0, note)
        inode = lock_file.stat().st_ino
        for iteration in range(1, 40):
            _transfer(participants, iteration, note)
            assert lock_file.stat().st_ino == inode

        owner, process = participants[0]
        assert _request(owner, "acquire:exiting") == ("ok", True, True, "exiting", True)
        process.terminate()
        process.join(10)
        assert not process.is_alive()
        # A terminated process cannot remove its note. The next acquisition replaces it.
        successor, _ = participants[1]
        assert _request(successor, "acquire:retry") == ("ok", True, True, "retry", True)
        assert note.read_text() == "retry"
        assert lock_file.stat().st_ino == inode
        assert _request(participants[2][0], "acquire:contender") == ("ok", False, False, None, False)
        assert _request(successor, "release") == ("ok", None, False, None, False)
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
