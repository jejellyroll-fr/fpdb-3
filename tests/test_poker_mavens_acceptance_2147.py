"""Acceptance regressions for Poker Mavens tournament Hold'em (#2147).

Every history here is synthetic. The two settlement patterns follow the issue's
published figures, and the other games are routing controls only. None of them
is declared native, except where a test checks reload of stored results.
"""

from decimal import Decimal

import pytest

from fpdb_3_legacy.Hand import HoldemOmahaHand, hand_factory
from fpdb_3_legacy.poker_mavens_hand import populate_mavens_holdem
from fpdb_3_legacy.poker_mavens_import import MavensImportResult, import_mavens_file
from fpdb_3_legacy.poker_mavens_text import (
    UnsupportedMavensGame,
    read_mavens_header,
    read_mavens_settlement,
)
from tests.test_poker_mavens_text_2147 import example

_HOLDEM = "NL Hold'em (100+5) - Blinds 150/300 Ante 25"


def _import(importer, path, **kwargs):
    return import_mavens_file(
        importer, path, server_scope="test-server", server_timezone="UTC", buyin_currency="USD",
        max_seats=6, **kwargs,
    )


def _legacy(text):
    return text.replace("Version: PM8.00\n", "").replace("Type: Tournament (#42)\n", "")


def _players(db):
    cursor = db.get_cursor()
    try:
        cursor.execute(
            "SELECT p.name, hp.startCash, hp.totalProfit FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId"
        )
        return {name: (start, profit) for name, start, profit in cursor.fetchall()}
    finally:
        cursor.close()


def _reload(db, config):
    cursor = db.get_cursor()
    try:
        cursor.execute("SELECT id FROM Hands")
        (hand_id,) = cursor.fetchone()
    finally:
        cursor.close()
    return hand_factory(hand_id, config, db)


def _model(config, text):
    return HoldemOmahaHand(
        config, None, "PokerMavens",
        {"type": "tour", "base": "hold", "category": "holdem", "limitType": "nl", "sb": "150", "bb": "300"},
        text, builtFrom="HTTP_CAPTURE",
    )


def test_ante_all_in_stays_non_negative_after_reload(tmp_path, importer, fresh_db, legacy_config):
    path = tmp_path / "ante.txt"
    path.write_text(example())
    assert _import(importer, path, native_declared=True) == MavensImportResult(1, 0, 0, 0)
    stored = _players(fresh_db)
    # Amounts are stored in hundredths: 7,476 stacks, +7,551, -7,476 and three -25.
    assert stored == {
        "Aster": (747600, 755100), "Beryl": (747600, -747600),
        "Cedar": (100000, -2500), "Dune": (100000, -2500), "Elm": (100000, -2500),
    }
    assert all(start + profit >= 0 for start, profit in stored.values())
    assert stored["Beryl"][0] + stored["Beryl"][1] == 0
    hand = _reload(fresh_db, legacy_config)
    assert hand.totalpot == 15027
    assert [players for _amount, players in hand.pot.pots] == [{"Aster", "Beryl"}]
    assert hand.stacks == {"Aster": 0, "Beryl": 0, "Cedar": 975, "Dune": 975, "Elm": 975}


def test_unmatched_wager_is_refunded_once_and_not_a_side_pot(tmp_path, importer, fresh_db, legacy_config):
    path = tmp_path / "refund.txt"
    path.write_text(example(True))
    assert _import(importer, path, native_declared=True).stored == 1
    assert _players(fresh_db) == {"Aster": (907500, 407500), "Beryl": (407500, -407500)}
    hand = _reload(fresh_db, legacy_config)
    assert hand.totalpot == 8150
    assert hand.pot.returned == {"Aster": Decimal(5000)}
    assert len(hand.pot.pots) == 1
    assert hand.collectees == {"Aster": Decimal(8150)}


def test_tournament_prizes_are_not_hand_chips(tmp_path, importer, fresh_db):
    text = example(True).replace(
        "Aster wins Pot (8150)",
        "Aster wins Pot (8150)\nBeryl finishes tournament in place #2\n"
        "Aster finishes tournament in place #1 and wins 300 chips",
    )
    ledger = read_mavens_settlement(text, read_mavens_header(text))
    assert ledger.awards == {"Aster": 8150, "Beryl": 0}
    assert ledger.net == {"Aster": 4075, "Beryl": -4075}
    path = tmp_path / "prize.txt"
    path.write_text(text)
    assert _import(importer, path).stored == 1
    assert _players(fresh_db) == {"Aster": (907500, 407500), "Beryl": (407500, -407500)}
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT rank, winnings, winningsCurrency FROM TourneysPlayers")
        assert cursor.fetchall() == [(None, None, None)] * 2
        cursor.execute("SELECT prizepool FROM Tourneys")
        assert cursor.fetchall() == [(None,)]
    finally:
        cursor.close()


