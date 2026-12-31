"""Source-labelled preflop controls for #1449 and #1450.

The four base histories are the synthetic reproductions in the issues.
Expected values below are derived from the posted blinds, prices, stacks
and action order, independently of the statistics calculators.
"""

from dataclasses import replace
from pathlib import Path

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from tests.helpers.declared_history import add_declared_fixture

FIXTURES = Path(__file__).parent / "fixtures" / "wave3_preflop"


class Config:
    def get_import_parameters(self):
        return {
            "saveActions": True,
            "callFpdbHud": False,
            "cacheSessions": False,
            "publicDB": False,
            "importFilters": [],
            "handCount": 0,
            "fastFold": False,
            "ringFilter": True,
            "tourneyFilter": True,
        }

    def get_site_id(self, _sitename):
        return 32


def parse(text):
    parser = PokerStars(config=Config())
    parser.obs = text
    parser.index = 0
    parser.readFile = lambda: True
    hands = parser.allHandsAsList()
    assert len(hands) == 1
    hand = parser.processHand(hands[0])
    stats = DerivedStats()
    stats.getStats(hand)
    return hand, stats.handsplayers


def source(number):
    return (FIXTURES / (number + ".txt")).read_text(encoding="utf-8")


@pytest.mark.parametrize("seat", ["Small", "Big"])
def test_99000000002_call_only_seats_keep_vpip_but_no_raise(seat):
    _, players = parse(source("99000000002"))
    p = players[seat]
    assert (p["street0VPIChance"], p["street0VPI"]) == (True, False)
    assert (p["street0AggrChance"], p["street0_3BChance"]) == (False, False)


@pytest.mark.parametrize("stack,expected", [("0.20", False), ("0.30", False), ("10", True)])
def test_99000000011_posted_blind_is_included_in_price(stack, expected):
    text = source("99000000011").replace("Big ($0.20 in chips)", f"Big (${stack} in chips)")
    _, players = parse(text)
    p = players["Big"]
    # 0.30 total price minus 0.10 already posted = 0.20 to call.
    assert p["street0VPIChance"] is True
    assert (p["street0AggrChance"], p["street0_3BChance"], p["street0_SqueezeChance"]) == (expected,) * 3
    assert (p["street0_3BDone"], p["street0_SqueezeDone"]) == (False, False)


@pytest.mark.parametrize("deep", [False, True])
def test_99000000005_same_fold_different_responder(deep):
    text = source("99000000005")
    if deep:
        text = text.replace("Big ($1 in chips)", "Big ($10 in chips)")
        text = text.replace("to $1 and is all-in", "to $1")
    hand, players = parse(text)
    p = players["Btn"]
    assert (p["street0AggrChance"], p["street0Aggr"]) == (True, True)
    assert (p["street0_FoldTo3BChance"], p["street0_FoldTo3BDone"]) == (True, True)
    assert (p["street0_4BChance"], p.get("street0_4BDone", False)) == (deep, False)
    actions = hand.actions[hand.actionStreets[1]]
    index = next(i for i, a in enumerate(actions) if a[:2] == ("Btn", "folds"))
    assert hand_decision_timeline(hand).decisions[(hand.actionStreets[1], index)].can_raise is deep


@pytest.mark.parametrize(
    "price,increment,reopened",
    [
        ("0.40", "0.10", False),
        ("0.50", "0.20", True),
        ("0.60", "0.30", True),
    ],
)
def test_99000000007_reopening_against_live_caller(price, increment, reopened):
    text = source("99000000007").replace("Big ($0.40 in chips)", f"Big (${price} in chips)")
    text = text.replace("raises $0.10 to $0.40", f"raises ${increment} to ${price}")
    text = text.replace("Uncalled bet ($0.10)", f"Uncalled bet (${increment})")
    _, players = parse(text)
    # The opener last raised to .30 by .20. A live caller remains behind.
    assert players["Btn"]["street0_4BChance"] is reopened
    assert players["Btn"]["street0_FoldTo3BDone"] is True
    assert players["Btn"].get("street0_4BDone", False) is False
    # Once the opener folds, the caller has nobody able to answer a raise.
    assert players["Small"]["street0_C4BChance"] is False


