"""Synthetic fourth-street alternatives over the pinned Winamax S07 prefix."""

import hashlib
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.research_razz_public import razz_public_decisions
from fpdb_3_legacy.research_razz_report import run_razz_research
from fpdb_3_legacy.WinamaxToFpdb import Winamax

SOURCE = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/Winamax/Stud/Razz-6max-EUR-25-50-201611._8games_.txt"
)


def _rules(_hand):
    return {
        street: FixedLimitRules(Decimal(size), 4, rule_provenance="synthetic control", stud_bring_in=Decimal(10))
        for street, size in enumerate(("25", "25", "50"))
    }


@pytest.mark.parametrize("response", ["folds", "raises"])
def test_synthetic_response_reconciles_after_import(response, importer, fresh_db, legacy_config, tmp_path):
    raw = SOURCE.read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(raw).hexdigest() == "370d4907c4b2b9d7b45e591af61a17a5e75a93812b43940250b3bdf8e5c6974b"
    prefix = raw.decode("utf-8").split("Hero calls 25€", 1)[0]
    if response == "folds":
        ending = "Hero folds\nPlayer0 collected 83€ from pot\n*** SUMMARY ***\nTotal pot 60€ | Rake 2€\nSeat 4: Player0 won 83€\n"
    else:
        ending = ("Hero raises 25€ to 50€\nPlayer0 folds\nHero collected 133€ from pot\n"
                  "*** SUMMARY ***\nTotal pot 110€ | Rake 2€\nSeat 1: Hero won 133€\n")
    path = tmp_path / "synthetic.txt"
    path.write_text(prefix + ending, encoding="utf-8")
    (parsed,) = Winamax(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    direct = [r for r in razz_public_decisions(parsed, rules_by_street=_rules(parsed))
              if r.player == "Hero" and r.street == 1]
    assert [(r.metric, r.eligible, r.occurred) for r in direct] == [
        ("razz_fold_brick_4th", True, response == "folds"),
        ("razz_call_brick_4th", True, False),
        ("razz_raise_brick_4th", True, response == "raises"),
    ]
    assert {r.action_no for r in direct} == {7}
    assert all(r.own_ranks == (10, 12) and r.opposing_ranks == (("Player0", (8, 4)),) for r in direct)
    importer.addImportFile(str(path), "Winamax")
    assert importer.runImport()[0] == 1

    def report():
        return run_razz_research(fresh_db, {}, load_hand=lambda hid: hand_factory(hid, legacy_config, fresh_db),
                                 rules_for_hand=_rules)

    initial = report()
    actual = [r for r in initial.ledger if r.player == "Hero" and r.street == 1]
    assert [(r.metric, r.eligible, r.occurred) for r in actual] == [
        (r.metric, r.eligible, r.occurred) for r in direct
    ]
    assert all(r.database_hand_id and r.site for r in actual)
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert report() == initial


def test_private_and_future_cards_do_not_change_persisted_fourth_street(importer, fresh_db, legacy_config, tmp_path):
    from dataclasses import replace

    original = SOURCE.read_text(encoding="utf-8")
    mutated = (original.replace("#9250793-444-1478990340", "#9250794-445-1478990341")
               .replace("4s", "6s").replace("Ad", "Ac").replace("3s", "5c").replace("Qd", "Jd"))
    paths = [tmp_path / "original.txt", tmp_path / "mutated.txt"]
    for path, content in zip(paths, (original, mutated), strict=True):
        path.write_text(content, encoding="utf-8")
        importer.addImportFile(str(path), "Winamax")
    assert importer.runImport()[0] == 2

    def fourth_rows(report):
        by_hand = {}
        for row in report.ledger:
            if row.street == 1:
                by_hand.setdefault(row.database_hand_id, []).append(
                    replace(row, hand_id=0, database_hand_id=None, site=None)
                )
        assert len(by_hand) == 2
        return list(by_hand.values())

    def report():
        return run_razz_research(
            fresh_db, {}, load_hand=lambda hid: hand_factory(hid, legacy_config, fresh_db), rules_for_hand=_rules
        )

    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    hands = {str(site_id): hand_factory(hand_id, legacy_config, fresh_db) for hand_id, site_id in cursor.fetchall()}
    original_hand = hands["9250793444"]
    mutated_hand = hands["9250794445"]
    assert original_hand.holecards["THIRD"]["Hero"][1] != mutated_hand.holecards["THIRD"]["Hero"][1]
    assert original_hand.holecards["FIFTH"]["Hero"][0] != mutated_hand.holecards["FIFTH"]["Hero"][0]
    initial = report()
    first, second = fourth_rows(initial)
    assert first == second
    assert any(r.metric == "razz_call_brick_4th" and r.occurred for r in first)
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert report() == initial
