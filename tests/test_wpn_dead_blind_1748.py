"""WPN forced posts conserve the actual debit and do not create voluntary actions."""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_fpdb3_parser_regressions import ProbeConfig, Winning, parse

from fpdb_3_legacy.analytics_query import Query, run_query
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial
from fpdb_3_legacy.Importer import Importer
from tests.helpers.analytics_golden import build_config

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "tests/fixtures/hands/winning/plo8_cap_2026.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize("posted", ["0.50", "0.30"])
def test_dead_post_is_only_the_amount_paid(posted):
    source = SOURCE.replace("*** HOLE CARDS ***", f"bob posts dead ${posted}\n*** HOLE CARDS ***")
    if posted == "0.50":
        source = source.replace("61.95", "62.45").replace("30.98", "31.23").replace("30.97", "31.22")
    else:
        source = source.replace("61.95", "62.25").replace("30.98", "31.13").replace("30.97", "31.12")
    hand = parse(Winning, source.replace(" and did not bet", ""))
    assert hand.pot.common["bob"] == Decimal(posted)
    assert hand.pot.committed["bob"] == 0
    assert Decimal("25") - hand.stacks["bob"] == Decimal(posted)
    assert [a[1] for a in hand.actions["PREFLOP"] if a[0] == "bob"] == ["folds"]
    assert hand.totalpot == Decimal("63.50") + Decimal(posted)
    assert hand.rake == Decimal("1.55")
    hand.assembleHand()
    stats = hand.handsplayers["bob"]
    assert not stats["street0VPI"]
    assert not stats["street0OpenLimp"]
    assert not stats["street0OpenLimpChance"]
    assert not stats["raisedFirstIn"]
    assert not stats["raiseFirstInChance"]


def test_ambiguous_dead_post_is_not_invented():
    source = SOURCE.replace("*** HOLE CARDS ***", "bob posts dead $1.00\n*** HOLE CARDS ***")
    with pytest.raises(FpdbHandPartial):
        parse(Winning, source)


def test_play_money_return_counts_toward_the_blind():
    path = ROOT / "regression-test-files/cash/Winning/Flop/NLHE-9max-play-5.00-10.00-201608.HH00000000 G0.txt"
    data = path.read_bytes()
    marker = "Game started at:".encode("utf-16-le")
    index = data.index("Game ID: 698322413".encode("utf-16-le"))
    start = data.rindex(marker, 0, index)
    end = data.index(marker, index)
    hand = parse(Winning, data[start:end].decode("utf-16-le"))
    assert hand.pot.committed["barzop"] == Decimal("10")
    assert hand.pot.common["barzop"] == 0
    assert [a[1] for a in hand.actions["PREFLOP"] if a[0] == "barzop"] == ["calls"]


def test_explicit_combined_post_uses_dead_and_live_parts():
    path = ROOT / "regression-test-files/cash/Winning/Flop/NLHE-9max-USD-0.02-0.05-202104.post.dead.txt"
    hand = parse(Winning, path.read_text(encoding="utf-8"))
    assert hand.pot.common["Player8"] == Decimal("0.02")
    assert hand.pot.committed["Player8"] == Decimal("0.05")


@pytest.mark.parametrize("action", ["Player8 folds", "Player8 raises to $0.10", "Player0 raises to $0.10"])
def test_nominal_combined_post_does_not_depend_on_later_action(action):
    reader = Winning(ProbeConfig(), in_path="HH20160510 G9000123.txt", autostart=False, sitename="WinningPoker")
    reader.version = 2
    posts = []
    hand = SimpleNamespace(
        handText="Player8 posts dead $0.07",
        streets={"PREFLOP": action},
        sb=Decimal(".02"),
        bb=Decimal(".05"),
        stacks={"Player8": Decimal("6.58")},
        addBlind=lambda *args, **kwargs: posts.append((args, kwargs)),
    )
    reader._readBlinds2(hand)
    assert posts == [(("Player8", "both", "0.07"), {"actual_post": True})]


@pytest.mark.parametrize("stack", [Decimal(".05"), Decimal("6.58")])
def test_short_combined_post_requires_live_evidence_even_when_all_in(stack):
    reader = Winning(ProbeConfig(), in_path="HH20160510 G9000123.txt", autostart=False, sitename="WinningPoker")
    reader.version = 2
    posts = []
    hand = SimpleNamespace(
        handText="Player8 posts dead $0.05",
        streets={"PREFLOP": "Player8 folds"},
        sb=Decimal(".02"),
        bb=Decimal(".05"),
        stacks={"Player8": stack},
        addBlind=lambda *args, **kwargs: posts.append((args, kwargs)),
    )
    with pytest.raises(FpdbHandPartial):
        reader._readBlinds2(hand)
    hand.streets["PREFLOP"] = "Player8 calls $0.02"
    reader._readBlinds2(hand)
    assert posts == [(("Player8", "both", "0.05"), {"actual_post": True})]


def test_dead_post_persists_without_creating_a_live_blind(tmp_path):
    source = SOURCE.replace("*** HOLE CARDS ***", "bob posts dead $0.50\n*** HOLE CARDS ***")
    source = source.replace("61.95", "62.45").replace("30.98", "31.23").replace("30.97", "31.22")
    path = tmp_path / "HH20260512 G0.txt"
    path.write_text(source.replace(" and did not bet", ""), encoding="utf-8")
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    try:
        importer.addImportFile(str(path), "WinningPoker")
        assert importer.runImport()[0] == 1
    finally:
        importer.close()
    db = Database(config)
    try:
        assert db.connection.execute("SELECT finalPot FROM Hands").fetchone() == (6400,)
        assert db.connection.execute("SELECT SUM(collected), SUM(rake) FROM HandsPots").fetchone() == (6245, 155)

        def profits():
            return {
                r.group["player"]: r.value
                for r in run_query(db, Query(metric="total_profit", group_by=("player",))).rows
            }

        assert profits()["bob"] == -50
        db.rebuild_cache(None, None, "HudCache")
        assert profits()["bob"] == -50
    finally:
        db.close_connection()