def _unknown_rights(monkeypatch, actor, hand_id=None):
    from fpdb_3_legacy import derived_stats_preflop

    original = derived_stats_preflop.hand_decision_timeline

    def timeline(hand):
        result = original(hand)
        if result.decisions is None or (hand_id is not None and str(hand.handid) != hand_id):
            return result
        decisions = {
            key: replace(decision, actions=replace(decision.actions, can_raise=None))
            if decision.player == actor and decision.can_raise is True else decision
            for key, decision in result.decisions.items()
        }
        return replace(result, decisions=decisions)

    monkeypatch.setattr(derived_stats_preflop, "hand_decision_timeline", timeline)


@pytest.mark.parametrize("kind", ["squeeze", "opener"])
def test_unverified_right_is_unknown_in_player_stats(monkeypatch, kind):
    if kind == "squeeze":
        _unknown_rights(monkeypatch, "Big")
        _, players = parse(source("99000000011").replace("Big ($0.20 in chips)", "Big ($10 in chips)"))
        p = players["Big"]
        assert p["street0_3BChance"] is None
        assert p["street0_SqueezeChance"] is None
        assert p["street0_3BDone"] is False
    else:
        _unknown_rights(monkeypatch, "Btn")
        text = source("99000000005").replace("Big ($1 in chips)", "Big ($10 in chips)")
        text = text.replace("to $1 and is all-in", "to $1")
        _, players = parse(text)
        p = players["Btn"]
        assert p["street0_4BChance"] is None
        assert p["street0_FoldTo3BDone"] is True
        assert p["street0_4BDone"] is False


def test_player_hand_flag_preserves_unknown_and_known_opportunities():
    from fpdb_3_legacy.derived_stats_preflop import _record_preflop_flag

    stats = {"chance": False}
    _record_preflop_flag(stats, "chance", None)
    _record_preflop_flag(stats, "chance", False)
    assert stats["chance"] is None
    _record_preflop_flag(stats, "chance", True)
    _record_preflop_flag(stats, "chance", None)
    _record_preflop_flag(stats, "chance", False)
    assert stats["chance"] is True


def scenario(kind):
    if kind == "squeeze":
        base = source("99000000011")
        # A posted .10 leaves .10, .20, or 9.90, respectively.
        histories = [
            base,
            base.replace("99000000011", "990000000111").replace("Big ($0.20 in chips)", "Big ($0.30 in chips)"),
            base.replace("99000000011", "990000000112").replace("Big ($0.20 in chips)", "Big ($10 in chips)"),
        ]
        actor = "Big"
        expected = {
            "99000000011": (0, 0, 0, 0),
            "990000000111": (0, 0, 0, 0),
            "990000000112": (1, 0, 1, 0),
        }
        fields = ("street0_3BChance", "street0_3BDone", "street0_SqueezeChance", "street0_SqueezeDone")
        hud_fields = ("tb_opp_0", "tb_0", "sqz_opp_0", "sqz_0")
        position = "B"
    else:
        base = source("99000000005")
        histories = [
            base,
            base.replace("99000000005", "990000000051")
            .replace("Big ($1 in chips)", "Big ($10 in chips)")
            .replace("to $1 and is all-in", "to $1"),
        ]
        actor = "Btn"
        expected = {
            "99000000005": (1, 1, 1, 1, 0, 0),
            "990000000051": (1, 1, 1, 1, 1, 0),
        }
        fields = (
            "street0AggrChance",
            "street0Aggr",
            "street0_FoldTo3BChance",
            "street0_FoldTo3BDone",
            "street0_4BChance",
            "street0_4BDone",
        )
        hud_fields = ("pfr_opp", "pfr", "f3b_opp_0", "f3b_0", "fb_opp_0", "fb_0")
        position = "0"  # The stored button position is encoded as zero.

    return histories, actor, expected, fields, hud_fields, position