def test_client_copy_keeps_only_the_viewer_cards(legacy_config):
    text = example(True).replace(
        "** Hole Cards ** [2 players]", "** Hole Cards ** [2 players]\nDealt to Aster [Ah Kh] sorted"
    ).replace("Seat 1: Aster (+4075) [?? ??] Won", "Seat 1: Aster (+4075) [Ah Kh] Won")
    hand = _model(legacy_config, text)
    populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert hand.hero == "Aster"
    assert hand.holecards["PREFLOP"]["Aster"][1] == ["Ah", "Kh"]
    assert "Beryl" not in hand.holecards["PREFLOP"]
    assert not hand.shown


def test_masked_showdown_cards_stay_unknown(legacy_config):
    text = example(True).replace(
        "Seat 2: Beryl (-4075) [?? ??] Lost", "Seat 2: Beryl (-4075) [Qs ??] Showdown with a Pair"
    )
    hand = _model(legacy_config, text)
    populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert hand.holecards["PREFLOP"]["Beryl"][1] == ["Qs", "0x"]
    assert "Aster" not in hand.holecards["PREFLOP"]


@pytest.mark.parametrize("change", [
    ("** Hole Cards ** [2 players]",
     "** Hole Cards ** [2 players]\nDealt to Aster [Ah Kh]\nDealt to Beryl [Qs Qd]"),
    ("** Hole Cards ** [2 players]", "** Hole Cards ** [2 players]\n** 3rd Street **"),
    ("Aster wins Pot (8150)", "** Draw **\nAster wins Pot (8150)"),
    ("Aster wins Pot (8150)", "** First Draw **\nAster wins Pot (8150)"),
])
def test_hold_em_hand_with_foreign_structure_is_refused(legacy_config, change):
    text = example(True).replace(*change)
    hand = _model(legacy_config, text)
    with pytest.raises(ValueError):
        populate_mavens_holdem(hand, text, server_timezone="UTC")
    assert not hand.players


def test_bring_in_is_not_silently_skipped():
    text = example(True).replace("Aster posts small blind 500", "Aster brings in for 500")
    with pytest.raises(ValueError, match="chip movement"):
        read_mavens_settlement(text, read_mavens_header(text))


def _variant(text, game, hand_number):
    return text.replace(_HOLDEM, game).replace("700-2", hand_number)


@pytest.mark.parametrize("game, reason", [
    ("Limit Stud (100+5) - Stakes 150/300 Ante 25", "game"),
    ("Limit Razz (100+5) - Stakes 150/300 Ante 25", "game"),
    ("Limit Stud-5 (100+5) - Stakes 150/300 Ante 25", "game"),
    ("Limit Drawmaha (100+5) - Stakes 150/300", "game"),
    ("NL Drawmaha (100+5) - Blinds 150/300 Ante 25", "game"),
    ("Limit Badeucy (100+5) - Stakes 150/300", "game"),
    ("Limit Badacey (100+5) - Stakes 150/300", "game"),
    ("Limit A-5 Triple Draw (100+5) - Stakes 150/300", "game"),
    ("Limit Hold'em (100+5) - Stakes 150/300", "game"),
    ("PL Omaha (100+5) - Blinds 150/300 Ante 25", "game"),
    ("NL 6+Hold'em (100+5) - Blinds 0/0 Ante 25", "game"),
])
def test_complete_other_games_are_named_unsupported(game, reason):
    text = _variant(example(), game, "700-2")
    header = read_mavens_header(text)
    assert reason in header.unsupported_reason
    assert not header.supported
    with pytest.raises(UnsupportedMavensGame):
        read_mavens_settlement(text, header)


def test_partial_signatures_are_still_not_games():
    with pytest.raises(ValueError, match="signature") as error:
        read_mavens_header("Hand #700-2 - 2026-01-02 12:00:00\nGame: Limit Stud (100+5) - Stakes 2/4")
    assert not isinstance(error.value, UnsupportedMavensGame)
    # Ring games remain outside the signature of this tournament importer.
    with pytest.raises(ValueError, match="signature"):
        read_mavens_header(example().replace("(100+5)", "(400 - 2000)"))


