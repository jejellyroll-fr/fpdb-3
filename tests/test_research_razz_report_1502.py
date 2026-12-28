"""Razz Research selection over persisted hand histories."""
import shutil
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_browser import RAZZ_PUBLIC_METRIC, preset_to_query, validate_preset
from fpdb_3_legacy.research_razz_report import run_razz_research

FIXTURE = Path(__file__).parent / "fixtures/hands/pokerstars/stud/razz.txt"


def test_research_selects_actions_and_preserves_unknown_rights(importer, fresh_db, legacy_config, tmp_path):
    destination = tmp_path / "razz.txt"
    shutil.copy(FIXTURE, destination)
    importer.addImportFile(str(destination), "PokerStars")
    assert importer.runImport()[0] >= 1
    def load(hand_id):
        return hand_factory(hand_id, legacy_config, fresh_db)
    def rules(_hand):
        return {
            i: FixedLimitRules(Decimal(size), 4, rule_provenance="synthetic control", stud_bring_in=Decimal(".02"))
            for i, size in enumerate((".04", ".04", ".08"))
        }
    unknown = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=load)
    known = run_razz_research(fresh_db, {"player": ["Player1"]}, load_hand=load, rules_for_hand=rules)
    assert unknown.candidate_hands > 0
    assert unknown.ledger and all(row.player == "Player1" for row in unknown.ledger)
    assert all(rate.value is None for rate in unknown.rates.values())
    assert any(rate.denominator for rate in known.rates.values())
    empty = run_razz_research(fresh_db, {"player": ["missing"]}, load_hand=load)
    assert empty.ledger == () and empty.candidate_hands == 0


def test_razz_preset_uses_adapter():
    preset = validate_preset({"metric": RAZZ_PUBLIC_METRIC, "filters": {"player": ["Player1"]}})
    assert preset["metric"] == RAZZ_PUBLIC_METRIC
    import pytest
    with pytest.raises(ValueError, match="Razz Research adapter"):
        preset_to_query(preset)
    with pytest.raises(ValueError, match="group_by"):
        validate_preset({"metric": RAZZ_PUBLIC_METRIC, "group_by": ["player"]})
