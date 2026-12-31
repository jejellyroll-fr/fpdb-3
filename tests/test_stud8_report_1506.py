"""Reconcile Stud8 public decisions after import and cache rebuild."""

import hashlib
import shutil
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_stud8_public import stud8_research_decisions, summarize_stud8_low_segments
from fpdb_3_legacy.research_stud8_report import run_stud8_research
from tests.helpers.declared_history import NATIVE_POKERSTARS

SOURCE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt"
)


def test_stud8_source_import_report_and_rebuild(importer, fresh_db, legacy_config, tmp_path):
    assert hashlib.sha256(SOURCE.read_bytes().replace(b"\r\n", b"\n")).hexdigest() == (
        "f602038ce885a5b1c9b7a0abe9d2eb546c3791f416b222d205c9e342a67c3e06"
    )
    source = tmp_path / "source.txt"
    shutil.copyfile(SOURCE, source)
    digest = hashlib.sha256(source.read_bytes()).digest()
    importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 1

    def load(hand_id):
        return hand_factory(hand_id, legacy_config, fresh_db)

    def rules(_hand):
        # Test rights only. This does not certify a room policy.
        return {
            street: FixedLimitRules(Decimal(size), 4, stud_bring_in=Decimal("120"), rule_provenance="test")
            for street, size in enumerate(("400", "400", "800"))
        }

    known = run_stud8_research(fresh_db, {}, load_hand=load, rules_for_hand=rules)
    unknown = run_stud8_research(fresh_db, {}, load_hand=load)
    assert known.candidate_hands == 1 and known.unavailable_hands == 0
    assert known.low_segments
    assert known.low_segments == summarize_stud8_low_segments(known.ledger)
    assert unknown.low_segments == summarize_stud8_low_segments(unknown.ledger)
    for segment, rate in known.low_segments.items():
        matching = known.low_segment_decisions(segment)
        assert matching
        assert summarize_stud8_low_segments(matching) == {segment: rate}
        assert all(row.database_hand_id and row.site for row in matching)
    assert known.ledger and all(row.database_hand_id and row.site for row in known.ledger)
    assert any(row.metric == "stud8_low_complete" and row.eligible for row in known.ledger)
    assert any(
        row.player == "Hero" and row.metric == "stud8_ace_complete" and row.door_rank == 1
        and row.occurred and row.eligible for row in known.ledger
    )
    assert all(row.eligible is None for row in unknown.ledger)
    hand_id = known.ledger[0].database_hand_id
    direct = stud8_research_decisions(load(hand_id), rules_by_street=rules(None))
    assert {(r.player, r.action_no, r.metric, r.eligible, r.occurred) for r in direct} == {
        (r.player, r.action_no, r.metric, r.eligible, r.occurred) for r in known.ledger
    }

    def corrupted(hand_id):
        hand = load(hand_id)
        hand.handid_selected = -1
        return hand

    rejected = run_stud8_research(fresh_db, {}, load_hand=corrupted, rules_for_hand=rules)
    assert not rejected.ledger and rejected.exclusions["decision_identity_unreconciled"] == 1
    importer.addImportFile(str(source), "PokerStars", source_declaration=NATIVE_POKERSTARS)
    assert importer.runImport()[0] == 0
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert run_stud8_research(fresh_db, {}, load_hand=load, rules_for_hand=rules) == known
    assert hashlib.sha256(source.read_bytes()).digest() == digest
