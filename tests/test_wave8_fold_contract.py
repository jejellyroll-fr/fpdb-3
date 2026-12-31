"""Persisted evidence for the observed Fold vs Pat response population."""

from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_draw_advantage import DrawRuleProfile, run_draw_advantage_research
from tests.helpers.declared_history import NATIVE_POKERSTARS

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/draw/5card_draw.txt"


def test_persisted_fold_population_does_not_depend_on_raise_cap(
    importer, fresh_db, legacy_config, tmp_path
) -> None:
    source = FIXTURE.read_text()
    prefix, after_draw = source.split("*** DRAW ***\n", maxsplit=1)
    _old_draw, tail = after_draw.split("*** SHOW DOWN ***", maxsplit=1)
    histories = []
    for action, count in (("folds", 40), ("calls $1.00", 40), ("raises $1.00 to $2.00", 20)):
        for _ in range(count):
            hand_number = 4234567891 + len(histories)
            response = f"Player2: {action}\n"
            if action.startswith("raises"):
                response += "Player1: calls $1.00\n"
            history = prefix.replace("4234567890", str(hand_number))
            history += (
                "*** DRAW ***\n"
                "Player1: stands pat\n"
                "Player2: discards 3 cards\n"
                "Player2: checks\n"
                "Player1: bets $1.00\n"
                + response
            )
            if action == "folds":
                history += (
                    "Player1 collected $4.80 from pot\n"
                    "*** SUMMARY ***\n"
                    "Total pot $5.00 | Rake $0.20\n"
                    "Seat 1: Player1 (button) (small blind) won ($4.80)\n"
                    "Seat 2: Player2 (big blind) folded on the Draw\n"
                )
            else:
                result_tail = tail
                if action.startswith("raises"):
                    result_tail = tail.replace("$5.80", "$7.80").replace("$6.00", "$8.00")
                history += "*** SHOW DOWN ***" + result_tail
            histories.append(history)
    path = tmp_path / "fold_population.txt"
    path.write_text("\n".join(histories))
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 100

    profile = DrawRuleProfile("wave8-fixture-cap-v1", {0: Decimal("1"), 1: Decimal("1")}, 4)
    for rule in (None, profile):
        report = run_draw_advantage_research(
            fresh_db,
            {},
            load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db),
            rule_profile_for_hand=lambda _hand, rule=rule: rule,
        )
        rate = next(rate for rate in report.rates if rate.metric == "fold_vs_pat")
        assert (rate.numerator, rate.denominator, rate.rate) == (40, 100, 0.4)
        responses = [
            row for row in report.decision_ledger
            if row["metric"] == "fold_vs_pat" and row["state"] == "eligible"
        ]
        assert len(responses) == 100
        assert sum(row["numerator"] for row in responses) == 40
        raises = [row for row in responses if row["action_type"] == "raises"]
        assert len(raises) == 20
        assert all(row["can_raise"] is (None if rule is None else True) for row in raises)
