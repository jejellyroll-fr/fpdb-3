"""Player-level blind accounting, including synthetic order changes (#1591)."""

from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.WinamaxToFpdb import Winamax

ROOT = Path(__file__).resolve().parents[1] / "regression-test-files/cash/Winamax/Flop"
CASES = [
    ("PLO-5max-EUR-2.00-4.00-201412.sb.oop.txt", {"Incognito 4": "2", "Incognito 2": "2", "Hero": "4"}, {"Incognito 2": "2"}, "4"),
    ("5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt", {"Player4": "2", "Player2": "2", "Player0": "4"}, {"Player2": "2"}, "4"),
    ("PLO-5max-EUR-1.00-2.00-201611.post.both.txt", {"Player2": "1", "Player3": "2", "Player4": "3"}, {"Player4": "1"}, "2"),
]


class Config:
    def get_import_parameters(self):
        return {"saveActions": True, "callFpdbHud": False, "cacheSessions": False, "publicDB": False, "importFilters": []}

    def get_site_id(self, sitename):
        assert sitename.lower() == "winamax"
        return 15


def reorder_posts(text):
    start = text.index("*** ANTE/BLINDS ***")
    end = text.index("Dealt to ", start)
    block = text[start:end].splitlines(keepends=True)
    posts = block[1:]
    return text[:start] + block[0] + "".join(
        [line for line in posts if " out of position" in line]
        + [line for line in posts if " out of position" not in line]
    ) + text[end:]


@pytest.mark.parametrize("filename,debits,dead,bb", CASES)
@pytest.mark.parametrize("reordered", [False, True], ids=["native", "synthetic"])
def test_blinds_preserve_each_player_and_live_bet(tmp_path, monkeypatch, filename, debits, dead, bb, reordered):
    text = (ROOT / filename).read_text(encoding="utf-8").split("\n\n")[0] + "\n"
    if reordered:
        text = reorder_posts(text)
    path = tmp_path / "hand.txt"
    path.write_text(text, encoding="utf-8")
    read_blinds = Winamax.readBlinds
    snapshots = []

    def capture_blinds(parser, hand):
        before = dict(hand.stacks)
        read_blinds(parser, hand)
        snapshots.append((
            {name: before[name] - value for name, value in hand.stacks.items()},
            dict(hand.pot.common), dict(hand.pot.committed),
            hand.lastBet["PREFLOP"], list(hand.actions["BLINDSANTES"]),
        ))

    monkeypatch.setattr(Winamax, "readBlinds", capture_blinds)
    list(Winamax(config=Config(), in_path=str(path), autostart=True).getProcessedHands())
    [(actual, common, committed, last_bet, actions)] = snapshots
    expected = {name: Decimal(value) for name, value in debits.items()}
    assert {name: value for name, value in actual.items() if value} == expected
    assert {name: value for name, value in common.items() if value} == {
        name: Decimal(value) for name, value in dead.items()
    }
    assert last_bet == Decimal(bb)
    assert sum(committed.values()) + sum(common.values()) == sum(expected.values())
    assert sum(1 for player, _, amount, _ in actions if player == next(iter(dead)) and amount) == 1


@pytest.mark.parametrize(
    "posted,nominal,blind",
    [("15", "15", "30"), ("0.50€", "2", "4"), ("1.50€", "2", "4"), ("3€", "2", "4")],
)
def test_out_of_position_without_normal_sb_and_short_all_in(tmp_path, monkeypatch, posted, nominal, blind):
    """Use a real Hand and pot, stopping before the unrelated voluntary actions."""
    path = tmp_path / "hand.txt"
    path.write_text((ROOT / CASES[0][0]).read_text(encoding="utf-8"), encoding="utf-8")
    read_blinds = Winamax.readBlinds

    class BlindsRead(Exception):
        pass

    def check_blinds(parser, hand):
        hand.sb, hand.bb = Decimal(nominal), Decimal(blind)
        hand.handText = f"Incognito 2 posts small blind {posted} out of position\nHero posts big blind {blind}"
        before = dict(hand.stacks)
        read_blinds(parser, hand)
        amount = Decimal(posted.removesuffix("€"))
        assert before["Incognito 2"] - hand.stacks["Incognito 2"] == amount
        dead = min(amount, Decimal(nominal))
        assert hand.pot.common["Incognito 2"] == dead
        assert hand.pot.committed["Incognito 2"] == amount - dead
        assert hand.pot.committed["Hero"] == Decimal(blind)
        assert hand.lastBet["PREFLOP"] == Decimal(blind)
        assert sum(a[0] == "Incognito 2" for a in hand.actions["BLINDSANTES"]) == 1
        raise BlindsRead

    monkeypatch.setattr(Winamax, "readBlinds", check_blinds)
    with pytest.raises(BlindsRead):
        list(Winamax(config=Config(), in_path=str(path), autostart=True).getProcessedHands())


def test_combined_post_above_nominal_stakes_is_rejected(tmp_path, monkeypatch):
    path = tmp_path / "hand.txt"
    path.write_text((ROOT / CASES[0][0]).read_text(encoding="utf-8"), encoding="utf-8")
    read_blinds = Winamax.readBlinds

    class Checked(Exception):
        pass

    def check_blinds(parser, hand):
        hand.sb, hand.bb = Decimal("2"), Decimal("4")
        hand.handText = "Incognito 2 posts small blind 8 out of position\nHero posts big blind 4"
        with pytest.raises(FpdbParseError):
            read_blinds(parser, hand)
        raise Checked

    monkeypatch.setattr(Winamax, "readBlinds", check_blinds)
    with pytest.raises(Checked):
        list(Winamax(config=Config(), in_path=str(path), autostart=True).getProcessedHands())


@pytest.mark.parametrize("reordered", [False, True], ids=["native", "synthetic"])
@pytest.mark.parametrize(
    "filename,category,raises",
    [
        (CASES[0][0], "omahahi", [("Incognito 3", "12"), ("Hero", "40")]),
        (CASES[1][0], "5_omahahi", [("Player3", "20"), ("Player0", "68")]),
        ("NLHE-5max-EUR-1-2-201201.Hero.Sitting.Out.txt", "holdem", []),
    ],
)
def test_native_and_reordered_game_and_raise_to(tmp_path, filename, category, raises, reordered):
    text = (ROOT / filename).read_text(encoding="utf8").split("\n\n")[0] + "\n"
    if reordered:
        original = text
        if " out of position" in text:
            text = reorder_posts(text)
        else:
            text = text.replace("Player1 posts small blind 1€\nPlayer2 posts big blind 2€",
                                "Player2 posts big blind 2€\nPlayer1 posts small blind 1€")
        assert text != original
    path = tmp_path / "hand.txt"
    path.write_text(text, encoding="utf8")
    [hand] = list(Winamax(config=Config(), in_path=str(path), autostart=True).getProcessedHands())
    assert hand.gametype["category"] == category
    assert [(a[0], a[3]) for a in hand.actions["PREFLOP"] if a[1] == "raises"] == [
        (name, Decimal(amount)) for name, amount in raises
    ]
    if filename == CASES[1][0]:
        assert [(a[0], a[3]) for a in hand.actions["FLOP"] if a[1] == "raises"] == [("Player3", Decimal("165.24"))]
