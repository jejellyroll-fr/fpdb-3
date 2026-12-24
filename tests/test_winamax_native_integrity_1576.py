"""Winamax #1576 characterization. A label alone does not establish a five-card low game.

The native 2016 label is ambiguous. Keep the legacy mapping visible here until
independent native split-award evidence supports a change. The constructed
split below is a parser probe, not evidence about a Winamax client.
"""

from __future__ import annotations

import shutil
from contextlib import ExitStack
from decimal import Decimal
from itertools import combinations
from pathlib import Path

import pytest

from fpdb_3_legacy import Card
from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.GuiReplayer import hidden_card_count
from fpdb_3_legacy.replay_render import format_hand_info
from fpdb_3_legacy.WinamaxSummary import WinamaxSummary
from fpdb_3_legacy.WinamaxToFpdb import Winamax
from tools.corpus import run as corpus

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "regression-test-files/cash/Winamax/Flop"
FIVE_AMBIGUOUS = "5-Card-PLO8-6max-EUR-1.00-2.00-201611.txt"
FIVE_HIGH = "5-Card-PLO-6max-EUR-5.00-10.00-201703.format2.txt"
FOUR_HIGH = "PLO-5max-EUR-1.00-2.00-201611.post.both.txt"
FOUR_SPLIT = "PLO8-2max-play-0.05-0.10-201610.export.txt"


@pytest.mark.parametrize(
    ("filename", "label", "category", "board", "awards", "rake"),
    [
        (FIVE_AMBIGUOUS, "5 Card Omaha Hi/Lo", "5_omahahi", "Kh 4c 9c 3c 5s", {"Player0": "154.50"}, "1.50"),
        ("PLO8-6max-EUR-1.00-2.00-201611.txt", "Omaha Hi/Lo", "omahahilo", "Ac 5s 4h 5d Qc", {"Hero": "9.91"}, "0.69"),
        (
            "5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt",
            "5 Card Omaha Hi/Lo",
            "5_omahahi",
            "Ts 8d Td Kd Jh",
            {"Player3": "471.48"},
            "3",
        ),
        (FIVE_HIGH, "Omaha5", "5_omahahi", "9s Ts Kc 3h Td", {"vilou_12": "498"}, "2"),
    ],
)
def test_pinned_native_1576(config, filename, label, category, board, awards, rake):
    text = _first_hand(filename)
    assert f" - {label} pot limit" in text.splitlines()[0]
    hand = Winamax(config, autostart=False).processHand(text)
    assert (hand.gametype["category"], hand.gametype["limitType"]) == (category, "pl")
    assert " ".join(hand.board["FLOP"] + hand.board["TURN"] + hand.board["RIVER"]) == board
    assert hand.collectees == {name: Decimal(amount) for name, amount in awards.items()}
    assert hand.rake == Decimal(rake)
    assert all(len(cards[1]) == (5 if category == "5_omahahi" else 4) for cards in hand.holecards["PREFLOP"].values())


@pytest.mark.parametrize(
    ("label", "category"),
    [("5 Card Omaha Hi/Lo", "5_omahahi"), ("Omaha 5", "5_omahahi"), ("Omaha", "omahahi"), ("Omaha Hi/Lo", "omahahilo")],
)
def test_constructed_summary_game_labels(label, category):
    text = (
        f" : Pot Limit {label} (123)\nBuy-In : 0€ + 0€\nRegistered players : 10\n"
        "Tournament started 2020/01/01 12:00:00 UTC\nYou played 1min\nYou finished in 1st place\n"
    )
    summary = WinamaxSummary.__new__(WinamaxSummary)
    summary.gametype = {}
    match = summary.re_summary_tourney_info.search(text)
    assert match is not None
    summary._parse_gametype(match.groupdict())
    assert summary.gametype == {"limitType": "pl", "category": category}


@pytest.fixture
def config(tmp_path: Path) -> Config:
    path = tmp_path / "HUD_config.xml"
    shutil.copy(ROOT / "HUD_config.xml.example", path)
    return Config(file=str(path))


def _first_hand(filename: str) -> str:
    return (FIXTURES / filename).read_text(encoding="utf-8").split("\n\n")[0]


