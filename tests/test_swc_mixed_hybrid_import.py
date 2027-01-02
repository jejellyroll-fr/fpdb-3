"""Exercise mixed native hands through the real SQLite importer."""

import json
import shutil
import sqlite3
from copy import deepcopy
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.http_capture_db_import import import_http_capture_hand
from fpdb_3_legacy.swc_native_capture import (
    _native_draw_street,
    native_hand_is_publicly_importable,
    normalize_native_hands,
    promote_native_board_importability,
)
from tests.test_swc_native_draw_import import _groups, _messages

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/swc_mixed_anonymized.json"


def test_board_button_uses_previous_occupied_seat():
    hand = next(h for h in json.loads(FIXTURE.read_text()) if h["game"]["category"] == "omahahi")
    player = next(p for p in hand["players"] if p.get("seat_idx") == 4)
    player["seat_idx"] = 3
    hand["steps"] = []
    hand["native_seat_ledger"] = {"closed": True}
    hand["metadata"]["importability"].update(dealer_hand_started=True, dealer_hand_complete=True)
    hand["metadata"].pop("board_verified", None)
    promote_native_board_importability([hand])
    assert hand["buttonpos"] == 3
    assert hand["metadata"]["board_verified"]


@pytest.fixture
def mixed_db(tmp_path):
    shutil.copyfile(ROOT / "HUD_config.xml", tmp_path / "HUD_config.xml")
    config = Config(file=str(tmp_path / "HUD_config.xml"))
    params = config.get_db_parameters()
    path = tmp_path / "mixed.sqlite3"
    params.update({"db-server": "sqlite", "db-backend": 4, "db-databaseName": str(path), "db-path": ""})
    config.get_db_parameters = lambda: params
    schema = Database(config)
    schema.recreate_tables()
    schema.close_connection()
    db = Database(config)
    yield db, path
    db.close_connection()


def test_mixed_rotation_imports_once_and_preserves_split_pots(mixed_db):
    db, path = mixed_db
    hands = json.loads(FIXTURE.read_text())
    assert {h["game"]["category"] for h in hands} == {
        "holdem",
        "omahahi",
        "omahahilo",
        "studhi",
        "studhilo",
        "razz",
        "27_1draw",
        "27_3draw",
        "badugi",
        "badeucey",
        "badacey",
    }
    assert all(native_hand_is_publicly_importable(h) for h in hands)
    for hand in hands:
        result = import_http_capture_hand(db, hand)
        assert result.status == "imported", (hand["game"]["category"], result)
        assert import_http_capture_hand(db, hand).status == "duplicate"
    with sqlite3.connect(path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM Hands").fetchone()[0] == len(hands)
        assert connection.execute("SELECT COUNT(*) FROM Hands WHERE tourneyId IS NULL").fetchone()[0] == 0
        assert connection.execute("SELECT COUNT(DISTINCT category) FROM Gametypes").fetchone()[0] == len(hands)
        assert any(len(h["collections"]) > 1 for h in hands)
        for hand in hands:
            if len(hand["collections"]) > 1:
                row = connection.execute("SELECT id FROM Hands WHERE siteHandNo = ?", (hand["hand_id"],)).fetchone()
                assert row is not None
                winners = connection.execute(
                    "SELECT winnings FROM HandsPlayers WHERE handId = ? AND winnings > 0", row
                ).fetchall()
                assert sorted(value for (value,) in winners) == sorted(
                    c["amount_native"] * 100 for c in hand["collections"]
                )


@pytest.mark.parametrize("round_number,street", [(2, "DEAL"), (3, "DRAWONE"), (4, "DRAWONE")])
def test_five_card_draw_uses_single_draw_streets(round_number, street):
    assert _native_draw_street("fivedraw", round_number) == street


def test_five_card_draw_synthetic_protocol_path(mixed_db):
    # This is a protocol simulation. No complete real 5-Card Draw capture is available yet.
    group = deepcopy(_groups()[0])
    group["label"] = "5 Card Draw"
    for hand in group["hands"]:
        hand["limit"] = "fl"
    hands = normalize_native_hands(_messages(group), raw_ref="synthetic-five-card")
    imported = [h for h in hands if native_hand_is_publicly_importable(h)]
    assert imported and all(h["game"]["category"] == "fivedraw" for h in imported)
    db, _ = mixed_db
    assert import_http_capture_hand(db, imported[0]).status == "imported"


@pytest.mark.parametrize(
    "label,category",
    [
        ("Drawmaha", "drawmaha_high"),
        ("Drawmaha 2-7", "drawmaha"),
        ("Sviten Special", "sviten"),
        ("Drawmadugi", "drawmadugi"),
    ],
)
def test_hybrids_keep_evidence_but_do_not_import_unproven_rules(label, category):
    group = deepcopy(_groups()[0])
    group["label"] = label
    hands = normalize_native_hands(_messages(group), raw_ref="synthetic-hybrid")
    assert all(h["game"]["category"] == category for h in hands)
    assert all("hybrid_board_candidates" in h for h in hands)
    assert any(h["action_evidence"] for h in hands)
    assert all(not native_hand_is_publicly_importable(h) for h in hands)
