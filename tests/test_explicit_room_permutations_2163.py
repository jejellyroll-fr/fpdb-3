"""Compare synthetic explicit-room imports with isolated controls after restart."""

import itertools
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config
from tests.test_provenance_server_restarts_2163 import _import
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
ROOMS = ("MPLPoker", "SupremaPoker", "PokerBros", "PokerMaster", "PokerStars")


def test_fallback_split_uses_room_boundaries(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    samples = [sample(room, 1000 + index) for index, room in enumerate(ROOMS)]
    samples.insert(2, history("MysteryPoker", 9999))
    assert parser._split_multiple_hands("\n".join(samples)) == [text.strip() for text in samples]


def sample(room, number):
    text = history(room, number)
    if room == "SupremaPoker":
        text = text.replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        )
    return text


def identities(config):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        cursor.execute(
            "SELECT h.id,h.siteHandNo,s.name,g.category,g.currency,h.tourneyId "
            "FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo"
        )
        rows = cursor.fetchall()
        cursor.execute(
            "SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id=hp.handId "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Players p ON p.id=hp.playerId "
            "WHERE p.siteId<>g.siteId"
        )
        assert cursor.fetchone()[0] == 0
        cursor.execute(
            "SELECT COUNT(*) FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
            "JOIN Tourneys t ON t.id=h.tourneyId JOIN TourneyTypes tt ON tt.id=t.tourneyTypeId "
            "WHERE tt.siteId<>g.siteId"
        )
        assert cursor.fetchone()[0] == 0
        result = {}
        for hand_id, number, room, category, currency, tourney in rows:
            hand = hand_factory(hand_id, config, db)
            assert hand.sitename == room
            result[int(number)] = (
                room, category, currency, bool(tourney), hand.source_provenance.reason,
                tuple(sorted(player[1] for player in hand.players)),
            )
        return result
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ENGINES)
def test_explicit_room_orders_split_and_restart(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-explicit-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        controls = {}
        for index, room in enumerate(ROOMS):
            number = 1000 + index
            path = tmp_path / f"control-{index}.txt"
            path.write_text(sample(room, number), encoding="utf-8")
            assert _import(config, path) == (1, 0, 0)
            controls[room] = identities(config)[number]
            assert controls[room][0] == ("PokerStars.COM" if room == "PokerStars" else room)
            assert controls[room][3] == (room == "SupremaPoker")

        invalid = history("MysteryPoker", 9999)
        expected = {1000 + index: controls[room] for index, room in enumerate(ROOMS)}
        number = 2000
        for third in ("PokerBros", "PokerMaster"):
            for order in itertools.permutations(("MPLPoker", "SupremaPoker", third)):
                hands = []
                for room in order:
                    number += 1
                    hands.append(sample(room, number))
                    expected[number] = controls[room]
                path = tmp_path / f"mixed-{number}.txt"
                path.write_text("\n".join((invalid, hands[0], invalid, hands[1], hands[2], invalid)), encoding="utf-8")
                assert _import(config, path)[:2] == (3, 0)
                assert identities(config) == expected
                for index, text in enumerate(reversed(hands)):
                    split = tmp_path / f"replay-{number}-{index}.txt"
                    split.write_text(text, encoding="utf-8")
                    assert _import(config, split) == (0, 1, 0)
                assert identities(config) == expected
