"""Reconcile the Winamax S07 control through the persisted Razz report (#1502)."""

import hashlib
import shutil
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_razz_public import razz_public_decisions
from fpdb_3_legacy.research_razz_report import run_razz_research
from fpdb_3_legacy.WinamaxToFpdb import Winamax

SOURCE = (
    Path(__file__).resolve().parents[1]
    / "regression-test-files/cash/Winamax/Stud/Razz-6max-EUR-25-50-201611._8games_.txt"
)


def _control_rules(_hand):
    # Synthetic rights exercise the report; they do not certify Winamax policy.
    return {
        street: FixedLimitRules(Decimal(size), 4, rule_provenance="synthetic S07 control",
                                stud_bring_in=Decimal(10))
        for street, size in enumerate(("25", "25", "50"))
    }


def _facts(row):
    return (
        row.player, row.street, row.action_no, row.metric, row.action, row.eligible,
        row.occurred, row.reason, row.pot_type, row.own_ranks, row.opposing_ranks,
        row.low_behind, row.door_relation, row.bring_in_rank, row.rule_version,
    )


def test_winamax_s07_parser_import_reimport_and_rebuild(importer, fresh_db, legacy_config, tmp_path):
    digest = hashlib.sha256(SOURCE.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    assert digest == "370d4907c4b2b9d7b45e591af61a17a5e75a93812b43940250b3bdf8e5c6974b"
    assert b"#9250793-444-1478990340" in SOURCE.read_bytes()
    source = tmp_path / SOURCE.name
    shutil.copyfile(SOURCE, source)
    (parsed,) = Winamax(config=legacy_config, in_path=str(source), autostart=True).getProcessedHands()
    expected = razz_public_decisions(parsed, rules_by_street=_control_rules(parsed))
    assert str(parsed.handid) == "9250793444"
    assert expected is not None
    hero = [row for row in expected if row.player == "Hero" and row.metric.endswith("brick_4th")]
    assert [(row.metric, row.eligible, row.occurred) for row in hero] == [
        ("razz_fold_brick_4th", True, False),
        ("razz_call_brick_4th", True, True),
        ("razz_raise_brick_4th", True, False),
    ]
    assert {row.action_no for row in hero} == {7}
    assert all(row.own_ranks == (10, 12) and row.opposing_ranks == (("Player0", (8, 4)),) for row in hero)

    importer.addImportFile(str(source), "Winamax")
    assert importer.runImport()[0] == 1
    with closing(fresh_db.get_cursor()) as cursor:
        cursor.execute("SELECT id, siteHandNo FROM Hands")
        ((database_id, site_id),) = cursor.fetchall()
    assert str(site_id) == "9250793444"
    assert database_id != int(site_id)

    def report(rules):
        return run_razz_research(
            fresh_db, {}, load_hand=lambda hid: hand_factory(hid, legacy_config, fresh_db), rules_for_hand=rules
        )

    initial = report(_control_rules)
    assert initial.unavailable_hands == 0
    assert {row.database_hand_id for row in initial.ledger} == {database_id}
    assert sorted(map(_facts, initial.ledger)) == sorted(map(_facts, expected))
    unknown = report(None)
    assert all(row.eligible is None for row in unknown.ledger if row.metric.endswith("brick_4th"))
    importer.addImportFile(str(source), "Winamax")
    assert importer.runImport()[0] == 0
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert report(_control_rules) == initial
    assert report(None) == unknown
