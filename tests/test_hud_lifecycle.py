"""HUD ownership and per-launch notification isolation."""

import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from fpdb_3_legacy.hud_lifecycle import HUD_TOKEN_ENV, decode_hand, encode_hand, owns_hud


def test_only_the_child_holding_this_launch_lock_is_owned():
    process = SimpleNamespace(pid=123, poll=lambda: None)
    owner = "session='abc' role='hud' pid=456 ppid=123"
    assert owns_hud(process, owner, "abc")
    assert owns_hud(process, "session='abc' role='hud' pid=123 ppid=1", "abc")
    assert not owns_hud(process, owner, "other")
    assert not owns_hud(process, "session='abc' role='hud' pid=999 ppid=1", "abc")
    assert not owns_hud(process, None, "abc")
    process.poll = lambda: 7
    assert not owns_hud(process, owner, "abc")


def test_notification_cannot_be_consumed_by_another_hud():
    message = encode_hand(1234, "launch-a")
    assert decode_hand(message, "launch-a") == "1234"
    assert decode_hand(message, "launch-b") is None
    assert decode_hand(message, None) is None
    assert decode_hand("1234", "launch-a") is None
    assert decode_hand(encode_hand(1234, None), None) == "1234"
    assert decode_hand("launch-a:not-a-hand", "launch-a") is None


def test_real_zmq_receiver_rejects_other_launches(qapp, monkeypatch):
    from fpdb_3_legacy.hud_ipc import ZMQReceiver
    from fpdb_3_legacy.Importer import ZMQSender

    assert qapp is not None
    with socket.socket() as available:
        available.bind(("127.0.0.1", 0))
        port = str(available.getsockname()[1])
    monkeypatch.setenv(HUD_TOKEN_ENV, "launch-a")
    monkeypatch.delenv("FPDB_HUD_NOTIFY", raising=False)
    receiver = ZMQReceiver(port)
    sender = ZMQSender(port)
    received = []
    receiver.message_received.connect(received.append)
    try:
        sender.send_hand_id(10, "launch-b")
        sender.send_hand_id(11, "launch-a")
        deadline = time.monotonic() + 5
        while not received and time.monotonic() < deadline:
            receiver.process_message()
        assert received == ["11"]
    finally:
        sender.close()
        receiver.close()


def test_real_child_lock_and_crash_are_isolated(tmp_path):
    import pytest

    from fpdb_3_legacy.interlocks import (
        SingleInstanceError,
        acquire_hud_instance_lock,
        owner_file_path,
        read_lock_owner,
    )

    name = "fpdb-test-hud-" + uuid.uuid4().hex
    ready = tmp_path / "ready"
    script = """
import os, sys, time
from pathlib import Path
from fpdb_3_legacy.interlocks import acquire_hud_instance_lock
lock = acquire_hud_instance_lock(
    f"session='test' role='hud' pid={os.getpid()} ppid={os.getppid()}", sys.argv[1]
)
Path(sys.argv[2]).touch()
time.sleep(30)
"""
    with subprocess.Popen([sys.executable, "-c", script, name, str(ready)]) as child:  # nosec B603  # nosemgrep
        try:
            deadline = time.monotonic() + 10
            while not ready.exists() and child.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            assert ready.exists()
            assert owns_hud(child, read_lock_owner(name), "test")
            with pytest.raises(SingleInstanceError):
                acquire_hud_instance_lock("other", name)
            child.kill()
            child.wait(timeout=5)
            assert not owns_hud(child, read_lock_owner(name), "test")
            replacement = acquire_hud_instance_lock("replacement", name)
            replacement.release()
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
            Path(owner_file_path(name)).unlink(missing_ok=True)
