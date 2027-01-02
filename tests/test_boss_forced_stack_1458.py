"""Synthetic Boss all-ins with omitted antes and uncalled excess."""

import os
import tempfile
from contextlib import ExitStack
from decimal import Decimal as D
from pathlib import Path

import pytest

from fpdb_3_legacy.BossToFpdb import Boss
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline
from fpdb_3_legacy.replay_render import build_replay_model
from tools.wave9_database_parity import _server


def _history(pot):
    return f'''<HISTORY ID="900001458" SESSION="session900001458.xml" TABLE="Synthetic" GAME="GAME_THM" GAMETYPE="GAME_TYPE" GAMEKIND="GAMEKIND_TOURNAMENT" TABLECURRENCY="USD" LIMIT="NL" STAKES="10/20" DATE="1767268800" TABLETOURNEYID="900001458" WIN="{pot}" LOSS="0">
<PLAYER NAME="Alpha" SEAT="1" AMOUNT="102" STATE="STATE_PLAYING" DEALER="Y"></PLAYER>
<PLAYER NAME="Beta" SEAT="2" AMOUNT="1000" STATE="STATE_PLAYING" DEALER="N"></PLAYER>
<ACTION TYPE="HAND_BLINDS" PLAYER="Alpha" KIND="HAND_SB" VALUE="10"></ACTION>
<ACTION TYPE="HAND_BLINDS" PLAYER="Beta" KIND="HAND_BB" VALUE="20"></ACTION>
<ACTION TYPE="HAND_DEAL" PLAYER="Alpha">
<CARD LINK="0"></CARD>
<CARD LINK="12"></CARD></ACTION>
<ACTION TYPE="HAND_DEAL" PLAYER="Beta">
<CARD LINK="13"></CARD>
<CARD LINK="25"></CARD></ACTION>
<ACTION TYPE="ACTION_ALLIN" PLAYER="Alpha" VALUE="102"></ACTION>
<ACTION TYPE="ACTION_FOLD" PLAYER="Beta"></ACTION>
<SHOWDOWN NAME="HAND_SHOWDOWN" POT="{pot}">
<RESULT PLAYER="Alpha" WIN="{pot}" HAND="WIN"></RESULT>
</SHOWDOWN>
</HISTORY>'''


@pytest.mark.parametrize(("pot", "ante", "raise_to", "returned"), [
    (44, D(2), D(100), D(80)),
    (40, D(0), D(102), D(82)),
])
def test_inferred_ante_reserves_stack_before_uncalled_return(pot, ante, raise_to, returned):
    config = Config(file="HUD_config.xml.example")
    hand = Boss(config=config, in_path="synthetic", autostart=False).processHand(_history(pot))
    assert hand.gametype["type"] == "tour"
    action = next(a for a in hand.actions["PREFLOP"] if a[1] == "raises")
    assert action[3] == raise_to and action[-1] is True
    assert hand.pot.returned["Alpha"] == returned
    assert hand.pot.antes.get("Alpha", D(0)) == ante
    assert hand.pot.antes.get("Beta", D(0)) == ante
    assert min(hand.stacks.values()) == 0
    assert hand.totalpot == pot
    assert sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) == pot
    assert dict(hand.pot.committed) == {"Alpha": D(20), "Beta": D(20)}
    assert hand.stacks == {"Alpha": D(0), "Beta": D(980) - ante}
    stats = DerivedStats()
    stats.getStats(hand)
    assert not stats.handsplayers["Beta"]["street0VPI"]
    timeline = hand_decision_timeline(hand)
    assert timeline.decisions is not None
    alpha, beta = (timeline.decisions[("PREFLOP", i)] for i in (0, 1))
    assert (alpha.live_price, alpha.street_commitment, alpha.to_call, alpha.minimum_full_raise_to) == (20, 10, 10, 40)
    assert (alpha.pot_before, alpha.dead_contribution, alpha.remaining_stack) == (30 + 2 * ante, ante, 92 - ante)
    assert alpha.can_raise and beta.can_call and beta.can_raise is False
    assert (beta.live_price, beta.to_call) == (raise_to, raise_to - 20)
    a, b = (stats.handsplayers[name] for name in ("Alpha", "Beta"))
    assert (a["raiseFirstInChance"], a["raisedFirstIn"], a["street0OpenLimpChance"], a["street0OpenLimp"]) == (
        True, True, True, False,
    )
    assert (b["street0VPIChance"], b["street0VPI"], b["raiseFirstInChance"], b["street0OpenLimpChance"],
            b["stealChance"], b["street0_3BDone"]) == (True, False, False, False, False, False)


def _limp_history():
    return _history(44).replace(
        '<ACTION TYPE="ACTION_ALLIN" PLAYER="Alpha" VALUE="102"></ACTION>\n'
        '<ACTION TYPE="ACTION_FOLD" PLAYER="Beta"></ACTION>',
        '<ACTION TYPE="ACTION_CALL" PLAYER="Alpha" VALUE="20"></ACTION>\n'
        '<ACTION TYPE="ACTION_CHECK" PLAYER="Beta"></ACTION>\n'
        '<ACTION TYPE="HAND_BOARD" VALUE="BOARD_FLOP" POT="44">\n'
        '<CARD LINK="27"></CARD>\n<CARD LINK="29"></CARD>\n<CARD LINK="31"></CARD></ACTION>\n'
        '<ACTION TYPE="ACTION_BET" PLAYER="Beta" VALUE="10"></ACTION>\n'
        '<ACTION TYPE="ACTION_FOLD" PLAYER="Alpha"></ACTION>',
    ).replace('<RESULT PLAYER="Alpha"', '<RESULT PLAYER="Beta"')


