"""Confirmation and stale-selection controls without a live GUI."""

import json
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import plo4_scenario_dialog as dialog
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

    class Prompt:
        StandardButton = SimpleNamespace(Yes=1, No=2)

        def __init__(self, _owner):
            pass

        def setWindowTitle(self, _value):
            pass

        def setTextFormat(self, _value):
            pass

        def setText(self, _value):
            pass

        def setInformativeText(self, _value):
            pass

        def setStandardButtons(self, _value):
            pass

        def setDefaultButton(self, _value):
            pass

        def exec(self):
            return self.StandardButton.Yes if confirm else self.StandardButton.No

        @staticmethod
        def warning(*_args):
            pass

    monkeypatch.setattr(dialog, "QMessageBox", Prompt)
    dialog.review_scenario(owner)
    assert len(saved) == writes
    assert restored == ([3] if not confirm else [])
    if saved:
        assert saved[0][0:2] == (1, None)
        assert "conditional model scenario" in saved[0][2]
