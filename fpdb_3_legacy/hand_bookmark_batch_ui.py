"""The Hand Viewer's batch favorite actions (#973, #978).

Adds two groups to the hand context menu, kept apart so the scope is never a
surprise: the rows **selected** on screen, and **all matching results** (every
hand the current search returned, across pages). The ids are taken when the
user picks an action, so a refresh or a new import while the confirmation is
open cannot widen the batch. Removing favorites and anything over all
matching results asks first, with the count.
"""

from __future__ import annotations

import datetime
from functools import partial
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu, QMessageBox, QProgressDialog

from fpdb_3_legacy.hand_bookmark_batch import BatchAction, BatchReport, apply_batch, unique_ids
from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository
from fpdb_3_legacy.hand_review_handoff import HandoffReport, hand_off_favorites
from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("db")

#: A batch this large asks for confirmation even for a harmless action.
CONFIRM_ABOVE = 200


def _labels() -> dict[BatchAction, str]:
    return {
        BatchAction.MARK: _("Add to favorites"),
        BatchAction.UNMARK: _("Remove from favorites"),
        BatchAction.ADD_TAG: _("Add a tag…"),
        BatchAction.REMOVE_TAG: _("Remove a tag…"),
        BatchAction.SET_REVIEWED: _("Mark as reviewed"),
        BatchAction.SET_TO_REVIEW: _("Mark as to review"),
    }


def selected_hand_ids(viewer: Any) -> tuple[int, ...]:
    """The hand ids of the rows selected in the viewer's table, in the order shown."""
    selection = viewer.view.selectionModel()
    if selection is None:
        return ()
    column = viewer.colnum["HandId"]
    rows = sorted(index.row() for index in selection.selectedRows())
    model = viewer.view.model()
    return unique_ids(model.index(row, column).data() for row in rows)


def _card_filter_active(viewer: Any) -> bool:
    filters = getattr(viewer, "filters", None)
    getter = getattr(filters, "getCards", None)
    return bool(getter()) if callable(getter) else False


def add_batch_actions(menu: QMenu, viewer: Any) -> None:
    """Add the *Selected hands* and *All matching results* groups when they have hands."""
    # The card grid narrows only the rows of the page on screen, never the loaded list, so with it
    # active "all matching" would reach hands the user filtered out: only the selection is offered.
    everything = () if _card_filter_active(viewer) else unique_ids(getattr(viewer, "all_handids", ()))
    groups = (
        (_("Selected hands ({count})"), selected_hand_ids(viewer)),
        (_("All matching results ({count})"), everything),
    )
    for position, (title, ids) in enumerate(groups):
        if not ids:
            continue
        sub = QMenu(title.format(count=len(ids)), menu)  # parented, so it lives as long as the menu
        menu.addMenu(sub)
        for action, label in _labels().items():
            entry = sub.addAction(label)
            if entry is not None:
                entry.triggered.connect(partial(run_batch, viewer, ids, action, broad=position == 1))
        if position == 0:  # only hands the user selected on screen go to the solver, never the whole result set
            sub.addSeparator()
            handoff = sub.addAction(_("Export the favorites for solver review…"))
            if handoff is not None:
                handoff.triggered.connect(partial(export_favorites_for_review, viewer, ids))


def export_favorites_for_review(viewer: Any, ids: tuple[int, ...]) -> HandoffReport | None:
    """Save the review document of the selected favorites and say what was left out and why."""
    path, _filter = QFileDialog.getSaveFileName(
        viewer, _("Export hands for solver review"), "fpdb-hand-review.json", _("Hand review (*.json)")
    )
    if not path:
        return None
    try:
        report = hand_off_favorites(
            HandBookmarkRepository(viewer.db),
            ids,
            viewer.hands.get,
            Path(path),
            generated_at=datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
        )
    except OSError as exc:
        QMessageBox.warning(viewer, _("Solver review"), _("The hands could not be saved: %s") % exc)
        return None
    except Exception:  # noqa: BLE001 - nothing was sent; the favorites are untouched
        log.exception("Could not export the selected favorites for review")
        viewer.db.rollback()
        QMessageBox.warning(viewer, _("Solver review"), _("The hands could not be exported."))
        return None
    QMessageBox.information(viewer, _("Solver review"), handoff_summary(report))
    return report


