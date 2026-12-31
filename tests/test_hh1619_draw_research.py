"""Synthetic draw evidence and Research controls for #1619."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from itertools import permutations

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.player_situations import DrawObservation
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import (
    DrawRuleProfile,
    _context_with_source_draw_evidence,
    _hand_decisions,
    analyze_draw_advantage_hands,
    run_draw_advantage_research,
)

SYNTHETIC_HAND = """PokerStars Hand #4234567891:  5 Card Draw Limit ($1/$2 USD) - 2023/10/27 15:00:00 ET
Table 'Draw Table' 6-max Seat #1 is the button
Seat 1: Player1 ($100.00 in chips)
Seat 2: Player2 ($100.00 in chips)
Seat 3: Player3 ($100.00 in chips)
Player2: posts small blind $0.50
Player3: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Player1 [Ah Kh Qh Jh Th]
Player1: calls $1.00
Player2: calls $0.50
Player3: checks
*** DRAW ***
Player2: stands pat
Player3: discards 1 card
Player1: discards 2 cards
Player2: checks
Player3: checks
Player1: checks
*** SHOW DOWN ***
Player1: shows [Ah Kh Qh Jh Th] (a Royal Flush)
Player2: mucks
Player3: mucks
Player1 collected $2.80 from pot
*** SUMMARY ***
Total pot $3.00 | Rake $0.20
Seat 1: Player1 (button) showed [Ah Kh Qh Jh Th] and won ($2.80) with a Royal Flush
Seat 2: Player2 (small blind) mucked
Seat 3: Player3 (big blind) mucked
"""


def _profile(_hand):
    return DrawRuleProfile("synthetic-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)


@pytest.fixture
def synthetic_hand(tmp_path, legacy_config):
    path = tmp_path / "synthetic-draw.txt"
    path.write_text(SYNTHETIC_HAND, encoding="utf-8")
    return PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]


def test_three_checked_openings_have_six_oriented_cells(synthetic_hand):
    report = analyze_draw_advantage_hands({71: synthetic_hand}, rule_profile_for_hand=_profile)
    ledger = [row for row in report.decision_ledger if row["metric"] == "bet_draw_advantage"]
    openings = [row for row in ledger if row["street"] == 1]
    assert {(row["player_id"], row["cards_drawn"], row["action_type"]) for row in openings} == {
        ("Player1", 2, "checks"),
        ("Player2", 0, "checks"),
        ("Player3", 1, "checks"),
    }
    assert len({tuple(row["decision_id"]) for row in openings}) == 3
    cells = [cell for row in report.draw_matrix for cell in row["pairwise_cells"]]
    assert {
        (cell["player_id"], cell["opponent_id"], cell["hero_count"], cell["opponent_count"], cell["outcome"])
        for cell in cells
    } == {
        ("Player1", "Player2", 2, 0, "hero_more"),
        ("Player1", "Player3", 2, 1, "hero_more"),
        ("Player2", "Player1", 0, 2, "hero_fewer"),
        ("Player2", "Player3", 0, 1, "hero_fewer"),
        ("Player3", "Player1", 1, 2, "hero_fewer"),
        ("Player3", "Player2", 1, 0, "hero_more"),
    }
    assert len(cells) == 6
    assert {
        key: sum(row["multiway_counts"].get(key, 0) for row in report.draw_matrix)
        for key in ("strictly_fewer_than_all", "strictly_more_than_all", "mixed_better_and_worse")
    } == {
        "strictly_fewer_than_all": 1,
        "strictly_more_than_all": 1,
        "mixed_better_and_worse": 1,
    }
    rate = next(rate for rate in report.rates if rate.metric == "bet_draw_advantage")
    # Multiway comparisons are matrix observations, never heads-up rate entries.
    assert rate.numerator == rate.denominator == 0
    assert all(row["numerator"] is not True for row in ledger if row["street"] == 1)


@pytest.mark.parametrize(
    "count,pat,reported,expected",
    [
        (0, True, 0, 0),
        (0, True, None, 0),
        (0, False, 0, None),
        (None, False, None, None),
        (0, True, 2, None),
        (2, False, 2, 2),
        (True, False, True, None),
        (0, True, False, None),
        (False, True, 0, None),
        (2, True, None, None),
        (2, False, 3, None),
        (2.0, False, 2, None),
        (-1, False, -1, None),
        (1, False, True, None),
    ],
)
def test_source_count_requires_explicit_pat_or_positive_integer(synthetic_hand, count, pat, reported, expected):
    decisions, _, _ = _hand_decisions(synthetic_hand, _profile(synthetic_hand))
    base = next(dec.context for dec, _ in decisions if dec.context.street == 1)
    observation = DrawObservation(base.player_id, 1, count, pat, 5, reported)
    prepared = _context_with_source_draw_evidence(replace(base, draw_observations=(observation,)))
    assert prepared.cards_drawn == expected


def test_wrong_actor_round_and_conflicts_do_not_supply_a_draw(synthetic_hand):
    decisions, _, _ = _hand_decisions(synthetic_hand, _profile(synthetic_hand))
    base = next(dec.context for dec, _ in decisions if dec.context.street == 1)
    own = base.player_id
    other = base.active_opponents[0]
    controls = (
        DrawObservation(own, 2, 0, True, 5, 0),
        DrawObservation(other, 1, 0, True, 6, 0),
    )
    for ordering in permutations(controls):
        prepared = _context_with_source_draw_evidence(replace(base, draw_observations=ordering))
        assert prepared.cards_drawn is None


def test_repeated_same_source_is_idempotent_but_conflict_is_unknown(synthetic_hand):
    decisions, _, _ = _hand_decisions(synthetic_hand, _profile(synthetic_hand))
    base = next(dec.context for dec, _ in decisions if dec.context.street == 1)
    own = DrawObservation(base.player_id, 1, 2, False, 5, 2)
    opponent = DrawObservation(base.active_opponents[0], 1, 1, False, 6, 1)
    duplicate = (own, own, opponent, opponent)
    prepared = _context_with_source_draw_evidence(replace(base, draw_observations=duplicate))
    assert prepared.cards_drawn == 2
    assert dict(prepared.opponent_cards_drawn)[opponent.player_id] == 1

    conflict = replace(own, cards_drawn=3, reported_num_discarded=3)
    for ordering in permutations((own, conflict)):
        prepared = _context_with_source_draw_evidence(replace(base, draw_observations=ordering))
        assert prepared.cards_drawn is None
    boolean_conflict = replace(own, cards_drawn=True, reported_num_discarded=True)
    numeric = replace(own, cards_drawn=1, reported_num_discarded=1)
    for ordering in permutations((numeric, boolean_conflict)):
        prepared = _context_with_source_draw_evidence(replace(base, draw_observations=ordering))
        assert prepared.cards_drawn is None

    # Equal counts from distinct source actions do not prove one exchange.
    distinct = replace(own, source_action_no=7)
    prepared = _context_with_source_draw_evidence(replace(base, draw_observations=(own, distinct)))
    assert prepared.cards_drawn is None


def test_source_action_cannot_belong_to_two_players_or_rounds(synthetic_hand):
    decisions, _, _ = _hand_decisions(synthetic_hand, _profile(synthetic_hand))
    base = next(dec.context for dec, _ in decisions if dec.context.street == 1)
    own = DrawObservation(base.player_id, 1, 0, True, 5, 0)
    opponent = DrawObservation(base.active_opponents[0], 1, 2, False, 5, 2)
    for ordering in permutations((own, opponent)):
        prepared = _context_with_source_draw_evidence(replace(base, draw_observations=ordering))
        assert prepared.cards_drawn is None
        assert dict(prepared.opponent_cards_drawn)[opponent.player_id] is None
    other_round = replace(opponent, draw_number=2)
    prepared = _context_with_source_draw_evidence(replace(base, draw_observations=(own, other_round)))
    assert prepared.cards_drawn is None


def test_persisted_multiway_filter_drilldown_and_rebuild(importer, fresh_db, legacy_config, tmp_path):
    def report(filters):
        return run_draw_advantage_research(
            fresh_db,
            filters,
            load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
            rule_profile_for_hand=_profile,
        )

    first_path = tmp_path / "first.txt"
    first_path.write_text(SYNTHETIC_HAND, encoding="utf-8")
    importer.addImportFile(str(first_path), "PokerStars",
                           source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == 1
    original = report({"game": ["fivedraw"]})
    cells = [cell for group in original.draw_matrix for cell in group["pairwise_cells"]]
    assert len(cells) == 6
    assert len({tuple(cell["decision_id"]) for cell in cells}) == 3
    assert all(cell["decision_id"][0] == cell["database_hand_id"] for cell in cells)
    assert all(cell["site_hand_id"] == 4234567891 for cell in cells)

    filtered = report({"game": ["fivedraw"], "player": "Player2"})
    assert {row["player_id"] for row in filtered.decision_ledger} == {"Player2"}
    filtered_cells = [cell for group in filtered.draw_matrix for cell in group["pairwise_cells"]]
    assert {(cell["player_id"], cell["opponent_id"], cell["outcome"]) for cell in filtered_cells} == {
        ("Player2", "Player1", "hero_fewer"),
        ("Player2", "Player3", "hero_fewer"),
    }
    assert {tuple(cell["decision_id"]) for cell in filtered_cells} == {
        tuple(cell["decision_id"]) for cell in cells if cell["player_id"] == "Player2"
    }

    second_path = tmp_path / "second.txt"
    second_path.write_text(SYNTHETIC_HAND.replace("4234567891", "4234567892"), encoding="utf-8")
    importer.addImportFile(str(second_path), "PokerStars",
                           source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == 1
    incremental = report({"game": ["fivedraw"]})
    assert sum(group["pairwise_cell_count"] for group in incremental.draw_matrix) == 12
    importer.addImportFile(str(first_path), "PokerStars",
                           source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    importer.runImport()
    fresh_db.rebuild_cache(None, None, "HudCache")
    rebuilt = report({"game": ["fivedraw"]})
    assert rebuilt.rates == incremental.rates
    assert rebuilt.decision_ledger == incremental.decision_ledger
    assert rebuilt.draw_matrix == incremental.draw_matrix


@pytest.mark.parametrize("missing", [False, True])
@pytest.mark.parametrize("rotated", [False, True])
def test_triple_draw_rounds_preserve_exact_counts_and_missing_opponent(tmp_path, legacy_config, missing, rotated):
    source = SYNTHETIC_HAND.replace("5 Card Draw Limit", "Triple Draw 2-7 Lowball Limit")
    first_draw = "*** DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: discards 2 cards\n"
    if missing:
        first_draw = first_draw.replace("Player3: discards 1 card\n", "")
    source = source.replace(
        "*** DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: discards 2 cards\n",
        first_draw.replace("*** DRAW ***", "*** FIRST DRAW ***"),
    ).replace(
        "*** SHOW DOWN ***",
        "*** SECOND DRAW ***\nPlayer2: stands pat\nPlayer3: discards 4 cards\nPlayer1: discards 1 card\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks\n"
        "*** THIRD DRAW ***\nPlayer2: stands pat\nPlayer3: discards 1 card\nPlayer1: stands pat\n"
        "Player2: checks\nPlayer3: checks\nPlayer1: checks\n*** SHOW DOWN ***",
    )
    if rotated:
        source = (
            source.replace("Seat #1 is the button", "Seat #2 is the button")
            .replace("Seat 3:", "Seat 4:")
            .replace("Seat 2:", "Seat 3:")
            .replace("Seat 1:", "Seat 2:")
        )
    path = tmp_path / "triple.txt"
    path.write_text(source, encoding="utf-8")
    hand = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()[0]
    report = analyze_draw_advantage_hands({71: hand}, rule_profile_for_hand=_profile)
    by_round = {}
    for group in report.draw_matrix:
        by_round.setdefault(group["draw_number"], []).extend(group["pairwise_cells"])
    assert set(by_round) == {1, 2, 3}
    expected = {
        1: {"Player1": 2, "Player2": 0, "Player3": None if missing else 1},
        2: {"Player1": 1, "Player2": 0, "Player3": 4},
        3: {"Player1": 0, "Player2": 0, "Player3": 1},
    }
    for draw, cells in by_round.items():
        assert len(cells) == 6
        assert len({tuple(cell["decision_id"]) for cell in cells}) == 3
        for cell in cells:
            own, opponent = expected[draw][cell["player_id"]], expected[draw][cell["opponent_id"]]
            outcome = (
                "unknown"
                if own is None or opponent is None
                else "hero_fewer"
                if own < opponent
                else "hero_more"
                if own > opponent
                else "equal"
            )
            assert (cell["hero_count"], cell["opponent_count"], cell["outcome"]) == (own, opponent, outcome)
