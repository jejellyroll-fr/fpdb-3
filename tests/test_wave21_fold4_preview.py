"""Business gates for the experimental, read-only Fold-to-4Bet preview."""

from dataclasses import replace

import pytest

from tools.fold4_recovery_preview import BASE_REVISION, FIX_REVISION, Evidence, Verdict, preview, preview_many


@pytest.fixture
def pair():
    old = Evidence(
        identity=("PokerStars", "99000000145", "BTN"),
        source_sha256="a" * 64,
        actions=((0, "CO", "raises", (3, 3, 0), False), (1, "BTN", "raises", (9, 9, 0), False)),
        complete=True,
        action_format="canonical-v1",
        flags=(1, 1),
        revision=BASE_REVISION,
    )
    return old, replace(old, flags=(0, 0), revision=FIX_REVISION)


def test_preview_is_repeatable_and_binds_all_evidence(pair):
    old, fresh = pair
    result = preview(old, fresh)
    assert result.verdict == Verdict.RECALCULABLE
    assert result == preview(old, fresh)
    assert old.flags == (1, 1) and fresh.flags == (0, 0)
    assert preview(replace(old, flags=(1, 0)), fresh).verdict == Verdict.RECALCULABLE
    assert preview(replace(old, flags=(1, 0)), fresh).evidence_digest != result.evidence_digest
    assert preview(old, replace(fresh, source_sha256="d" * 64)).verdict == Verdict.UNKNOWN


def test_cache_only_is_not_a_stored_fact_repair(pair):
    old, fresh = pair
    old = replace(old, flags=fresh.flags)
    assert preview(old, fresh, cache_matches=False).verdict == Verdict.CACHE_ONLY
    assert preview(old, fresh, cache_matches=True).verdict == Verdict.HEALTHY
    assert preview(old, fresh).verdict == Verdict.HEALTHY


@pytest.mark.parametrize(
    ("changes", "verdict"),
    [
        ({"identity": ("PokerStars", "99000000147", "BTN")}, Verdict.UNKNOWN),
        ({"source_sha256": None}, Verdict.UNKNOWN),
        ({"source_sha256": "d" * 64}, Verdict.UNKNOWN),
        ({"actions": None}, Verdict.REIMPORT),
        ({"actions": ()}, Verdict.REIMPORT),
        ({"complete": False}, Verdict.REIMPORT),
        ({"action_format": "legacy-action-id"}, Verdict.REIMPORT),
        (
            {"actions": ((0, "CO", "raises", (3, 3, 0), False), (2, "BTN", "raises", (9, 9, 0), False))},
            Verdict.REIMPORT,
        ),
        ({"actions": ((0, "CO", "raises", (3, 3, 0), False), (1, "SB", "raises", (9, 9, 0), False))}, Verdict.UNKNOWN),
        ({"flags": (None, 0)}, Verdict.UNKNOWN),
        ({"flags": (0, 1)}, Verdict.UNKNOWN),
        ({"flags": (True, 1)}, Verdict.UNKNOWN),
        ({"flags": (0, 0)}, Verdict.HEALTHY),
    ],
)
def test_insufficient_or_changed_evidence(pair, changes, verdict):
    old, fresh = pair
    assert preview(replace(old, **changes), fresh).verdict == verdict


def test_wrong_direction_and_nonzero_replay_are_not_repairable(pair):
    old, fresh = pair
    assert preview(replace(old, flags=(0, 0)), replace(fresh, flags=(1, 0))).verdict == Verdict.UNKNOWN
    assert preview(old, replace(fresh, flags=(1, 0))).verdict == Verdict.UNKNOWN
    assert preview(old, None).verdict == Verdict.UNKNOWN
    assert preview(replace(old, revision="d" * 40), fresh).verdict == Verdict.UNKNOWN
    assert preview(old, replace(fresh, revision="unknown")).verdict == Verdict.UNKNOWN
    assert preview(replace(old, flags=fresh.flags, revision="d" * 40), fresh).verdict == Verdict.UNKNOWN


def test_duplicate_and_missing_crosswalks_fail_closed(pair):
    old, fresh = pair
    assert preview_many((old,), (fresh,))[0].verdict == Verdict.RECALCULABLE
    assert all(r.verdict == Verdict.UNKNOWN for r in preview_many((old, old), (fresh,)))
    assert preview_many((old,), (fresh, fresh))[0].verdict == Verdict.UNKNOWN
    assert preview_many((old,), ())[0].verdict == Verdict.UNKNOWN


def test_invalid_amount_cannot_produce_a_candidate(pair):
    old, fresh = pair
    invalid = ((0, "CO", "raises", ("not-a-number", 3, 0), False),)
    assert preview(replace(old, actions=invalid), replace(fresh, actions=invalid)).verdict == Verdict.REIMPORT