def handoff_summary(report: HandoffReport) -> str:
    """What was exported and, per reason, how many selected hands were left out."""
    if not report.exported:
        lines = [_("No hand was exported.")]
    else:
        lines = [_("%(count)d hands exported to %(path)s.") % {"count": report.exported, "path": report.path}]
    lines.extend(f"  {code}: {len(hands)}" for code, hands in sorted(report.left_out.items()))
    return "\n".join(lines)


def confirm(viewer: Any, action: BatchAction, count: int, *, broad: bool) -> bool:
    """Ask before a destructive or wide batch; narrow harmless ones go straight through."""
    if not (action.destructive or broad or count > CONFIRM_ABOVE):
        return True
    text = _("{action} for {count} hands?").format(action=_labels()[action], count=count)
    if action.destructive:
        text += "\n" + _("Their notes and tag links are deleted. This cannot be undone.")
    if action is BatchAction.ADD_TAG:
        text += "\n" + _("Hands that are not favorites yet become favorites.")
    answer = QMessageBox.question(viewer, _("Favorite hands"), text)
    return answer == QMessageBox.StandardButton.Yes


def ask_tag(viewer: Any, repo: HandBookmarkRepository, action: BatchAction) -> str | None:
    """The tag to add (an existing one or a new name) or to remove; None when cancelled."""
    names = [tag.name for tag in repo.list_tags()]
    if action is BatchAction.REMOVE_TAG and not names:
        QMessageBox.information(viewer, _("Favorite hands"), _("There are no tags yet."))
        return None
    name, ok = QInputDialog.getItem(
        viewer,
        _("Favorite hands"),
        _("Tag"),
        names,
        0,
        action is BatchAction.ADD_TAG,
    )
    return name.strip() if ok and name.strip() else None


def run_batch(viewer: Any, ids: tuple[int, ...], action: BatchAction, *, broad: bool = False) -> BatchReport | None:
    """Run ``action`` over ``ids`` (a snapshot), with progress, cancel and a truthful report."""
    repo = HandBookmarkRepository(viewer.db)
    tag = None
    if action.needs_tag:
        tag = ask_tag(viewer, repo, action)
        if tag is None:
            return None
    if not confirm(viewer, action, len(ids), broad=broad):
        return None
    progress = QProgressDialog(_("Updating favorites…"), _("Cancel"), 0, len(ids), viewer)
    progress.setMinimumDuration(400)
    progress.setWindowModality(progress.windowModality().WindowModal)

    def step(done: int, _total: int) -> None:
        progress.setValue(done)

    try:
        report = apply_batch(repo, ids, action, tag=tag, should_cancel=progress.wasCanceled, progress=step)
    except Exception:  # noqa: BLE001 - nothing was attempted; say so
        log.exception("Batch %s could not start", action.value)
        viewer.db.rollback()
        QMessageBox.warning(viewer, _("Favorite hands"), _("The change could not be applied; nothing was saved."))
        return None
    finally:
        progress.close()
    refresh_after(viewer, report)
    QMessageBox.information(viewer, _("Favorite hands"), summarize(report))
    return report


def summarize(report: BatchReport) -> str:
    """What was committed, what had nothing to do, and what failed or was not tried."""
    lines = [_("{count} hands updated.").format(count=len(report.committed))]
    if report.skipped:
        lines.append(_("{count} needed no change.").format(count=len(report.skipped)))
    if report.failed:
        lines.append(_("{count} could not be saved.").format(count=len(report.failed)))
    if report.cancelled:
        lines.append(_("Cancelled: {count} hands were not changed.").format(count=len(report.not_attempted)))
    return "\n".join(lines)


def refresh_after(viewer: Any, report: BatchReport) -> None:
    """Bring the page on screen back in line with what was committed."""
    changed = {*report.committed, *report.failed}
    if not changed:
        return
    try:
        page_ids = [
            int(viewer.model.item(row, viewer.colnum["HandId"]).text()) for row in range(viewer.model.rowCount())
        ]
        # The hands a batch touched are read again with their tags, note presence and
        # review state, not only their favorite mark, so the Annotations column of
        # #976 tells the truth after a batch as it does after a single edit.
        viewer.refresh_annotations([hand_id for hand_id in changed if hand_id in page_ids])
        viewer._refresh_filtered_population()
    except Exception:  # noqa: BLE001 - the data is saved; only the view is stale
        log.exception("Could not refresh the hand list after a batch")
        viewer.db.rollback()