def test_boss_free_big_blind_check_is_not_a_voluntary_entry():
    hand = Boss(config=Config(file="HUD_config.xml.example"), in_path="synthetic", autostart=False).processHand(_limp_history())
    stats = DerivedStats()
    stats.getStats(hand)
    timeline = hand_decision_timeline(hand)
    alpha, beta = (timeline.decisions[("PREFLOP", i)] for i in (0, 1))
    assert alpha.can_call and alpha.can_raise and alpha.to_call == 10
    assert beta.can_check and not beta.can_call and beta.to_call == 0
    a, b = (stats.handsplayers[name] for name in ("Alpha", "Beta"))
    assert (a["raiseFirstInChance"], a["raisedFirstIn"], a["street0OpenLimpChance"], a["street0OpenLimp"]) == (
        True, False, True, True,
    )
    assert not b["street0VPI"] and not b["raiseFirstInChance"] and not b["street0OpenLimp"]
    assert hand.pot.antes == {"Alpha": 2, "Beta": 2}


def _engines():
    names = list(filter(None, os.environ.get("FPDB_BOSS1458_ENGINES", "").split(",")))
    if len(set(names)) != len(names) or any(n not in {"postgresql", "mariadb", "mysql"} for n in names):
        raise pytest.UsageError("FPDB_BOSS1458_ENGINES requires unique SQL backend names")
    return names


def _rows(db):
    cursor = db.get_cursor()
    try:
        cursor.execute("""SELECT p.name, hp.common, hp.committed, hp.winnings, hp.totalProfit,
                          hp.street0VPIChance, hp.street0VPI, hp.raiseFirstInChance, hp.raisedFirstIn,
                          hp.street0OpenLimpChance, hp.street0OpenLimp, hp.stealChance, hp.stealDone,
                          hp.street0_3BChance, hp.street0_3BDone
                          FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId ORDER BY p.name""")
        return [tuple(row) for row in cursor.fetchall()]
    finally:
        cursor.close()


def _cache_rows(db):
    cursor = db.get_cursor()
    try:
        cursor.execute("""SELECT p.name,h.n,h.raiseFirstInChance,h.raisedFirstIn,
                          h.street0OpenLimpChance,h.street0OpenLimp,h.street0VPIChance,h.street0VPI
                          FROM HudCache h JOIN Players p ON p.id=h.playerId ORDER BY p.name,h.styleKey""")
        return [tuple(row) for row in cursor.fetchall()]
    finally:
        cursor.close()


def _open_db(stack, config, engine, tmp_path):
    db_params = config.get_db_parameters()
    config.get_db_parameters = lambda: db_params
    if engine == "sqlite":
        config.get_db_parameters().update({"db-backend": Database.SQLITE, "db-server": "sqlite",
                                           "db-databaseName": str(tmp_path / "boss.db")})
    else:
        folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-boss1458-", dir="/tmp"))  # pylint: disable=consider-using-with
        config.get_db_parameters().update(stack.enter_context(
            _server(engine, Path(folder), os.environ.get("FPDB_BOSS1458_MYSQL_BINARY"))
        ))
    db = Database(config)
    stack.callback(db.disconnect)
    db.recreate_tables()
    return db


@pytest.mark.parametrize("engine", ["sqlite", *_engines()])
@pytest.mark.parametrize(("pot", "ante", "limp"), [(44, 2, False), (40, 0, False), (44, 2, True)])
def test_boss_forced_money_survives_import_and_replay(tmp_path, engine, pot, ante, limp):
    config = Config(file="HUD_config.xml.example")
    source = tmp_path / "synthetic.txt"
    source.write_text(_limp_history() if limp else _history(pot), encoding="utf-8")
    with ExitStack() as stack:
        db = _open_db(stack, config, engine, tmp_path)
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.database.disconnect()
        importer.database = db
        importer.setCallHud(False)
        stack.callback(importer.close)
        assert importer.addImportFile(str(source), "Boss")
        assert importer.runImport()[:2] == (1, 0)
        before = _rows(db)
        expected = [
            ("Alpha", ante * 100, 2000, pot * 100, (pot - 20 - ante) * 100,
             True, True, True, True, True, False, True, True, False, False),
            ("Beta", ante * 100, 2000, 0, -(20 + ante) * 100,
             True, False, False, False, False, False, False, False, False, False),
        ]
        if limp:
            expected = [
                ("Alpha", 200, 2000, 0, -2200, True, True, True, False, True, True, True, False, False, False),
                ("Beta", 200, 2000, 4400, 2200, True, False, False, False, False, False, False, False, False, False),
            ]
        assert before == expected
        importer.clearFileList()
        assert importer.addImportFile(str(source), "Boss")
        assert importer.runImport()[:2] == (0, 1)
        db.rebuild_cache(None, None, "HudCache")
        db.commit()
        expected_cache = [
            ("Alpha", 1, 1, int(not limp), 1, int(limp), 1, 1),
            ("Beta", 1, 0, 0, 0, 0, 1, 0),
        ]
        assert _cache_rows(db) == expected_cache
        db.disconnect()
        reopened = Database(config)
        try:
            assert _rows(reopened) == before
            assert _cache_rows(reopened) == expected_cache
            cursor = reopened.get_cursor()
            try:
                cursor.execute("SELECT id FROM Hands")
                ((hand_id,),) = cursor.fetchall()
                hand = hand_factory(hand_id, config, reopened)
                model = build_replay_model(hand, info="")
                final = model.states[-1]
                # The unmatched portion is returned before the award is shown.
                assert (final.players["Alpha"].stack, final.players["Beta"].stack) == (82 - ante, 980 - ante)
                if limp:
                    assert final.players["Beta"].returned == 10
                else:
                    assert final.players["Alpha"].returned == 82 - ante
            finally:
                cursor.close()
        finally:
            reopened.disconnect()
