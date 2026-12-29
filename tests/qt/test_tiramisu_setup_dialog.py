"""Setup is never started by selection or by opening the consent dialog."""

from threading import Event
from types import SimpleNamespace

import pytest

from fpdb_3_legacy.tiramisu import env_setup, installs, manager, settings, setup_dialog, window

pytestmark = pytest.mark.qt


def test_setup_requires_trust_and_current_selection(qtbot, tmp_path, monkeypatch):
    plan = env_setup.SetupPlan(tmp_path, tmp_path / "python", tmp_path / "uv", "hash", "1.0", "missing", ("uv", "sync"))
    calls = []
    selected = [False]
    monkeypatch.setattr(env_setup, "execute_setup", lambda *_args, **kwargs: calls.append(kwargs["confirmed"]) or True)
    dialog = setup_dialog.SetupDialog(plan, lambda: selected[0])
    qtbot.addWidget(dialog)
    dialog.show()
    assert not dialog.start.isEnabled()
    dialog._start()
    assert calls == []
    dialog.trust.setChecked(True)
    dialog._start()
    assert calls == [] and "changed" in dialog.status.text()
    selected[0] = True
    dialog.trust.setChecked(False)
    dialog.trust.setChecked(True)
    dialog._start()
    qtbot.waitUntil(lambda: dialog.changed)
    assert calls == [True]


def test_cancel_waits_for_rollback(qtbot, tmp_path, monkeypatch):
    entered, finish = Event(), Event()

    def execute(_plan, **kwargs):
        entered.set()
        finish.wait(timeout=5)
        assert kwargs["cancelled"]()
        raise env_setup.SetupCancelled("restored")

    monkeypatch.setattr(env_setup, "execute_setup", execute)
    plan = env_setup.SetupPlan(tmp_path, tmp_path / "python", tmp_path / "uv", "hash", "1.0", "missing", ("uv",))
    dialog = setup_dialog.SetupDialog(plan, lambda: True)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.trust.setChecked(True)
    dialog._start()
    qtbot.waitUntil(entered.is_set)
    dialog.reject()
    assert dialog.isVisible()
    finish.set()
    qtbot.waitUntil(lambda: not dialog.isVisible())


def test_manager_offers_setup_only_for_explicitly_selected_source(qtbot, tmp_path):
    widget = manager.BuildManager(visible=True)
    qtbot.addWidget(widget)
    source = settings.RegisteredInstallation("source", str(tmp_path / "source"), kind=installs.SOURCE)
    release = settings.RegisteredInstallation("release", str(tmp_path / "release"), kind=installs.PACKAGED)
    widget.set_records({"source": source, "release": release}, {}, {})
    assert not widget.setup_button.isEnabled()
    widget.source_list.setCurrentRow(0)
    assert widget.setup_button.isEnabled()
    widget.packaged_list.setCurrentRow(0)
    assert not widget.setup_button.isEnabled()
    widget.source_list.setCurrentRow(0)
    widget.set_scanning(True, "Scanning")
    assert not widget.setup_button.isEnabled()


def test_setup_refresh_updates_only_assigned_panels(tmp_path, monkeypatch):
    root = tmp_path / "source"
    record = settings.RegisteredInstallation("source", str(root), kind=installs.SOURCE)
    result = installs.missing(root)
    shown, refreshed = [], []
    panel = SimpleNamespace(show_installation=shown.append)
    other = SimpleNamespace(show_installation=lambda _: pytest.fail("Unrelated panel refreshed"))
    launcher = SimpleNamespace(
        settings=SimpleNamespace(installations={"source": record}, selections={"release": "source"}),
        panels={"release": panel, "development": other}, _selection_generation={"release": 0},
        _manager_inspections={}, _refresh_manager=lambda: None, refresh_states=lambda: refreshed.append(True),
        _run=lambda _work, done: done(result),
    )
    window.LauncherWindow._refresh_setup_installation(launcher, "source", root)
    assert shown == [result] and refreshed == [True]
    assert launcher._selection_generation["release"] == 1
