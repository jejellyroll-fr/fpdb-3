"""Run native Stud completion controls on isolated SQL servers."""

import os
import tempfile
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules, fixed_limit_timeline
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from tests.test_stud_completion_reload_1616 import CASES, _check_completion_reload, _timeline


def _engines(value):
    names = [name.strip() for name in value.split(",") if name.strip()]
    allowed = {"postgresql", "mariadb", "mysql"}
    if any(name not in allowed for name in names) or len(set(names)) != len(names):
        raise pytest.UsageError("FPDB_STUD_COMPLETION_ENGINES must contain unique postgresql, mariadb or mysql names")
    return names


ENGINES = _engines(os.environ.get("FPDB_STUD_COMPLETION_ENGINES", ""))
STUD8 = Path(__file__).resolve().parents[1] / (
    "regression-test-files/cash/Stars/Stud/7-StudHL-USD-400-800-201701.3bet.fix.txt"
)
BACKEND_CASES = [*CASES, (str(STUD8), Decimal("400"), Decimal("120"), [True, False, False, False])]


def test_stud8_native_completion_then_raises_on_sqlite(importer, fresh_db):
    _check_completion_reload(importer, fresh_db, str(STUD8), Decimal("400"), Decimal("120"), BACKEND_CASES[-1][-1])
    _check_after_rebuild(fresh_db, Decimal("400"), Decimal("120"))


def _check_after_rebuild(db, small, bring_in):
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    before = hand_factory(hand_id, db.config, db)
    before.stats.getStats(before)
    expected = _timeline(before, small, bring_in)
    def cache_rows():
        cursor.execute("SELECT gametypeId, playerId, seats, position, n, totalProfit FROM HudCache "
                       "ORDER BY gametypeId, playerId, seats, position")
        return [tuple(row) for row in cursor.fetchall()]

    cached = cache_rows()
    assert cached and all(row[4] > 0 for row in cached)
    db.rebuild_cache(None, None, "HudCache")
    assert cache_rows() == cached
    after = hand_factory(hand_id, db.config, db)
    after.stats.getStats(after)
    assert _timeline(after, small, bring_in) == expected


def test_stud8_native_third_street_prices():
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    hand = PokerStars(config=Config(file="HUD_config.xml.example"), in_path="synthetic", autostart=False).processHand(
        STUD8.read_text(encoding="utf-8")
    )
    decisions = [d for (street, _), d in _timeline(hand, Decimal("400"), Decimal("120")).items() if street == 0]
    assert [(d.player, d.live_price, d.can_complete, d.full_raises, d.full_bets_used) for d in decisions] == [
        ("Hero", Decimal("120"), True, 0, 0),
        ("Player0", Decimal("400"), False, 0, 1),
        ("Hero", Decimal("800"), False, 1, 2),
        ("Player0", Decimal("1200"), False, 2, 3),
    ]


@pytest.mark.integration
@pytest.mark.skipif(os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0),
                    reason="Disposable SQL servers require a non-root POSIX account")
@pytest.mark.parametrize("backend", ENGINES)
@pytest.mark.parametrize(("fixture", "small", "bring_in", "expected"), BACKEND_CASES)
def test_stud_completion_on_disposable_server(legacy_config, backend, fixture, small, bring_in, expected):
    from tools.wave9_database_parity import _server

    # Short socket paths are required on macOS and Linux.
    with tempfile.TemporaryDirectory(prefix="fpdb-stud-", dir="/tmp" if os.name == "posix" else None) as temporary:
        with _server(backend, Path(temporary), os.environ.get("FPDB_STUD_MYSQL_BINARY")) as params:
            legacy_config.get_db_parameters().update(params)
            db = Database(legacy_config)
            importer = None
            try:
                db.recreate_tables()
                importer = Importer(None, {"testData": False, "threads": 1}, legacy_config, sql=None)
                importer.database.disconnect()
                importer.database = db
                importer.setCallHud(False)
                _check_completion_reload(importer, db, fixture, small, bring_in, expected)
                _check_after_rebuild(db, small, bring_in)
            finally:
                if importer is not None:
                    importer.database = None
                    importer.close()
                db.disconnect()

