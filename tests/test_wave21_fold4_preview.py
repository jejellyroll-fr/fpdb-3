"""Business gates for the experimental, read-only Fold-to-4Bet preview."""

from dataclasses import replace
from hashlib import sha256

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
    valid = preview_many((old,), (fresh,))
    duplicate = preview_many((old,), (fresh, fresh))
    missing = preview_many((old,), ())
    extra = replace(fresh, identity=("PokerStars", "99000000146", "BTN"))
    extended = preview_many((old,), (fresh, extra))
    assert valid.rows[0].verdict == Verdict.RECALCULABLE
    assert all(r.verdict == Verdict.UNKNOWN for r in preview_many((old, old), (fresh,)).rows)
    assert duplicate.rows[0].verdict == missing.rows[0].verdict == Verdict.UNKNOWN
    assert duplicate.duplicate_fresh == (fresh.identity,)
    assert extended.extra_fresh == (extra.identity,)
    assert (
        len({valid.evidence_digest, duplicate.evidence_digest, missing.evidence_digest, extended.evidence_digest}) == 4
    )


def test_invalid_amount_cannot_produce_a_candidate(pair):
    old, fresh = pair
    invalid = ((0, "CO", "raises", ("not-a-number", 3, 0), False),)
    assert preview(replace(old, actions=invalid), replace(fresh, actions=invalid)).verdict == Verdict.REIMPORT


@pytest.mark.parametrize("kind", ["both", "straddle", "button blind", "secondsb"])
def test_forced_posts_are_preserved(pair, kind):
    old, fresh = pair
    actions = ((0, "CO", kind, (10, 10, 0), False),)
    assert preview(replace(old, actions=actions), replace(fresh, actions=actions)).verdict == Verdict.RECALCULABLE


@pytest.mark.parametrize(
    "actions",
    [
        ((0, "CO"),),
        ((0, "CO", "raises", (1, 1, 0), False, "extra"),),
        ((0, "CO", [], (1, 1, 0), False),),
        ((0, 42, "raises", (1, 1, 0), False),),
        ((0, " ", "raises", (1, 1, 0), False),),
    ],
)
def test_malformed_action_rows_fail_closed(pair, actions):
    old, fresh = pair
    assert preview(replace(old, actions=actions), replace(fresh, actions=actions)).verdict == Verdict.REIMPORT


def test_synthetic_source_replay_matches_candidate_ledger():
    from tests.test_issue_1450_five_bet_level import Config, PokerStars, opener_five_bet, parse, side_pot_history

    cases = (
        (
            "99000000145",
            opener_five_bet(False),
            "3e35ddbe78c4627cc8b032be056680025b9749ce3bfecd52b7b560465116d093",
            True,
        ),
        (
            "99000000147",
            opener_five_bet(True),
            "1eb8314b4d1753003a74f452399aee0298d4fe18fb517e88fa4e15df7bfffbe7",
            True,
        ),
        ("99000000146", side_pot_history(), "1a3fd2b63b64cdf606bb718246be4bc6473358add515dde739b4d3e28451de6a", False),
    )
    for hand, text, digest, affected in cases:
        assert sha256(text.encode()).hexdigest() == digest
        parser = PokerStars(config=Config())
        parser.obs = text
        parser.index = 0
        parser.readFile = lambda: True
        parsed = parser.processHand(parser.allHandsAsList()[0])
        actions = []
        for action in (*parsed.actions["BLINDSANTES"], *parsed.actions["PREFLOP"]):
            amounts = tuple(int(value * 100) for value in action[2:-1]) if len(action) > 2 else ()
            amounts = (amounts + (0, 0, 0))[:3]
            actions.append(
                (len(actions), action[0], action[1], amounts, bool(action[-1]) if len(action) > 2 else False)
            )
        flags = parse(text)
        candidates = []
        for actor in ("Co", "Btn", "Small", "Big"):
            current = tuple(
                int(flags[actor].get(field, False)) for field in ("street0_FoldTo4BChance", "street0_FoldTo4BDone")
            )
            # Historical ledger from the pinned parent import, checked by the separate recovery test.
            previous = (1, 1) if affected and actor in ("Btn", "Small") else current
            old = Evidence(
                ("PokerStars.COM", hand, actor), digest, tuple(actions), True, "canonical-v1", previous, BASE_REVISION
            )
            fresh = replace(old, flags=current, revision=FIX_REVISION)
            if preview(old, fresh).verdict == Verdict.RECALCULABLE:
                candidates.append(actor)
        assert candidates == (["Btn", "Small"] if affected else [])
