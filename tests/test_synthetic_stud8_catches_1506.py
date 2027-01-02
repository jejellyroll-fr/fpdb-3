"""Reconcile native Stud8 public catches on independently invented hands."""

import os
import tempfile
from collections import Counter
from contextlib import ExitStack
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_stud8_public import stud8_low_segment, stud8_public_decisions
from fpdb_3_legacy.research_stud8_report import run_stud8_research
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server


def _engines(value):
    names = [name.strip() for name in value.split(",") if name.strip()]
    if any(name not in {"postgresql", "mariadb", "mysql"} for name in names) or len(set(names)) != len(names):
        raise pytest.UsageError("FPDB_STUD8_CATCH_ENGINES must contain unique postgresql, mariadb or mysql names")
    return names


def _history(catch, folds):
    fourth = "Beryl: folds\nUncalled bet ($1.00) returned to Aster" if folds else (
        "Beryl: calls $1.00\n*** 5th STREET ***\n"
        "Dealt to Aster [Ks Qd 4s 6c] [2h]\nDealt to Beryl [3d]\n"
        "Beryl: checks\nAster: bets $2.00\nBeryl: folds\n"
        "Uncalled bet ($2.00) returned to Aster"
    )
    pot = "2.00" if folds else "4.00"
    return f"""PokerStars Hand #9000001506: 7 Card Stud Hi/Lo Limit ($1.00/$2.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic Stud8' 2-max
Seat 1: Aster ($20.00 in chips)
Seat 2: Beryl ($20.00 in chips)
*** 3rd STREET ***
Dealt to Aster [Ks Qd 4s]
Dealt to Beryl [8h]
Aster: brings in for $0.25
Beryl: raises $0.75 to $1.00
Aster: calls $0.75
*** 4th STREET ***
Dealt to Aster [Ks Qd 4s] [6c]
Dealt to Beryl [{catch}]
Beryl: checks
Aster: bets $1.00
{fourth}
Aster collected ${pot} from pot
*** SUMMARY ***
Total pot ${pot} | Rake $0.00
Seat 1: Aster collected (${pot})
Seat 2: Beryl folded on the {"4th" if folds else "5th"} Street
"""


def _rules(_hand=None):
    return {i: FixedLimitRules(Decimal("1") if i < 2 else Decimal("2"), 4,
                               stud_bring_in=Decimal(".25") if i == 0 else None,
                               rule_provenance="synthetic test policy") for i in range(5)}


def _check_fifth(direct, classification, folds):
    fifth = [row for row in direct if row.player == "Beryl" and row.street == 2]
    if folds:
        assert not fifth
    else:
        (row,) = [row for row in fifth if row.metric == "stud8_low_continue"]
        assert row.catch == "NEW_LOW" and row.eligible and not row.occurred
        assert row.previous_low_count == (2 if classification == "NEW_LOW" else 1)


def _check_parsed(source, config, classification, folds):
    parsed = PokerStars(config=config, in_path="synthetic", autostart=False).processHand(source.read_text())
    direct = stud8_public_decisions(parsed, rules_by_street=_rules())
    fourth = [row for row in direct if row.player == "Beryl" and row.street == 1]
    assert {row.catch for row in fourth} == {classification}
    assert all(row.previous_low_count == 1 and row.eligible for row in fourth)
    assert next(row for row in fourth if row.metric == "stud8_low_continue").occurred is not folds
    expected_fold = {"HIGH_BRICK": "stud8_fold_low_brick", "PAIRED_LOW": "stud8_fold_low_pair"}.get(classification)
    assert {row.metric for row in fourth} == {"stud8_low_continue", *([expected_fold] if expected_fold else [])}
    if expected_fold:
        assert next(row for row in fourth if row.metric == expected_fold).occurred is folds
    _check_fifth(direct, classification, folds)
    changed = deepcopy(parsed)
    changed.holecards["THIRD"]["Aster"] = (["4s"], ["Ac", "Ad"])
    changed.holecards["SIXTH"] = {"Beryl": (["7s"], [])}
    assert stud8_public_decisions(changed, rules_by_street=_rules()) == direct
    high = PokerStars(config=config, in_path="synthetic", autostart=False).processHand(
        source.read_text().replace("7 Card Stud Hi/Lo Limit", "7 Card Stud Limit")
    )
    assert not stud8_public_decisions(high, rules_by_street=_rules())
    return [row for row in direct if row.player == "Beryl" and row.street in (1, 2)]