def _qualifies_low(hole: list[str], board: list[str]) -> bool:
    """Independent Omaha eight-or-better eligibility using exactly two plus three."""
    ranks = {rank: value for value, rank in enumerate("A2345678", start=1)}

    def low(cards: tuple[str, ...]) -> bool:
        values = [ranks.get(card[0], 99) for card in cards]
        return len(set(values)) == 5 and max(values) <= 8

    return any(low(h + b) for h in combinations(hole, 2) for b in combinations(board, 3))


@pytest.mark.parametrize(
    ("filename", "category", "cards", "label"),
    [
        (FOUR_HIGH, "omahahi", 4, "Pot Limit Omaha "),
        (FOUR_SPLIT, "omahahilo", 4, "Pot Limit Omaha Hi/Lo "),
        (FIVE_HIGH, "5_omahahi", 5, "Pot Limit 5 Card Omaha "),
        (FIVE_AMBIGUOUS, "5_omahahi", 5, "Pot Limit 5 Card Omaha "),
    ],
)
def test_native_headers_cards_and_replay_labels(config: Config, filename: str, category: str, cards: int, label: str):
    parser = Winamax(config, autostart=False)
    text = _first_hand(filename)
    game = parser.determineGameType(text)
    assert (game["base"], game["category"], game["limitType"]) == ("hold", category, "pl")
    hand = parser.processHand(text)
    assert hand.gametype["category"] == category
    assert all(len(entry[1]) == cards for entry in hand.holecards["PREFLOP"].values())
    assert hidden_card_count(category) == cards
    assert format_hand_info(hand).startswith(label)


def test_native_ambiguous_five_card_hand_reconciles_without_a_low_award(config: Config):
    text = _first_hand(FIVE_AMBIGUOUS)
    assert "5 Card Omaha Hi/Lo pot limit" in text
    assert "Hero collected 84€ from side pot 1" in text
    assert "Player0 collected 154.50€ from main pot" in text
    hand = Winamax(config, autostart=False).processHand(text)
    hand.totalPot()
    board = hand.board["FLOP"] + hand.board["TURN"] + hand.board["RIVER"]
    assert board == ["Kh", "4c", "9c", "3c", "5s"]
    assert _qualifies_low(["2h", "7s"], board)
    for player in ("Hero", "Player0"):
        assert not _qualifies_low(hand.holecards["PREFLOP"][player][1], board)
    # The source calls the 84 a side pot. FPDB treats it as an unmatched bet.
    assert hand.pot.returned == {"Hero": Decimal("84")}
    assert hand.collectees == {"Player0": Decimal("154.50")}
    assert hand.rake == Decimal("1.50")
    assert hand.totalpot == Decimal("156")
    assert sum(hand.collectees.values()) + hand.rake + hand.pot.returned["Hero"] == Decimal("240")
    # No qualifying low in the shown hands cannot settle the variant.
    assert hand.gametype["category"] == "5_omahahi"


def test_constructed_five_card_split_exposes_label_ambiguity(config: Config):
    # This is deliberately constructed from a four-card split fixture. It is
    # not an independently obtained native five-card history.
    text = (
        _first_hand(FOUR_SPLIT)
        .replace("Omaha8 pot limit", "5 Card Omaha Hi/Lo pot limit")
        .replace("[5s Qd 2s 3s]", "[5s Qd 2s 3s 9d]")
        .replace("[Jd 7s Js 8c]", "[Jd 7s Js 8c Kd]")
    )
    hand = Winamax(config, autostart=False).processHand(text)
    board = hand.board["FLOP"] + hand.board["TURN"] + hand.board["RIVER"]
    assert _qualifies_low(hand.holecards["PREFLOP"]["Hero"][1], board)
    assert hand.collectees == {"Player0": Decimal("0.47"), "Hero": Decimal("0.46")}
    # Characterize the current mapping even for a constructed split. Changing
    # production requires independent native evidence for this label.
    assert hand.gametype["category"] == "5_omahahi"