_STUD_BODY = """Aster posts ante 25
Beryl posts ante 25
** Hole Cards ** [2 players]
** 3rd Street **
Dealt to Aster [Kd]
Dealt to Beryl [4c]
Beryl brings in for 150
Aster folds
Beryl wins Pot (200)
** Summary **
Board: [], Rabbit: [], Players: 2, Pots: 1, Total: 200, Rake: 0, End: Fold
Seat 1: Aster (-25) [?? ?? Kd] Folded on 3rd Street
Seat 2: Beryl (+25) [?? ?? 4c] Won without Showdown"""


def _stud(hand_number, versioned):
    lines = [f"Hand #{hand_number} - 2026-01-02 12:05:00",
             "Game: Limit Stud (100+5) - Stakes 150/300 Ante 25", "Site: Example"]
    lines += ["Version: PM8.00", "Table: Test", "Type: Tournament (#42)"] if versioned else ["Table: Test"]
    lines += ["Seat 1: Aster (7476)", "Seat 2: Beryl (7476)"]
    return "\n".join(lines) + "\n" + _STUD_BODY


def test_legacy_stud_routing_control_preserves_neighbours(tmp_path, importer, fresh_db):
    first = _legacy(example()).replace("700-2", "700-1")
    last = _legacy(example(True)).replace("700-2", "700-3")
    path = tmp_path / "legacy-mixed.txt"
    path.write_text("\n".join(("Starting tournament 42", first, _stud("700-2", versioned=False), last)))
    assert _import(importer, path) == MavensImportResult(2, 0, 0, 0, 1)
    cursor = fresh_db.get_cursor()
    try:
        # Undeclared synthetic examples never count as native player sessions.
        cursor.execute("SELECT COUNT(*), SUM(sourceResolved) FROM Hands")
        assert cursor.fetchone() == (2, 0)
        for query in ("SELECT COUNT(*) FROM HudCache", "SELECT COUNT(*) FROM SessionsCache"):
            cursor.execute(query)
            assert cursor.fetchone() == (0,)
    finally:
        cursor.close()


def test_pm8_variants_and_later_versions_are_rejected_by_name(tmp_path, importer, fresh_db):
    variants = [
        _stud("700-2", versioned=True),
        _variant(example(), "Limit Stud-5 (100+5) - Stakes 150/300 Ante 25", "700-3"),
        _variant(example(), "NL Drawmaha (100+5) - Blinds 150/300 Ante 25", "700-4"),
        _variant(example(), "Limit Badeucy (100+5) - Stakes 150/300 Ante 25", "700-5"),
        _variant(example(), "Limit Badacey (100+5) - Stakes 150/300 Ante 25", "700-6"),
        _variant(example(), "Limit A-5 Triple Draw (100+5) - Stakes 150/300 Ante 25", "700-7"),
        example().replace("700-2", "700-8").replace("PM8.00", "PM9.00"),
    ]
    truncated = example().replace("700-2", "700-9").split("** Summary **")[0]
    first = example().replace("700-2", "700-1")
    last = example(True).replace("700-2", "700-10")
    path = tmp_path / "pm8-mixed.txt"
    path.write_text("\n".join((first, *variants, truncated, last)))
    assert _import(importer, path) == MavensImportResult(2, 0, 0, 1, len(variants))
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM Hands")
        assert cursor.fetchone() == (2,)
    finally:
        cursor.close()


def test_cli_reports_unsupported_hands(tmp_path, legacy_config, fresh_db, monkeypatch, capsys):
    import importlib

    from fpdb_3_legacy.poker_mavens_cli import main

    config_module = importlib.import_module("fpdb_3_legacy.Configuration")
    db_module = importlib.import_module("fpdb_3_legacy.Database")
    monkeypatch.setattr(config_module, "Config", lambda **_kwargs: legacy_config)

    class ExistingDatabase(db_module.Database):
        def __new__(cls, _config):
            return fresh_db

    monkeypatch.setattr(db_module, "Database", ExistingDatabase)
    monkeypatch.setattr(fresh_db, "disconnect", lambda: None)
    config = tmp_path / "config.xml"
    config.write_text("test")
    history = tmp_path / "history.txt"
    history.write_text("\n".join((example(True), _stud("700-3", versioned=True))))
    args = [str(history), "--config", str(config), "--server-scope", "test-server",
            "--timezone", "UTC", "--buyin-currency", "USD", "--max-seats", "6"]
    assert main(args) == 1
    assert "Stored 1; duplicates 0; conflicts 0; invalid 0; unsupported 1" in capsys.readouterr().out