def verify(database, actor, fields, hud_fields, position, expected):
    c = database.get_cursor()
    columns = (
        "street0_3BChance", "street0_3BDone", "street0_SqueezeChance", "street0_SqueezeDone",
        "street0AggrChance", "street0Aggr", "street0_FoldTo3BChance", "street0_FoldTo3BDone",
        "street0_4BChance", "street0_4BDone",
    )
    indices = [columns.index(field) for field in fields]
    c.execute(
        "SELECT h.siteHandNo, hp.street0_3BChance, hp.street0_3BDone, hp.street0_SqueezeChance, hp.street0_SqueezeDone, "
        "hp.street0AggrChance, hp.street0Aggr, hp.street0_FoldTo3BChance, hp.street0_FoldTo3BDone, "
        "hp.street0_4BChance, hp.street0_4BDone FROM HandsPlayers hp "
        "JOIN Hands h ON h.id=hp.handId JOIN Players p ON p.id=hp.playerId WHERE p.name=?",
        (actor,),
    )
    actual = {str(row[0]): tuple(int(row[i + 1] or 0) for i in indices) for row in c.fetchall()}
    assert actual == expected
    totals = tuple(sum(row[i] for row in expected.values()) for i in range(len(fields)))
    queries = (
        ("HudCache", "SELECT SUM(c.street0_3BChance), SUM(c.street0_3BDone), "
         "SUM(c.street0_SqueezeChance), SUM(c.street0_SqueezeDone), SUM(c.street0AggrChance), SUM(c.street0Aggr), "
         "SUM(c.street0_FoldTo3BChance), SUM(c.street0_FoldTo3BDone), SUM(c.street0_4BChance), SUM(c.street0_4BDone) "
         "FROM HudCache c JOIN Players p ON p.id=c.playerId WHERE p.name=?"),
        ("PositionsCache", "SELECT SUM(c.street0_3BChance), SUM(c.street0_3BDone), "
         "SUM(c.street0_SqueezeChance), SUM(c.street0_SqueezeDone), SUM(c.street0AggrChance), SUM(c.street0Aggr), "
         "SUM(c.street0_FoldTo3BChance), SUM(c.street0_FoldTo3BDone), SUM(c.street0_4BChance), SUM(c.street0_4BDone) "
         "FROM PositionsCache c JOIN Players p ON p.id=c.playerId WHERE p.name=?"),
    )
    for table, query in queries:
        c.execute(query, (actor,))
        row = c.fetchone()
        assert tuple(int(row[i] or 0) for i in indices) == totals, table
    c.execute("SELECT c.position FROM PositionsCache c JOIN Players p ON p.id=c.playerId WHERE p.name=?", (actor,))
    assert [r[0] for r in c.fetchall()] == [position]
    # The actual HUD reader must return a nonempty result for each hand.
    c.execute("SELECT id FROM Hands ORDER BY id")
    hand_ids = [r[0] for r in c.fetchall()]
    assert len(hand_ids) == len(expected)
    for hand_id in hand_ids:
        hud = database.get_stats_from_hand(hand_id, "ring", num_seats=6)
        assert hud
        player_rows = [row for row in hud.values() if row.get("screen_name") == actor]
        assert len(player_rows) == 1
        assert tuple(int(player_rows[0][field] or 0) for field in hud_fields) == totals


@pytest.mark.parametrize("kind", ["squeeze", "opener"])
def test_source_decisions_survive_import_duplicate_rebuild_and_reconnect(tmp_path, kind):
    """Compare stored hand rows, HUD cache, position cache and the HUD reader."""
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from tests.helpers import analytics_golden as golden

    config = golden.build_config(tmp_path, config_file=Path(__file__).resolve().parents[1] / "HUD_config.xml.example")
    settings = config.get_import_parameters()
    settings["cacheSessions"] = True
    config.get_import_parameters = lambda: settings

    def import_file(database, path):
        importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
        importer.database.disconnect()
        importer.database = database
        try:
            assert add_declared_fixture(importer, path, "PokerStars", "PokerStars.COM")
            return importer.runImport()
        finally:
            importer.database = None
            importer.close()

    histories, actor, expected, fields, hud_fields, position = scenario(kind)

    assert not Path(config.get_db_parameters()["db-databaseName"]).exists()
    db = Database(config)
    db.recreate_tables()
    try:
        paths = []
        for i, history in enumerate(histories):
            path = tmp_path / f"hand-{i}.txt"
            path.write_text(history, encoding="utf-8")
            paths.append(path)
            assert import_file(db, path)[0] == 1
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_bytes(paths[0].read_bytes())
        assert import_file(db, duplicate)[1] == 1

        verify(db, actor, fields, hud_fields, position, expected)
        for table in ("HudCache", "PositionsCache"):
            db.rebuild_cache(None, None, table)
        verify(db, actor, fields, hud_fields, position, expected)
    finally:
        db.disconnect()
    db = Database(config)
    try:
        verify(db, actor, fields, hud_fields, position, expected)
    finally:
        db.disconnect()
