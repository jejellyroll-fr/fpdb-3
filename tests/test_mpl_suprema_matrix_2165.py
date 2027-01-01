"""Synthetic explicit-room PLO5 and currency provenance across SQL reloads."""

import os
import tempfile
from contextlib import ExitStack
from itertools import product
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.helpers.analytics_golden import build_config
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
CURRENCIES = (("USD", "$"), ("EUR", "€"), ("INR", "₹"))


def _sample(room, number, currency, symbol, plo5):
    text = history(room, number).replace("$", symbol).replace("USD", currency)
    if plo5:
        text = text.replace("Hold'em No Limit", "5 Card Omaha Pot Limit").replace("[As Kc]", "[As Kc Qd Jh Ts]")
    return text


def _import(config, source, declaration):
    db = Database(config)
    importer = Importer(None, {"testData": False, "threads": 1}, config)
    importer.database.disconnect()
    importer.database = db
    try:
        assert importer.addImportFile(str(source), source_declaration=declaration)
        return importer.runImport()[:3]
    finally:
        importer.close()


def _check_reload(config, expected):
    db = Database(config)
    try:
        cursor = db.get_cursor()
        cursor.execute("SELECT h.id,h.siteHandNo,s.name,g.category,g.currency,h.sourceResolved "
                       "FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                       "JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo")
        rows = cursor.fetchall()
        assert len(rows) == len(expected)
        for hand_id, hand_number, room, category, currency, resolved in rows:
            assert (room, category, currency, bool(resolved)) == expected[hand_number]
            restored = hand_factory(hand_id, config, db)
            assert restored.sitename == room and restored.gametype["category"] == category
            assert {p[1] for p in restored.players} == {"Aster", "Beryl"}
            assert restored.source_provenance.reason == (SourceReason.DECLARED if resolved else SourceReason.EXPLICIT)
        cursor.execute("SELECT COALESCE(SUM(n),0) FROM HudCache")
        assert cursor.fetchone()[0] == 24
        db.rebuild_hand_caches()
        cursor.execute("SELECT COALESCE(SUM(n),0) FROM HudCache")
        assert cursor.fetchone()[0] == 24
    finally:
        db.disconnect()


@pytest.mark.parametrize("backend", ENGINES)
def test_explicit_rooms_currency_and_plo5_after_restart(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-mpl-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        expected = {}
        sources = []
        number = 1000
        for room, declared in product(("MPLPoker", "SupremaPoker"), (False, True)):
            texts = []
            declaration = SourceDeclaration(room, SourceKind.NATIVE) if declared else None
            for (currency, symbol), plo5 in product(CURRENCIES, (False, True)):
                number += 1
                text = _sample(room, number, currency, symbol, plo5)
                parser = PokerStars(config, in_path="synthetic.txt", autostart=False,
                                    source_declaration=declaration)
                hand = parser.processHand(text)
                category = "5_omahahi" if plo5 else "holdem"
                assert (hand.sitename, hand.gametype["category"], hand.gametype["currency"]) == (room, category, currency)
                expected[number] = (room, category, currency, declared)
                texts.append(text)
            source = tmp_path / f"batch-{room}-{declared}.txt"
            source.write_text("\n".join(texts), encoding="utf-8")
            sources.append((source, declaration))
        for source, declaration in sources:
            assert _import(config, source, declaration) == (6, 0, 0)
        for source, declaration in reversed(sources):
            assert _import(config, source, declaration) == (0, 6, 0)
        _check_reload(config, expected)
