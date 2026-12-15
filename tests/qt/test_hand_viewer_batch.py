"""Hand Viewer batch favorite actions: scope, confirmation and truthful reports (#973, #978)."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtWidgets import QMenu, QMessageBox

from fpdb_3_legacy import hand_bookmark_batch_ui as batch_ui
from fpdb_3_legacy.hand_bookmark_batch import BatchAction
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from tests.qt.test_hand_viewer_favorites import _flags, database, viewer  # noqa: F401  # pylint: disable=unused-import

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]


@pytest.fixture
def boxes(monkeypatch):
    """Answer the dialogs: questions per ``answers``, information is recorded."""
    log: dict[str, Any] = {"questions": [], "info": [], "answer": QMessageBox.StandardButton.Yes}
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **_k: (log["questions"].append(a[2]), log["answer"])[1])
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **_k: log["info"].append(a[2]))
    return log


def test_the_menu_groups_selected_and_all_matching_hands(viewer) -> None:  # noqa: F811
    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    viewer.all_handids = [first, second, 999999]
    viewer.view.selectRow(0)
    menu = QMenu()

    batch_ui.add_batch_actions(menu, viewer)

    titles = [a.text() for a in menu.actions()]
    assert titles == ["Selected hands (1)", "All matching results (3)"]
    assert [a.text() for a in menu.actions()[0].menu().actions()][:2] == ["Add to favorites", "Remove from favorites"]


def test_a_batch_over_the_selection_marks_only_those_rows(viewer, boxes) -> None:  # noqa: F811
    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    viewer.view.selectRow(1)
    ids = batch_ui.selected_hand_ids(viewer)
    assert ids == (second,)

    report = batch_ui.run_batch(viewer, ids, BatchAction.MARK)

    assert report is not None and report.committed == [second]
    assert HandBookmarkRepository(viewer.db).marked_hand_ids() == [second]
    assert _flags(viewer) == ["AI SD", "★ AI SD"]
    assert boxes["questions"] == []  # a narrow, harmless batch is not interrupted
    assert boxes["info"] == ["1 hands updated."]


def test_all_matching_results_and_unmarking_ask_first(viewer, boxes) -> None:  # noqa: F811
    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    boxes["answer"] = QMessageBox.StandardButton.No

    assert batch_ui.run_batch(viewer, (first, second), BatchAction.MARK, broad=True) is None
    assert HandBookmarkRepository(viewer.db).marked_hand_ids() == []
    assert "2 hands" in boxes["questions"][0]

    HandBookmarkRepository(viewer.db).mark(first)
    assert batch_ui.run_batch(viewer, (first,), BatchAction.UNMARK) is None
    assert "cannot be undone" in boxes["questions"][1]
    assert HandBookmarkRepository(viewer.db).is_marked(first)


def test_a_failed_hand_is_reported_not_called_a_success(viewer, boxes) -> None:  # noqa: F811
    first, _second = viewer.hand_ids
    viewer.reload_hands([first])

    report = batch_ui.run_batch(viewer, (first, 999999), BatchAction.MARK)

    assert report is not None and report.committed == [first] and list(report.failed) == [999999]
    assert boxes["info"] == ["1 hands updated.\n1 could not be saved."]
    assert _flags(viewer) == ["★ AI SD"]


def test_the_all_matching_group_is_withheld_while_the_card_grid_filters(viewer) -> None:  # noqa: F811
    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    viewer.all_handids = [first, second]
    viewer.view.selectRow(0)
    viewer.filters.getCards.return_value = {"AKs": True}
    menu = QMenu()

    batch_ui.add_batch_actions(menu, viewer)

    titles = [a.text() for a in menu.actions()]
    assert titles == ["Selected hands (1)"]


@pytest.mark.usefixtures("boxes")
def test_only_the_selection_can_be_sent_for_solver_review(viewer, monkeypatch, tmp_path) -> None:  # noqa: F811
    from PySide6.QtWidgets import QFileDialog

    first, second = viewer.hand_ids
    viewer.reload_hands([first, second])
    viewer.all_handids = [first, second]
    viewer.view.selectRow(0)
    menu = QMenu()
    batch_ui.add_batch_actions(menu, viewer)
    selected, everything = (a.menu() for a in menu.actions())
    assert "Export the favorites for solver review…" in [a.text() for a in selected.actions()]
    assert "Export the favorites for solver review…" not in [a.text() for a in everything.actions()]

    sent: list[Any] = []
    monkeypatch.setattr(batch_ui, "hand_off_favorites", lambda _repo, ids, *_a, **_k: sent.append(tuple(ids)) or None)
    monkeypatch.setattr(batch_ui, "handoff_summary", lambda _r: "done")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(tmp_path / "r.json"), ""))
    batch_ui.export_favorites_for_review(viewer, batch_ui.selected_hand_ids(viewer))

    assert sent == [(first,)]  # the selected row only, not the other hand on the page
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: ("", ""))
    batch_ui.export_favorites_for_review(viewer, (first,))
    assert sent == [(first,)]  # cancelling the dialog sends nothing
