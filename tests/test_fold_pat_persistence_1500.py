"""Persist the independently counted 40/40/20 Fold vs Pat control (#1500)."""

from dataclasses import replace

from fpdb_3_legacy import player_situations
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research
from tests.helpers.declared_history import NATIVE_POKERSTARS


def _synthetic_hand(index: int, response: str) -> str:
    """A constructed two-player hand with V opening after standing pat."""
    header = f"""PokerStars Hand #{90000000000 + index}: Triple Draw 2-7 Lowball Limit ($1/$2 USD) - 2025/01/01 12:00:00 ET
Table 'Synthetic' 6-max Seat #1 is the button
Seat 1: Hero ($20 in chips)
Seat 2: V ($20 in chips)
Hero: posts small blind $0.50
V: posts big blind $1
*** DEALING HANDS ***
Dealt to Hero [2c 3d 4h 5s 7c]
Hero: calls $0.50
V: checks
*** FIRST DRAW ***
V: stands pat
Hero: discards 1 card
V: bets $1
"""
    if response == "folds":
        return header + """Hero: folds
Uncalled bet ($1) returned to V
V collected $2 from pot
*** SUMMARY ***
Total pot $2 | Rake $0
Seat 1: Hero folded on the 1st Draw
Seat 2: V collected ($2)
"""
    action = "Hero: calls $1\n" if response == "calls" else "Hero: raises $1 to $2\nV: calls $1\n"
    amount = 4 if response == "calls" else 6
    return header + action + f"""*** SECOND DRAW ***
V: stands pat
Hero: stands pat
V: checks
Hero: checks
*** THIRD DRAW ***
V: stands pat
Hero: stands pat
V: checks
Hero: checks
*** SHOW DOWN ***
Hero: shows [2c 3d 4h 5s 7c] (a 7 low)
V: mucks hand
Hero collected ${amount} from pot
*** SUMMARY ***
Total pot ${amount} | Rake $0
Seat 1: Hero showed [2c 3d 4h 5s 7c] and won (${amount}) with a 7 low
Seat 2: V mucked [8c 9d Th Js Qc]
"""


def test_observed_fold_pat_population_survives_import_and_rebuild(
    importer, fresh_db, legacy_config, tmp_path, monkeypatch
):
    responses = ["folds"] * 40 + ["calls"] * 40 + ["raises"] * 20
    path = tmp_path / "synthetic.txt"
    path.write_text("\n".join(_synthetic_hand(i, action) for i, action in enumerate(responses)), encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 100

    def report():
        return run_draw_advantage_research(
            fresh_db, {"game": ["27_3draw"]},
            load_hand=lambda key: hand_factory(key, legacy_config, fresh_db),
            rule_profile_for_hand=lambda _hand: None,
        )

    def check(result):
        rows = [r for r in result.decision_ledger if r["metric"] == "fold_vs_pat" and r["state"] == "eligible"]
        assert len(rows) == len({r["site_hand_id"] for r in rows}) == 100
        assert sum(r["numerator"] is True for r in rows) == 40
        assert all(r["player_id"] == "Hero" and r["opponent_id"] == "V" for r in rows)
        assert all(r["draw_number"] == 1 for r in rows)
        assert not any(r["metric"] == "raise_pat_vs_draw" and r["state"] == "eligible"
                       for r in result.decision_ledger)

    initial = report()
    check(initial)
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    importer.runImport()
    fresh_db.rebuild_cache(None, None, "HudCache")
    rebuilt = report()
    check(rebuilt)
    assert rebuilt.decision_ledger == initial.decision_ledger

    # Inject one explicitly forbidden raise at the reconstructed context
    # boundary. Unknown raise rights on the other 99 hands stay unknown.
    original_contexts = player_situations.decision_contexts

    def forbid_one_raise(hand, *args, **kwargs):
        contexts = original_contexts(hand, *args, **kwargs)
        if int(hand.handid) != 90000000080:
            return contexts
        return tuple(
            replace(c, can_raise=False)
            if c.player_id == "Hero" and c.draw_number == 1 and c.facing_action == "bets" else c
            for c in contexts
        )

    monkeypatch.setattr(player_situations, "decision_contexts", forbid_one_raise)
    mutated = report()
    rows = [r for r in mutated.decision_ledger if r["metric"] == "fold_vs_pat"]
    eligible = [r for r in rows if r["state"] == "eligible"]
    contradictory = [r for r in rows if r["reason"] == "raise_not_legal"]
    assert len(eligible) == 99 and sum(r["numerator"] is True for r in eligible) == 40
    assert len(contradictory) == 1 and contradictory[0]["site_hand_id"] == 90000000080
    assert not any(r["metric"] == "raise_pat_vs_draw" and r["state"] == "eligible"
                   for r in mutated.decision_ledger)
