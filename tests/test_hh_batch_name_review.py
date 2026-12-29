"""Desktop name review must invalidate approval and revalidate a reduced batch."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from fpdb_3_legacy import hh_batch_dialog as dialog_module
from fpdb_3_legacy.hh_batch.contracts import (
    BatchReport,
    FileResult,
    FileState,
    InputStatus,
    PreviewResult,
    Profile,
    SourceItem,
)

pytestmark = pytest.mark.qt


class Answers:  # pylint: disable=invalid-name  # Qt-compatible method names
    class ButtonRole:
        AcceptRole = 1
        ActionRole = 2
        DestructiveRole = 3

    class StandardButton:
        Cancel = 4
        Yes = 5

    responses = []

    def __init__(self, _parent):
        self.buttons = []
        self.selected = None

    def setWindowTitle(self, _title):
        pass

    def setText(self, _text):
        pass

    def addButton(self, text, *_args):
        button = object()
        self.buttons.append((text, button))
        return button

    def exec(self):
        choice = self.responses.pop(0)
        self.selected = next((button for text, button in self.buttons if text == choice), None)

    def clickedButton(self):
        return self.selected

    def standardButton(self, _button):
        return self.StandardButton.Cancel if self.selected is None else 0

    @staticmethod
    def question(*_args):
        return Answers.StandardButton.Yes


@pytest.mark.parametrize(
    ("answers", "remaining"),
    [
        (["Accept all"], None),
        (["Review each", "Include", "Include"], None),
        (["Review each", "Skip", "Include"], ["second.txt"]),
        (["Review each", "Skip", "Skip"], []),
        (["Review each", "Include", None], None),
    ],
)
def test_name_review_rebuilds_only_after_skips(qtbot, monkeypatch, answers, remaining):
    dialog = dialog_module.HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    paths = [Path("first.txt"), Path("second.txt")]
    dialog.inputs.addItems(["folder"])
    dialog._preview = PreviewResult(
        report=BatchReport(Profile.CONTRIBUTOR, tuple(
            FileResult(i, FileState.VALIDATED, f"history-{i}.txt", hands=1) for i in range(2)
        )),
        items=tuple(SourceItem(i, path, InputStatus.SUPPORTED) for i, path in enumerate(paths)),
    )
    dialog.approve.setChecked(True)
    Answers.responses = list(answers)
    monkeypatch.setattr(dialog_module, "QMessageBox", Answers)
    start = Mock()
    monkeypatch.setattr(dialog, "_start_preview", start)

    dialog._review_names()

    if remaining is None:
        assert dialog._preview is not None
        start.assert_not_called()
    else:
        assert dialog._preview is None
        assert not dialog.approve.isChecked()
        assert [dialog.inputs.item(i).text() for i in range(dialog.inputs.count())] == remaining
        assert start.call_count == bool(remaining)
