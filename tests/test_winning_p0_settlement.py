"""Independent synthetic WPN hands for the reshuffle and explicit-ante headers."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.helpers.analytics_golden import build_config

OMAHA = """Game Hand #9000002138 - Tournament #90000002 - Omaha H/L Reshuffle (Pot Limit) - Level 6 (100/200) - 2026/01/01 12:00:00 UTC
Table '1' 4-max Seat #2 is the button
Seat 1: Open (5000)
Seat 2: Short (855)
Seat 3: Small (5000)
Seat 4: Big (5000)
Small posts the small blind 100
Big posts the big blind 200
*** HOLE CARDS ***
Open raises 250 to 450
Short calls 450
Small folds
Big calls 250
*** FLOP *** [2c 7d Jh]
Big checks
Open bets 1450
Short calls 405 and is all-in
Big folds
Uncalled bet (1045) returned to Open
*** SHOW DOWN ***
Open shows [As Ad 3c 4d] (HI - a pair of Aces)
Short shows [Ks Kd Qc Qd] (HI - a pair of Kings)
Open collected 2260 from main pot
*** SUMMARY ***
Total pot 2260 | Rake 0
Board [2c 7d Jh]
Seat 1: Open showed [As Ad 3c 4d] and won 2260 with HI - a pair of Aces
Seat 2: Short showed [Ks Kd Qc Qd] and lost with HI - a pair of Kings
Seat 3: Small (small blind) folded on the Pre-Flop
Seat 4: Big (big blind) folded on the Flop
"""

STUD = """Hand #9000002139 - 7Stud H/L (Fixed Limit) - $2.00/$4.00, Ante $0.50 - 2026/01/01 12:00:00 UTC
Sample 8-max
Seat 1: Alpha ($40.00)
Seat 2: Beta ($40.00)
Seat 3: Gamma ($40.00)
Alpha posts ante $0.50
Beta posts ante $0.50
Gamma posts ante $0.50
*** 3rd STREET ***
Main pot $1.50 | Rake $0.00
Dealt to Alpha [2c]
Dealt to Beta [3d 5h 8s]
Dealt to Gamma [4c]
Alpha brings in $1.00
Beta raises $2.00 to $2.00
Gamma folds
Alpha calls $1.00
*** 4th STREET ***
Main pot $5.50 | Rake $0.00
Dealt to Alpha [2c] [Ks]
Dealt to Beta [3d 5h 8s] [Qd]
Alpha bets $2.00
Beta calls $2.00
*** 5th STREET ***
Main pot $9.50 | Rake $0.20 | JP Fee $0.08
Dealt to Alpha [2c Ks] [Jh]
Dealt to Beta [3d 5h 8s Qd] [Tc]
Alpha checks
Beta checks
*** 6th STREET ***
Main pot $9.50 | Rake $0.20 | JP Fee $0.08
Dealt to Alpha [2c Ks Jh] [9c]
Dealt to Beta [3d 5h 8s Qd Tc] [Ad]
Alpha bets $4.00
Beta folds
Uncalled bet ($4.00) returned to Alpha
Alpha collected $9.22 from main pot
*** SUMMARY ***
Total pot $9.50 | Rake $0.20 | JP Fee $0.08
Seat 1: Alpha did not show and won $9.22
Seat 2: Beta folded on the 6th Street
Seat 3: Gamma folded on the 3rd Street
"""

FEE = """Hand #9000002140 - Holdem (No Limit) - $0.02/$0.04 - 2026/01/01 12:00:00 UTC
Sample 6-max Seat #1 is the button
Seat 1: Alpha ($10.00)
Seat 2: Gamma ($10.00)
Seat 3: Beta ($10.00)
Alpha posts ante $0.01
Gamma posts ante $0.01
Beta posts ante $0.01
Gamma posts the small blind $0.02
Beta posts the big blind $0.04
*** HOLE CARDS ***
Alpha raises $0.08 to $0.12
Gamma folds
Beta calls $0.08
*** FLOP *** [2c 7d Jh]
Beta checks
Alpha bets $4.35
Beta calls $4.35
*** TURN *** [2c 7d Jh] [Qs]
Main pot $8.99 | Rake $0.30 | JP Fee $0.14
*** RIVER *** [2c 7d Jh Qs] [9h]
Main pot $8.99 | Rake $0.30 | JP Fee $0.14
*** SHOW DOWN ***
Alpha shows [As Ad] (a pair of Aces)
Beta shows [Ks Kd] (a pair of Kings)
Alpha collected $8.55 from main pot
*** SUMMARY ***
Total pot $8.99 | Rake $0.30 | JP Fee $0.14
Board [2c 7d Jh Qs 9h]
Seat 1: Alpha showed [As Ad] and won $8.55 with a pair of Aces
Seat 2: Gamma (small blind) folded on the Pre-Flop
Seat 3: Beta showed [Ks Kd] and lost with a pair of Kings
"""


@pytest.fixture(scope="module")
def qt_application():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def assert_stud_evidence(hand):
    assert hand.gametype["ante"] == Decimal("0.50")
    assert [a[:3] for a in hand.actions["BLINDSANTES"]] == [
        (name, "ante", Decimal("0.50")) for name in ("Alpha", "Beta", "Gamma")
    ]
    assert hand.actions["THIRD"] == [
        ("Alpha", "bringin", Decimal("1.00"), False),
        ("Beta", "raises", Decimal("1.00"), Decimal("2.00"), Decimal("1.00"), False),
        ("Gamma", "folds"),
        ("Alpha", "calls", Decimal("1.00"), False),
    ]
    assert hand.pot.returned == {"Alpha": Decimal("4.00")}
    assert hand.holecards["FOURTH"]["Beta"][0] == ["Qd"]
    assert not hand.actions["SEVENTH"]


def assert_omaha_evidence(hand, *, parsed=False):
    assert hand.gametype["category"] == "omahahilo"
    assert hand.level == "6"
    if parsed:
        assert hand.tourNo == "90000002"
    assert len(hand.holecards["PREFLOP"]["Open"][1]) == 4
    if parsed:
        assert hand.pot.getTotalAtStreet("PREFLOP") == Decimal("1450")
        # Only two qualifying low ranks are on the board.
        assert len({card[0] for card in hand.board["FLOP"] if card[0] in "2345678A"}) == 2
    assert hand.pot.returned == {"Open": Decimal("1045")}
    assert hand.collectees == {"Open": Decimal("2260")}
    assert hand.actions["FLOP"] == [
        ("Big", "checks"),
        ("Open", "bets", Decimal("1450"), False),
        ("Short", "calls", Decimal("405"), True),
        ("Big", "folds"),
    ]


@pytest.mark.parametrize(
    ("source", "gross", "rake", "profits"),
    [
        (OMAHA, "2260", "0", {"Open": 140500, "Short": -85500, "Small": -10000, "Big": -45000}),
        (STUD, "9.50", "0.28", {"Alpha": 472, "Beta": -450, "Gamma": -50}),
        (FEE, "8.99", "0.44", {"Alpha": 407, "Beta": -448, "Gamma": -3}),
    ],
    ids=["omaha", "stud", "fees"],
)
@pytest.mark.usefixtures("qt_application")
def test_settlement_survives_import_and_reload(tmp_path, source, gross, rake, profits):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    path = tmp_path / "synthetic.txt"
    path.write_text(source, encoding="utf-8")
    hand = Winning(config=config, in_path=str(path), autostart=False).processHand(source)
    assert (hand.totalpot, hand.rake) == (Decimal(gross), Decimal(rake))
    if source == STUD:
        assert_stud_evidence(hand)
    elif source == OMAHA:
        assert_omaha_evidence(hand, parsed=True)
    db = Database(config)
    db.recreate_tables()
    db.close_connection()
    for expected in ((1, 0), (0, 1)):
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        try:
            importer.addImportFile(
                str(path), "Winning", source_declaration=SourceDeclaration("WinningPoker", SourceKind.NATIVE)
            )
            assert importer.runImport()[:2] == expected
        finally:
            importer.close()
    db = Database(config)
    try:
        [(hid,)] = db.connection.execute("SELECT id FROM Hands").fetchall()
        for rebuild in (False, True):
            if rebuild:
                db.rebuild_cache(None, None, "HudCache")
            rows = db.connection.execute(
                "SELECT p.name, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId WHERE hp.handId=?",
                (hid,),
            ).fetchall()
            assert dict(rows) == profits
            restored = hand_factory(hid, config, db)
            assert restored is not None
            restored.assembleHand()
            assert (restored.totalpot, restored.rake) == (Decimal(gross), Decimal(rake))
            if source == STUD:
                assert_stud_evidence(restored)
            elif source == OMAHA:
                assert_omaha_evidence(restored)
                assert db.connection.execute(
                    "SELECT t.siteTourneyNo FROM Hands h JOIN Tourneys t ON t.id=h.tourneyId WHERE h.id=?",
                    (hid,),
                ).fetchone() == (90000002,)
            from fpdb_3_legacy.GuiReplayer import GuiReplayer
            from fpdb_3_legacy.replay_render import RenderOptions, render_frame_image

            replayer = GuiReplayer.__new__(GuiReplayer)
            replayer._format_hand_info = lambda _hand: ""
            model = replayer._build_replay_model(restored)
            assert model.states
            rendered = render_frame_image(restored, len(model.states) - 1, RenderOptions(skin_from_env=False))
            assert not rendered.image.isNull()
    finally:
        db.close_connection()


def test_stud_conflicting_ante_is_rejected(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = Winning(config=config, in_path="synthetic.txt", autostart=False)
    with pytest.raises(FpdbParseError, match="Posted ante conflicts"):
        parser.processHand(STUD.replace("Gamma posts ante $0.50", "Gamma posts ante $0.60"))
    with pytest.raises(FpdbParseError, match="Duplicate posted ante"):
        parser.processHand(STUD.replace("Gamma posts ante $0.50", "Gamma posts ante $0.50\nGamma posts ante $0.50"))


def test_reshuffle_folded_card_can_return_to_deck_but_live_card_cannot(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = Winning(config=config, in_path="synthetic.txt", autostart=False)
    # Small folded preflop, before the turn was dealt. ACR returns folded
    # preflop cards to the deck (https://www.acrpoker.eu/software/acr-reshuffle/).
    source = OMAHA.replace(
        "Seat 3: Small (small blind) folded on the Pre-Flop",
        "Seat 3: Small mucked [2c 6c 8c 9c] and lost with a pair",
    )
    source = source.replace("[2c 7d Jh]", "[2d 7d Jh]").replace(
        "*** SHOW DOWN ***", "*** TURN *** [2d 7d Jh] [2c]\n*** SHOW DOWN ***"
    )
    source = source.replace("Board [2d 7d Jh]", "Board [2d 7d Jh 2c]")
    hand = parser.processHand(source)
    assert "2c" in hand.holecards["PREFLOP"]["Small"][1]
    assert hand.board["TURN"] == ["2c"]
    with pytest.raises(FpdbParseError, match="Duplicate live card"):
        parser.processHand(OMAHA.replace("[As Ad 3c 4d]", "[2c Ad 3c 4d]"))
    # A flop fold occurs after the flop is dealt, so its cards cannot be reused.
    with pytest.raises(FpdbParseError, match="Duplicate live card"):
        parser.processHand(OMAHA.replace("[Ks Kd Qc Qd]", "[2c Kd Qc Qd]"))
    with pytest.raises(FpdbParseError, match="Duplicate cards held by active"):
        parser.processHand(OMAHA.replace("[Ks Kd Qc Qd]", "[As Kd Qc Qd]"))


def test_five_card_hilo_reshuffle_retains_all_private_cards(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = Winning(config=config, in_path="synthetic.txt", autostart=False)
    source = (
        OMAHA.replace("Omaha H/L Reshuffle", "5Card Omaha H/L Reshuffle")
        .replace("As Ad 3c 4d", "As Ad 3c 4d 5c")
        .replace("Ks Kd Qc Qd", "Ks Kd Qc Qd 6c")
    )
    hand = parser.processHand(source)
    assert hand.gametype["category"] == "5_omaha8"
    assert hand.holecards["PREFLOP"]["Open"][1] == ["As", "Ad", "3c", "4d", "5c"]
    assert hand.holecards["PREFLOP"]["Short"][1] == ["Ks", "Kd", "Qc", "Qd", "6c"]


def test_five_card_cash_summary_reconciles_once(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    parser = Winning(config=config, in_path="synthetic.txt", autostart=False)
    source = (
        FEE.replace("Holdem (No Limit)", "5Card Omaha H/L Reshuffle (Pot Limit)")
        .replace("As Ad", "As Ad 3c 4d 5c")
        .replace("Ks Kd", "Ks Kd Qc Qd 6c")
    )
    hand = parser.processHand(source)
    assert hand.gametype["category"] == "5_omaha8"
    assert hand.totalpot == Decimal("8.99")
    assert hand.collectees == {"Alpha": Decimal("8.55")}
    assert hand.totalpot == sum(hand.collectees.values()) + Decimal("0.30") + Decimal("0.14")
    assert sum(hand.pot.committed.values()) + sum(hand.pot.common.values()) == Decimal("8.99")
    with pytest.raises(FpdbParseError):
        parser.processHand(source.replace("$8.55", "$8.54"))


def test_omaha_tournament_ledger_before_storage(tmp_path):
    config = build_config(tmp_path, config_file="HUD_config.xml.example")
    hand = Winning(config=config, in_path="synthetic.txt", autostart=False).processHand(OMAHA)
    assert_omaha_evidence(hand, parsed=True)
    hand.calculate_net_collected()
    assert hand.net_collected == {
        "Open": Decimal("1405"),
        "Short": Decimal("-855"),
        "Small": Decimal("-100"),
        "Big": Decimal("-450"),
    }
