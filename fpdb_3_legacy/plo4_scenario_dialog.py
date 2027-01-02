"""Explicit, local-only scenario review from the paused Replayer."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox

from fpdb_3_legacy.i18n import gettext as _
from fpdb_3_legacy.plo4_closing_prefix import extract_closing_prefix
from fpdb_3_legacy.plo4_scenario_review import ScenarioRefusal, load_scenario


def finding_text(review):
    """Keep observed facts separate from model-dependent estimates."""
    return _(
        "PLO4 closing flop call — conditional model scenario\n"
        "Observed gross pot: {gross:.2f} BB\nCall: {call:.2f} BB\n"
        "Modeled net pot: {net:.2f} BB\nBreak-even share: {break_even:.2%}\n"
        "Modeled equity: {equity:.2%}\nIncremental call vs fold: {ev:+.4f} BB\n"
        "Model: {revision}\nModel SHA-256: {digest}\n"
        "This scenario depends on the supplied ranges and rake assumptions. "
        "It does not establish an opponent's cards or certify a strategy."
    ).format(
        gross=float(review.gross_pot_bb),
        call=float(review.call_bb),
        net=review.net_pot_bb,
        break_even=review.break_even,
        equity=review.equity,
        ev=review.call_ev_bb,
        revision=review.model_revision,
        digest=review.model_sha256,
    )


def scenario_refusal_message(reason):
    """Explain a refusal without displaying private input or file paths."""
    messages = {
        "unpriced_result": _("The scenario has no priced result. No finding was saved."),
        "missing_result": _("The scenario result is missing. Choose a complete bundle."),
        "stale_prefix": _("The scenario belongs to a different or outdated decision. Choose a matching bundle."),
        "result_binding_mismatch": _("The result does not match the supplied model and decision."),
        "oversized_bundle": _("The scenario bundle exceeds the supported size limit."),
        "invalid_key": _("The local export key is invalid."),
        "selection_changed": _("The selected hand or decision changed. Open the scenario again."),
        "decision_unavailable": _("The matching decision is no longer available."),
    }
    return messages.get(reason, _("The scenario could not be validated. No finding was saved."))


def _warn_scenario_error(owner, exc):
    if isinstance(exc, ScenarioRefusal):
        message = scenario_refusal_message(str(exc))
    elif isinstance(exc, OSError):
        message = _("The selected scenario or key could not be read.")
    else:
        message = _("The scenario could not be matched or saved. Review it again.")
    QMessageBox.warning(owner, _("PLO4 scenario"), message)


def _same_hand(owner, hand, hand_id):
    return owner.shared_hand is hand and owner.current_hand_id() == hand_id and not owner.review_pane.dirty


def _still_selected(owner, hand, hand_id, hero, key, public, target):
    context = owner.replay_context()
    return (
        _same_hand(owner, hand, hand_id)
        and context is not None
        and context.next_action is not None
        and context.next_action.action_no == target.action_no
        and extract_closing_prefix(hand, hero=hero, key=key).public == public
    )


def _choose_inputs(owner):
    bundle, _filter = QFileDialog.getOpenFileName(owner, _("Choose a local scenario bundle"), "", "JSON (*.json)")
    if not bundle:
        return None
    key_path, _filter = QFileDialog.getOpenFileName(owner, _("Choose the local export key"), "", _("All files (*)"))
    return (bundle, key_path) if key_path else None


def _read_key(path):
    with Path(path).open("rb") as stream:
        key = stream.read(4097)
    if not 16 <= len(key) <= 4096:
        raise ScenarioRefusal("invalid_key")
    return key


def _target_action(owner, hero, public):
    return next(
        (item for item in owner.replay_contexts.stream
         if item.street == "FLOP" and item.actor == hero
         and item.street_action_no == public["flop_action_index"] + 1),
        None,
    )


def _seek_target(owner, hand, hand_id, hero, target):
    return _same_hand(owner, hand, hand_id) and target is not None and owner.seek_before_action(target.action_no, hero)


def _can_save(owner, hand, hand_id, hero, key, public, target, bundle, review):
    return _still_selected(owner, hand, hand_id, hero, key, public, target) and load_scenario(Path(bundle), public) == review


def _load_review(owner, hand, hand_id, hero, bundle, key_path):
    # File dialogs run a nested event loop and can change the active hand.
    if not _same_hand(owner, hand, hand_id):
        raise ScenarioRefusal("selection_changed")
    key = _read_key(key_path)
    public = extract_closing_prefix(hand, hero=hero, key=key).public
    return key, public, load_scenario(Path(bundle), public)


def _refresh_saved(owner, pane, hand_id):
    try:
        pane.refresh()
        pane.annotations_changed.emit(hand_id)
    except Exception:  # noqa: BLE001 - the note has already been committed
        QMessageBox.warning(owner, _("PLO4 scenario"), _("The finding was saved, but the review could not be refreshed."))


def _save_finding(repo, hand_id, expected, finding):
    try:
        repo.append_note_if_unchanged(hand_id, expected, finding)
    except OSError as exc:
        raise RuntimeError("finding_save_failed") from exc


def _restore_frame_if_current(owner, hand, hand_id, target, original_frame):
    if owner.shared_hand is not hand or owner.current_hand_id() != hand_id:
        return
    context = owner.replay_context()
    if context is not None and context.next_action is not None and context.next_action.action_no == target.action_no:
        owner._seek_slider(original_frame)


def review_scenario(owner):
    """Pause, bind the selected file to this hand, then ask before saving."""
    hand, hand_id, hero = owner.shared_hand, owner.shared_hand_id, owner.Heroes
    pane = owner.review_pane
    if hand is None or hand_id is None or pane.repo is None:
        return
    if pane.dirty:
        QMessageBox.warning(owner, _("PLO4 scenario"), _("Finish the current review draft first."))
        return
    owner._pause_playback()
    inputs = _choose_inputs(owner)
    if inputs is None:
        return
    bundle, key_path = inputs
    original_frame = owner._frame_on_screen()
    sought = saved = False
    try:
        key, public, review = _load_review(owner, hand, hand_id, hero, bundle, key_path)
        target = _target_action(owner, hero, public)
        if not _seek_target(owner, hand, hand_id, hero, target):
            raise ScenarioRefusal("decision_unavailable")
        sought = True
        bookmark = pane.repo.get(hand_id)
        expected = bookmark.note if bookmark else None
        finding = finding_text(review)
        prompt = QMessageBox(owner)
        prompt.setWindowTitle(_("Review PLO4 finding"))
        prompt.setTextFormat(Qt.TextFormat.PlainText)
        prompt.setText(finding)
        prompt.setInformativeText(_("Append this finding to the private note for this hand?"))
        prompt.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        prompt.setDefaultButton(QMessageBox.StandardButton.No)
        if prompt.exec() != QMessageBox.StandardButton.Yes:
            return
        if not _can_save(owner, hand, hand_id, hero, key, public, target, bundle, review):
            raise ScenarioRefusal("selection_changed")
        _save_finding(pane.repo, hand_id, expected, finding)
        saved = True
        _refresh_saved(owner, pane, hand_id)
    except (ValueError, OSError, StopIteration) as exc:
        _warn_scenario_error(owner, exc)
    except Exception:  # noqa: BLE001 - database and Qt boundary
        QMessageBox.warning(owner, _("PLO4 scenario"), _("The finding could not be saved."))
    finally:
        if sought and not saved:
            _restore_frame_if_current(owner, hand, hand_id, target, original_frame)
