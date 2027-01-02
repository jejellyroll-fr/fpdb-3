"""Compare public Stud doors and completion rights through native import and reload.

Separate Stud8 rules, short-stack posts and prior-limp cases remain untested.
"""

import os
import tempfile
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_stud_first_in import stud_first_in_for_hand
from fpdb_3_legacy.stud_cfi import StudBringInPolicy
from tests.helpers.analytics_golden import build_config
from tools.wave9_database_parity import _server


def _engines(value):
    names = [name.strip() for name in value.split(",") if name.strip()]
    if any(name not in {"postgresql", "mariadb", "mysql"} for name in names) or len(set(names)) != len(names):
        raise pytest.UsageError("FPDB_STUD_DOOR_ENGINES must contain unique postgresql, mariadb or mysql names")
    return names


def _assert_public_door_controls(parsed, rules, policy, expected):
    reversed_policy = replace(policy, lowest_posts=not policy.lowest_posts)
    reversed_audit = stud_first_in_for_hand(parsed, rules_by_street=rules, bring_in_policy=reversed_policy).bring_in_audit
    assert reversed_audit.expected != "Beryl" and reversed_audit.matches is False
    future = deepcopy(parsed)
    future.holecards["THIRD"]["Aster"] = (["7c"], ["As", "Ac"])
    future.holecards["FOURTH"] = {"Aster": (["2c"], [])}
    assert stud_first_in_for_hand(future, rules_by_street=rules, bring_in_policy=policy) == expected
    later = deepcopy(parsed)
    later.actions["THIRD"][2:] = [("Aster", "folds"), ("Beryl", "calls", Decimal("1"))]
    later.collectees = {"Aster": Decimal("2.25")}
    altered = stud_first_in_for_hand(later, rules_by_street=rules, bring_in_policy=policy)
    assert altered.bring_in_audit == expected.bring_in_audit
    assert altered.first_in == expected.first_in
    missing = deepcopy(parsed)
    missing.holecards["THIRD"]["Beryl"] = ([], [])
    assert stud_first_in_for_hand(missing, rules_by_street=rules, bring_in_policy=policy).bring_in_audit.matches is None


@pytest.mark.parametrize("engine", ["sqlite", *_engines(os.environ.get("FPDB_STUD_DOOR_ENGINES", ""))])
@pytest.mark.parametrize(
    ("game", "variant", "door", "ranks", "lowest"),
    [
        ("7 Card Stud", "studhi", "2d", "23456789TJQKA", True),
        ("7 Card Stud Hi/Lo", "studhilo", "2d", "23456789TJQKA", True),
        ("Razz", "razz", "Kd", "A23456789TJQK", False),
    ],
)
def test_native_doors_and_rights_survive_reload(tmp_path, engine, game, variant, door, ranks, lowest):
    if engine != "sqlite" and (os.name != "posix" or os.geteuid() == 0):
        pytest.skip("Disposable SQL servers require a non-root POSIX account")
    source = tmp_path / "synthetic.txt"
    source.write_text(f"""PokerStars Hand #9000001616: {game} Limit ($1.00/$2.00 USD) - 2026/01/01 12:00:00 ET
Table 'Synthetic doors' 3-max
Seat 1: Aster ($20.00 in chips)
Seat 2: Beryl ($20.00 in chips)
Seat 3: Cedar ($20.00 in chips)
*** 3rd STREET ***
Dealt to Aster [Ah Kh 7c]
Dealt to Beryl [{door}]
Dealt to Cedar [9h]
Beryl: brings in for $0.25
Cedar: raises $0.75 to $1.00
Aster: calls $1.00
Beryl: folds
Cedar collected $2.25 from pot
*** SUMMARY ***
Total pot $2.25 | Rake $0.00
Seat 1: Aster folded on 3rd Street
Seat 2: Beryl folded on 3rd Street
Seat 3: Cedar collected ($2.25)
""", encoding="utf-8")
    config = build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    parsed = PokerStars(config=config, in_path="synthetic", autostart=False).processHand(source.read_text())
    rules = {
        i: FixedLimitRules(Decimal("1") if i < 2 else Decimal("2"), 4,
                           stud_bring_in=Decimal(".25") if i == 0 else None,
                           rule_provenance="synthetic test policy")
        for i in range(len(parsed.actionStreets) - 1)
    }
    policy = StudBringInPolicy(variant, ranks, lowest, None, "synthetic test policy")

    def ledger(hand):
        return stud_first_in_for_hand(hand, rules_by_street=rules, bring_in_policy=policy)

    expected = ledger(parsed)
    assert expected is not None
    assert expected.bring_in_audit.expected == "Beryl" and expected.bring_in_audit.matches is True
    assert [(row.player, row.can_complete, row.completed) for row in expected.first_in] == [("Cedar", True, True)]
    assert [(row.player, row.to_call) for row in expected.defence] == [("Beryl", Decimal(".75"))]
    _assert_public_door_controls(parsed, rules, policy, expected)

    with ExitStack() as stack:
        if engine != "sqlite":
            directory = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-doors-", dir="/tmp"))
            params = stack.enter_context(_server(engine, Path(directory), os.environ.get("FPDB_STUD_DOOR_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        else:
            assert Path(config.get_db_parameters()["db-databaseName"]).resolve().is_relative_to(tmp_path.resolve())
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database.disconnect()
        importer.database = db
        importer.setCallHud(False)
        stack.callback(importer.close)
        declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        for iteration in range(2):
            importer.clearFileList()
            assert importer.addImportFile(str(source), "PokerStars", source_declaration=declaration)
            stored, duplicates, *_ = importer.runImport()
            assert (stored, duplicates) == ((1, 0) if iteration == 0 else (0, 1))
            cursor = db.get_cursor()
            cursor.execute("SELECT id FROM Hands")
            (hand_id,) = cursor.fetchone()
            assert cursor.fetchone() is None
            cursor.close()
            loaded = hand_factory(hand_id, config, db)
            loaded.stats.getStats(loaded)
            assert ledger(loaded) == expected
