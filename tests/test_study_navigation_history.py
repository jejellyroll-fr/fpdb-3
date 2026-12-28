"""Local return state and asynchronous navigation (#1730)."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.decision_identity import SourceDecisionId
from fpdb_3_legacy.study_navigation import NavigationUnavailable, Side
from fpdb_3_legacy.study_navigation_history import StudyReturnHistory, StudyViewState


def state(**changes):
    return replace(
        StudyViewState(
            profile="fixture",
            generation=0,
            mode="guided",
            question_id="question-2",
            search="c-bet",
            category_id="postflop",
            collection_id="saved-1",
            sort_key="title",
            scroll_anchor="study-3",
            scroll_offset=17,
            focus_id="panel-4",
            study_id="study-3",
            panel_id="board",
            side=Side.FIELD,
            comparison="field",
            filters={"street": ["flop"]},
        ),
        **changes,
    )


def finish(history, ticket, *, success=True, profile="fixture", generation=0):
    return history.complete(ticket, success=success, profile=profile, generation=generation)


def back(history, validate=lambda _state: None, *, profile="fixture", generation=0):
    return history.back(profile=profile, generation=generation, validate=validate)


def test_restores_all_local_state_without_sharing_mutable_filters():
    history = StudyReturnHistory("fixture")
    original = state()
    ticket = history.begin(original)
    original.filters["street"].append("turn")
    assert finish(history, ticket)
    restored = back(history)
    assert restored == state()
    with pytest.raises(NavigationUnavailable, match="no previous"):
        back(history)


def test_two_windows_do_not_accept_each_others_responses_or_share_stacks():
    first = StudyReturnHistory("fixture")
    second = StudyReturnHistory("fixture")
    first_ticket = first.begin(state())
    second_ticket = second.begin(state(mode="browse"))
    assert not finish(first, second_ticket)
    assert not finish(second, first_ticket)
    assert finish(first, first_ticket)
    assert finish(second, second_ticket)
    assert back(first).mode == "guided"
    assert back(second).mode == "browse"


def test_late_failed_and_duplicate_responses_do_not_push():
    history = StudyReturnHistory("fixture")
    old = history.begin(state())
    latest = history.begin(state(panel_id="range"))
    assert not finish(history, old)
    assert finish(history, latest, success=False)
    assert not finish(history, latest)
    with pytest.raises(NavigationUnavailable):
        back(history)


def test_profile_change_and_close_invalidate_pending_and_saved_state():
    history = StudyReturnHistory("fixture")
    assert finish(history, history.begin(state()))
    pending = history.begin(state())
    history.change_profile("other")
    assert not finish(history, pending)
    with pytest.raises(NavigationUnavailable):
        history.begin(state())
    with pytest.raises(NavigationUnavailable, match="no previous"):
        back(history, profile="other", generation=1)
    new = history.begin(state(profile="other", generation=1))
    history.close()
    assert not finish(history, new, profile="other", generation=1)
    with pytest.raises(NavigationUnavailable):
        back(history, profile="other", generation=1)


def test_return_revalidates_before_pop_and_drops_pending_response():
    history = StudyReturnHistory("fixture")
    assert finish(history, history.begin(state()))
    pending = history.begin(state())

    def reject(snapshot):
        snapshot.filters["street"].append("river")
        raise NavigationUnavailable("Panel removed")

    with pytest.raises(NavigationUnavailable, match="Panel removed"):
        back(history, reject)
    assert not finish(history, pending)
    assert back(history) == state()


def test_profile_change_during_validation_does_not_restore_old_state():
    history = StudyReturnHistory("fixture")
    assert finish(history, history.begin(state()))
    with pytest.raises(NavigationUnavailable):
        back(history, lambda _state: history.change_profile("other"))


def test_nested_navigation_returns_in_reverse_order():
    history = StudyReturnHistory("fixture")
    assert finish(history, history.begin(state()))
    assert finish(history, history.begin(state(panel_id="range")))
    assert back(history).panel_id == "range"
    assert back(history).panel_id == "board"


def test_return_preserves_exact_decision_and_cutoff():
    history = StudyReturnHistory("fixture")
    decision = SourceDecisionId("site-a", "42", "NLHE", 2, "flop", 0)
    original = state(decision=decision, cutoff="2026-01-01T10:00:00Z")
    assert finish(history, history.begin(original))
    restored = back(history)
    assert restored.decision == decision
    assert restored.decision.source_action == 0
    assert restored.cutoff == original.cutoff
