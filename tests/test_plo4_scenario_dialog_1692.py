"""Confirmation and stale-selection controls without a live GUI."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import plo4_scenario_dialog as dialog
from fpdb_3_legacy.plo4_scenario_review import ScenarioRefusal
from tests.test_plo4_scenario_review_1692 import FIXTURE, bundle_for


@pytest.fixture
def public():
    return json.loads(FIXTURE.read_text())["decisions"][0]


@pytest.mark.parametrize(("confirm", "changed", "writes"), [(False, False, 0), (True, False, 1), (True, True, 0)])
def test_finding_requires_confirmation_and_same_selection(public, tmp_path, monkeypatch, confirm, changed, writes):  # noqa: C901
    bundle, key = tmp_path / "bundle.json", tmp_path / "key"
    bundle.write_text(json.dumps(bundle_for(public)))
    key.write_bytes(b"synthetic-key-123456789")
    saved = []
    restored = []
    repo = SimpleNamespace(get=lambda _id: None, append_note_if_unchanged=lambda *args: saved.append(args))
    pane = SimpleNamespace(
        repo=repo, dirty=False, refresh=lambda: None, annotations_changed=SimpleNamespace(emit=lambda _id: None)
    )
    action = SimpleNamespace(street="FLOP", actor="Hero", street_action_no=public["flop_action_index"] + 1, action_no=8)
    owner = SimpleNamespace(
        shared_hand=object(),
        shared_hand_id=1,
        Heroes="Hero",
        review_pane=pane,
        _pause_playback=lambda: None,
        current_hand_id=lambda: 2 if changed else 1,
        _frame_on_screen=lambda: 3,
        _seek_slider=restored.append,
        replay_contexts=SimpleNamespace(stream=[action]),
        seek_before_action=lambda *_args: True,
        replay_context=lambda: SimpleNamespace(next_action=action),
    )
    monkeypatch.setattr(dialog, "extract_closing_prefix", lambda *_args, **_kwargs: SimpleNamespace(public=public))
    files = iter((str(bundle), str(key)))
    monkeypatch.setattr(dialog, "QFileDialog", SimpleNamespace(getOpenFileName=lambda *_a, **_k: (next(files), "")))

    prompt = MagicMock()
    prompt.StandardButton = SimpleNamespace(Yes=1, No=2)
    prompt.return_value.exec.return_value = 1 if confirm else 2
    monkeypatch.setattr(dialog, "QMessageBox", prompt)
    dialog.review_scenario(owner)
    assert len(saved) == writes
    assert restored == ([3] if not confirm else [])
    if saved:
        assert saved[0][0:2] == (1, None)
        assert "conditional model scenario" in saved[0][2]


def test_selection_changed_during_file_picker_never_seeks_another_hand(monkeypatch):
    state = {"hand_id": 1}
    seek = MagicMock()
    extract = MagicMock()
    owner = SimpleNamespace(
        shared_hand=object(), shared_hand_id=1, Heroes="Hero",
        review_pane=SimpleNamespace(repo=object(), dirty=False),
        _pause_playback=lambda: None, _frame_on_screen=lambda: 3,
        current_hand_id=lambda: state["hand_id"], seek_before_action=seek,
    )

    def choose(_owner):
        state["hand_id"] = 2
        return ("unused.json", "unused.key")

    monkeypatch.setattr(dialog, "_choose_inputs", choose)
    monkeypatch.setattr(dialog, "extract_closing_prefix", extract)
    warning = MagicMock()
    monkeypatch.setattr(dialog, "QMessageBox", warning)
    dialog.review_scenario(owner)
    seek.assert_not_called()
    extract.assert_not_called()
    warning.warning.assert_called_once()


@pytest.mark.parametrize("reason", ["unpriced_result", "missing_result", "stale_prefix", "selection_changed"])
def test_refusal_explains_the_problem_without_saving(monkeypatch, reason):
    repo = MagicMock()
    owner = SimpleNamespace(
        shared_hand=object(), shared_hand_id=1, Heroes="Hero",
        review_pane=SimpleNamespace(repo=repo, dirty=False),
        _pause_playback=lambda: None, _frame_on_screen=lambda: 3,
    )
    monkeypatch.setattr(dialog, "_choose_inputs", lambda _: ("private.json", "private.key"))

    def refuse(*_args):
        raise ScenarioRefusal(reason)

    monkeypatch.setattr(dialog, "_load_review", refuse)
    prompt = MagicMock()
    monkeypatch.setattr(dialog, "QMessageBox", prompt)
    dialog.review_scenario(owner)
    assert prompt.warning.call_args.args[2] == dialog.scenario_refusal_message(reason)
    assert "private" not in prompt.warning.call_args.args[2]
    repo.append_note_if_unchanged.assert_not_called()


@pytest.mark.parametrize("failure", ["write", "refresh", "navigation"])
def test_finding_failure_preserves_current_state(monkeypatch, failure):
    target = SimpleNamespace(action_no=8)
    review = object()
    repo = MagicMock()
    pane = SimpleNamespace(repo=repo, dirty=False, refresh=MagicMock(), annotations_changed=MagicMock())
    seek_back = MagicMock()
    current = {"action": target}
    owner = SimpleNamespace(
        shared_hand=object(), shared_hand_id=1, Heroes="Hero", review_pane=pane,
        _pause_playback=lambda: None, _frame_on_screen=lambda: 3, _seek_slider=seek_back,
        current_hand_id=lambda: 1, replay_context=lambda: SimpleNamespace(next_action=current["action"]),
    )
    monkeypatch.setattr(dialog, "_choose_inputs", lambda _: ("bundle", "key"))
    monkeypatch.setattr(dialog, "_load_review", lambda *_: (b"key", {}, review))
    monkeypatch.setattr(dialog, "_target_action", lambda *_: target)
    monkeypatch.setattr(dialog, "_seek_target", lambda *_: True)
    monkeypatch.setattr(dialog, "_can_save", lambda *_: failure != "navigation")
    monkeypatch.setattr(dialog, "finding_text", lambda _: "finding")
    prompt = MagicMock()
    prompt.StandardButton = SimpleNamespace(Yes=1, No=2)
    prompt.StandardButton.Yes = 1
    prompt.return_value.exec.return_value = 1
    if failure == "write":
        repo.append_note_if_unchanged.side_effect = OSError("write failed")
    elif failure == "refresh":
        pane.refresh.side_effect = RuntimeError("refresh failed")
    else:
        current["action"] = SimpleNamespace(action_no=9)
    monkeypatch.setattr(dialog, "QMessageBox", prompt)
    dialog.review_scenario(owner)
    if failure == "write":
        repo.append_note_if_unchanged.assert_called_once()
        seek_back.assert_called_once_with(3)
        assert "could not be saved" in prompt.warning.call_args.args[2]
    elif failure == "refresh":
        repo.append_note_if_unchanged.assert_called_once()
        seek_back.assert_not_called()
        assert "was saved" in prompt.warning.call_args.args[2]
    else:
        repo.append_note_if_unchanged.assert_not_called()
        seek_back.assert_not_called()
