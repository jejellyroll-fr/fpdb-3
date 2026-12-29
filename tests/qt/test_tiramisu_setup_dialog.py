"""Setup is never started by selection or by opening the consent dialog."""

from threading import Event

import pytest

from fpdb_3_legacy.tiramisu import env_setup, installs, manager, settings, setup_dialog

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