def test_native_variants_survive_sql_import_and_reimport(tmp_path: Path):
    shutil.copy(ROOT / "HUD_config.xml.example", tmp_path / "HUD_config.xml")
    files = (
        FIVE_AMBIGUOUS,
        FIVE_HIGH,
        FOUR_HIGH,
        FOUR_SPLIT,
        "PLO8-6max-EUR-1.00-2.00-201611.txt",
        "5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt",
    )
    with ExitStack() as stack:
        importer, _, _ = corpus._open_importer(stack, tmp_path)  # noqa: SLF001
        cursor = importer.database.get_cursor()
        snapshots = []
        for attempt in range(2):
            folder = tmp_path / str(attempt)
            folder.mkdir()
            for filename in files:
                target = folder / filename
                shutil.copy(FIXTURES / filename, target)
                assert importer.addImportFile(str(target), "auto")
            stored, duplicates, partial, skipped, errors, _elapsed = importer.runImport()
            assert (stored, duplicates, partial, skipped, errors) == (
                (6, 0, 0, 0, 0) if attempt == 0 else (0, 6, 0, 0, 0)
            )
            cursor.execute(
                "SELECT H.siteHandNo,G.category,G.limitType,G.currency,"
                "H.boardcard1,H.boardcard2,H.boardcard3,H.boardcard4,H.boardcard5 "
                "FROM Hands H JOIN Gametypes G ON H.gametypeId=G.id ORDER BY H.siteHandNo"
            )
            hands = cursor.fetchall()
            cursor.execute(
                "SELECT H.siteHandNo,P.name,HP.winnings,HP.committed,"
                "HP.card1,HP.card2,HP.card3,HP.card4,HP.card5 "
                "FROM Hands H JOIN HandsPlayers HP ON HP.handId=H.id "
                "JOIN Players P ON P.id=HP.playerId ORDER BY H.siteHandNo,P.name"
            )
            players = cursor.fetchall()
            cursor.execute(
                "SELECT H.siteHandNo,HP.hiLo,P.name,HP.collected FROM Hands H "
                "JOIN HandsPots HP ON HP.handId=H.id JOIN Players P ON P.id=HP.playerId "
                "WHERE H.siteHandNo=8976324443 ORDER BY HP.hiLo"
            )
            pots = cursor.fetchall()
            cursor.execute(
                "SELECT H.siteHandNo FROM Hands H JOIN Gametypes G ON H.gametypeId=G.id "
                "WHERE G.category = ? ORDER BY H.siteHandNo",
                ("5_omahahi",),
            )
            five_card_filter = cursor.fetchall()
            cursor.execute(
                "SELECT SUM(HP.collected) FROM Hands H JOIN HandsPots HP ON HP.handId=H.id "
                "WHERE H.siteHandNo=9247976238"
            )
            split_total = cursor.fetchone()[0]
            assert five_card_filter == [(9247976232,), (9273404970,), (9630554604,)]
            assert split_total == 991
            snapshots.append((hands, players, pots))

    assert snapshots[0] == snapshots[1]
    hands, players, pots = snapshots[0]
    assert [(row[0], row[1], row[2], row[3]) for row in hands] == [
        (8976324443, "omahahilo", "pl", "play"),
        (9247976232, "5_omahahi", "pl", "EUR"),
        (9247976238, "omahahilo", "pl", "EUR"),
        (9260931103, "omahahi", "pl", "EUR"),
        (9273404970, "5_omahahi", "pl", "EUR"),
        (9630554604, "5_omahahi", "pl", "EUR"),
    ]
    assert hands[1][4:] == tuple(Card.encodeCard(card) for card in ("Kh", "4c", "9c", "3c", "5s"))
    assert [row[1:4] for row in players if row[0] == 9247976232] == [
        ("Hero", 0, 7800),
        ("Player0", 15450, 7800),
    ]
    source_cards = {"Hero": "3h Ah Jc Ts 9s", "Player0": "Th Ac Tc Td As"}
    assert {row[1]: row[4:] for row in players if row[0] == 9247976232} == {
        name: tuple(Card.encodeCard(card) for card in cards.split()) for name, cards in source_cards.items()
    }
    assert pots == [(8976324443, "h", "Player0", 47), (8976324443, "l", "Hero", 46)]