def _decision_fields(row):
    return (row.action_no, row.street, row.metric, row.action, row.catch, row.eligible, row.occurred,
            row.previous_low_count, row.opposing_low_count, row.own_ranks, row.opposing_ranks)


def _check_segments(report):
    expected = {}
    for row in report.ledger:
        key = stud8_low_segment(row)
        if key is not None:
            expected.setdefault(key, []).append(row)
    assert expected and set(report.low_segments) == set(expected)
    for key, rows in expected.items():
        rate = report.low_segments[key]
        counts = Counter((row.eligible, row.occurred) for row in rows)
        assert (rate.numerator, rate.denominator, rate.unknown) == (
            counts[True, True], counts[True, True] + counts[True, False], sum(n for (eligible, _), n in counts.items() if eligible is None)
        )
        assert report.low_segment_decisions(key) == tuple(rows)


@pytest.mark.parametrize("engine", ["sqlite", *_engines(os.environ.get("FPDB_STUD8_CATCH_ENGINES", ""))])
@pytest.mark.parametrize(("catch", "classification"), [("9c", "HIGH_BRICK"), ("8d", "PAIRED_LOW"), ("5d", "NEW_LOW")])
@pytest.mark.parametrize("folds", [True, False])
def test_native_low_catches_and_report_after_rebuild(tmp_path, engine, catch, classification, folds):
    if engine != "sqlite" and (os.name != "posix" or os.geteuid() == 0):
        pytest.skip("Disposable SQL servers require a non-root POSIX account")
    source = tmp_path / "synthetic.txt"
    source.write_text(_history(catch, folds), encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db_params = config.get_db_parameters()
    decisions = _check_parsed(source, config, classification, folds)
    with ExitStack() as stack:
        if engine == "sqlite":
            db_params.update({"db-backend": Database.SQLITE, "db-server": "sqlite",
                                               "db-databaseName": str(tmp_path / "stud8.db")})
        else:
            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-catches-", dir="/tmp"))
            params = stack.enter_context(_server(engine, Path(folder), os.environ.get("FPDB_STUD8_CATCH_MYSQL_BINARY")))
            db_params.update(params)
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database.disconnect()
        importer.database = db
        importer.setCallHud(False)
        stack.callback(importer.close)
        declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        importer.addImportFile(str(source), "PokerStars", source_declaration=declaration)
        assert importer.runImport()[0] == 1
        before = run_stud8_research(db, {}, rules_for_hand=_rules)
        assert before.candidate_hands == 1 and before.unavailable_hands == 0
        unknown = run_stud8_research(db, {})
        assert unknown.ledger and all(row.eligible is None for row in unknown.ledger)
        stored = [row for row in before.ledger if row.player == "Beryl" and row.street in (1, 2)]
        assert sorted(map(_decision_fields, stored)) == sorted(map(_decision_fields, decisions))
        _check_segments(before)
        importer.clearFileList()
        importer.addImportFile(str(source), "PokerStars", source_declaration=declaration)
        assert importer.runImport()[:2] == (0, 1)
        db.rebuild_cache(None, None, "HudCache")
        db.commit()
        db.disconnect()
        reopened = Database(config)
        try:
            assert run_stud8_research(reopened, {}, rules_for_hand=_rules) == before
        finally:
            reopened.disconnect()