@pytest.mark.parametrize(("stack", "complete", "short"), [
    (".99", False, True), ("1", True, False), ("1.01", True, False),
])
def test_completion_stack_boundary(stack, complete, short):
    rules = {0: FixedLimitRules(Decimal("1"), 4, stud_bring_in=Decimal(".25"), rule_provenance="test")}
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [], "THIRD": [("B", "bringin", Decimal(".25")),
         ("H", "completes", Decimal(".75"), Decimal("1"), Decimal(".25"), False)]},
        ("BLINDSANTES", "THIRD"), {"B": Decimal("10"), "H": Decimal(stack)},
        {0: Decimal("1")}, 4, rules_by_street=rules,
    )
    decision = timeline[(0, 2)]
    assert decision.can_complete is complete
    assert decision.short_completion_all_in is short
    assert decision.completion_required == decision.completion_target == Decimal("1")


@pytest.mark.parametrize(("counts", "bets"), [(True, [0, 1, 2]), (False, [0, 0, 1])])
def test_completion_cap_policy(counts, bets):
    rules = {0: FixedLimitRules(Decimal("400"), 4, stud_bring_in=Decimal("120"),
                               completion_counts_toward_cap=counts, rule_provenance="test")}
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [], "THIRD": [("B", "bringin", Decimal("120")),
         ("H", "completes", Decimal("400"), Decimal("400"), Decimal("120"), False),
         ("B", "raises", Decimal("680"), Decimal("800"), Decimal("280"), False),
         ("H", "calls", Decimal("400"), False)]},
        ("BLINDSANTES", "THIRD"), {"B": Decimal("2000"), "H": Decimal("2000")},
        {0: Decimal("400")}, 4, rules_by_street=rules,
    )
    decisions = list(timeline.values())
    assert [d.full_bets_used for d in decisions] == bets
    assert [d.full_raises for d in decisions] == [0, 0, 1]


def test_completion_requires_responder_and_known_target():
    actions = {"BLINDSANTES": [], "THIRD": [("B", "bringin", Decimal(".25")), ("H", "calls", Decimal(".25"), False)]}
    for stack, bring_in, expected, reason in [
        (".25", Decimal(".25"), False, "no_responsive_opponent"),
        ("10", None, None, None),
    ]:
        rules = {0: FixedLimitRules(Decimal("1"), 4, stud_bring_in=bring_in, rule_provenance="test")}
        decision = fixed_limit_timeline(actions, ("BLINDSANTES", "THIRD"),
            {"B": Decimal(stack), "H": Decimal("10")}, {0: Decimal("1")}, 4, rules_by_street=rules)[(0, 2)]
        assert decision.can_complete is expected
        if reason:
            assert decision.reason == reason


def test_engine_names_are_validated():
    assert _engines(" postgresql, mysql ") == ["postgresql", "mysql"]
    for invalid in ("myql", "mysql,mysql"):
        with pytest.raises(pytest.UsageError):
            _engines(invalid)

def test_ante_only_all_in_is_not_a_responder():
    rules = {0: FixedLimitRules(Decimal("1"), 4, stud_bring_in=Decimal(".25"), rule_provenance="test")}
    timeline = fixed_limit_timeline(
        {"BLINDSANTES": [("A", "ante", Decimal(".25"))],
         "THIRD": [("B", "bringin", Decimal(".25")), ("C", "calls", Decimal(".25"), False)]},
        ("BLINDSANTES", "THIRD"), {"A": Decimal(".25"), "B": Decimal("10"), "C": Decimal("10")},
        {0: Decimal("1")}, 4, rules_by_street=rules,
    )
    decision = timeline[(0, 3)]
    assert decision.responders == ("B",)
    assert decision.can_complete is True
