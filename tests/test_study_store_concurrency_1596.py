"""Concurrent local Study publications must not lose another writer's changes."""

import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from fpdb_3_legacy.GuiStudyLayouts import default_layout
from fpdb_3_legacy.mixed_game_studies import study_explorer_registry
from fpdb_3_legacy.research_study_layouts import StudyLayoutStore
from fpdb_3_legacy.research_study_shortcuts import StudyShortcutStore, create_shortcut
from fpdb_3_legacy.study_store_lock import study_store_lock


@pytest.mark.parametrize("kind", ["layout", "shortcut"])
def test_concurrent_publication_refuses_then_retries(tmp_path, monkeypatch, kind):
    registry = study_explorer_registry()
    study = registry.studies[0].id
    path = tmp_path / (kind + ".json")
    if kind == "layout":
        first = StudyLayoutStore(registry, path)
        second = StudyLayoutStore(registry, path)
        a = default_layout(registry, study, "First")
        b = default_layout(registry, study, "Second")
        read_method = "_entries"
    else:
        first, second = StudyShortcutStore(path), StudyShortcutStore(path)
        a = create_shortcut(registry, study, "First")
        b = create_shortcut(registry, study, "Second")
        read_method = "read"
    entered, release = Event(), Event()
    original = getattr(first, read_method)

    def paused_read():
        result = original()
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(first, read_method, paused_read)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(first.save, a)
        try:
            assert entered.wait(5)
            with pytest.raises(ValueError, match="Another instance"):
                second.save(b)
        finally:
            release.set()
        future.result(timeout=5)
    second.save(b)
    if kind == "layout":
        assert set(second.read()) == {"first", "second"}
    else:
        assert {item.id for item in second.read()} == {a.id, b.id}
    assert len(list(tmp_path.glob("*.write-lock"))) == 1


def test_process_exit_releases_store_lock(tmp_path):
    path = tmp_path / "store.json"
    code = (
        "import os, sys; from pathlib import Path; "
        "from fpdb_3_legacy.study_store_lock import study_store_lock; "
        "lock = study_store_lock(Path(sys.argv[1])); lock.__enter__(); os._exit(0)"
    )
    subprocess.run([sys.executable, "-c", code, str(path)], check=True)  # nosec B603
    with study_store_lock(path):
        assert not path.exists()
