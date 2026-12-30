"""A source changed after inventory must not block or bypass preview limits."""

import hashlib
import os
from pathlib import Path

import pytest

from fpdb_3_legacy.hh_batch import engine, inventory
from fpdb_3_legacy.hh_batch.contracts import FileState, InputStatus, SourceItem


def _file(path):
    return engine._File(SourceItem(1, path, InputStatus.SUPPORTED, sha256=hashlib.sha256(b"source").hexdigest()))


def _rejected(file, reason):
    assert engine._read_source(file) is None
    assert file.state is FileState.REJECTED
    assert [finding.code for finding in file.findings] == [reason]


def test_preview_rechecks_size_limit(tmp_path, monkeypatch):
    path = tmp_path / "source.txt"
    path.write_bytes(b"source")
    file = _file(path)
    monkeypatch.setattr(inventory, "MAX_FILE_SIZE", 3)
    _rejected(file, "inventory.too_large")


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="requires POSIX FIFOs")
def test_preview_rejects_replaced_fifo_without_blocking(tmp_path, monkeypatch):
    path = tmp_path / "source.txt"
    os.mkfifo(path)
    original = Path.read_bytes

    def forbid_unbounded_read(self):
        assert self != path, "preview attempted an unbounded path read"
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", forbid_unbounded_read)
    _rejected(_file(path), "inventory.not_regular_file")


@pytest.mark.skipif(os.name == "nt", reason="replacement of an open file depends on Windows sharing flags")
def test_preview_rejects_replacement_during_read(tmp_path, monkeypatch):
    path = tmp_path / "source.txt"
    replacement = tmp_path / "replacement.txt"
    path.write_bytes(b"source")
    replacement.write_bytes(b"source")
    file = _file(path)
    original_open = os.open

    def replace_after_open(target, flags, *args, **kwargs):
        fd = original_open(target, flags, *args, **kwargs)
        if target == path:
            replacement.replace(path)
        return fd

    monkeypatch.setattr(os, "open", replace_after_open)
    _rejected(file, "inventory.source_changed")


def test_preview_rejects_changed_bytes_even_if_size_matches(tmp_path):
    path = tmp_path / "source.txt"
    path.write_bytes(b"edited")
    _rejected(_file(path), "inventory.source_changed")
