"""Razz third-street door comparisons survive native import and rebuild."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_razz_public import razz_public_decisions
from fpdb_3_legacy.research_razz_report import run_razz_research
from tests.helpers.declared_history import NATIVE_POKERSTARS

SOURCE = Path(__file__).parent / "fixtures/hands/pokerstars/stud/razz.txt"


def _rules(_hand):
    return {
        i: FixedLimitRules(Decimal(size), 4, rule_provenance="synthetic door control",
                           stud_bring_in=Decimal(".02"))
        for i, size in enumerate((".04", ".04", ".08"))
    }


def _facts(rows):
    return tuple(
        replace(row, hand_id=0, database_hand_id=None, site=None)
        for row in rows if row.player == "Player1" and row.street == 0
    )


@pytest.mark.parametrize(
    ("opponent_door", "relation", "low_behind", "extra_metric"),
    [
        ("Qd", "best_low", 0, "razz_steal_high"),
        ("Ad", "tied", 1, "razz_complete_low_behind"),
        ("8d", "best_low", 1, "razz_complete_low_behind"),
    ],
)
def test_ace_door_comparisons_survive_reload(
    importer, fresh_db, legacy_config, tmp_path, opponent_door, relation, low_behind, extra_metric
):
    source = SOURCE.read_text(encoding="utf-8").replace("7s", "As").replace("8d", opponent_door)
    path = tmp_path / "synthetic-razz.txt"
    path.write_text(source, encoding="utf-8")
    (hand,) = PokerStars(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    direct = _facts(razz_public_decisions(hand, rules_by_street=_rules(hand)))
    assert [row.metric for row in direct] == ["razz_low_door_complete", extra_metric]
    assert all(row.action_no == 4 and row.eligible is True and row.occurred for row in direct)
    assert all(row.own_ranks == (1,) and row.door_relation == relation and row.low_behind == low_behind
               for row in direct)

    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1

    def report():
        return run_razz_research(
            fresh_db, {}, load_hand=lambda hid: hand_factory(hid, legacy_config, fresh_db), rules_for_hand=_rules
        )

    initial = report()
    assert _facts(initial.ledger) == direct
    importer.addImportFile(str(path), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 0
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert report() == initial
