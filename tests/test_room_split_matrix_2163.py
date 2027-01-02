"""Synthetic split-file room ownership and restart matrix (#2163)."""

import itertools
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from tests.helpers.analytics_golden import build_config
from tests.test_provenance_server_restarts_2163 import _import, _owners
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]
ROOM_SETS = (
    ("PokerStars", "MPLPoker", "SupremaPoker"),
    ("PokerStars", "888Poker", "Hive Poker"),
    ("PokerStars", "PokerBros", "PokerMaster"),
)


@pytest.mark.parametrize("backend", ENGINES)
def test_split_room_permutations_after_reconnect(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-split-", dir="/tmp"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        expected = []
        case = 0
        for rooms in ROOM_SETS:
            for order in itertools.permutations(rooms):
                for split in (1, 2):
                    case += 1
                    numbers = {room: 10000 + case * 10 + i for i, room in enumerate(rooms)}
                    invalid = history("MysteryPoker", 90000 + case)
                    parts = (
                        [invalid, *(history(room, numbers[room]) for room in order[:split])],
                        [invalid, *(history(room, numbers[room]) for room in order[split:])],
                    )
                    paths = []
                    for part, hands in enumerate(parts):
                        path = tmp_path / f"case-{case}-{part}.txt"
                        path.write_text("\n".join(hands), encoding="utf-8")
                        paths.append(path)
                        assert _import(config, path)[0] == (split if part == 0 else 3 - split)
                    for path in reversed(paths):
                        assert _import(config, path)[0] == 0
                    expected.extend((numbers[room], "PokerStars.COM" if room == "PokerStars" else room) for room in rooms)
                    owners, _counts = _owners(config)  # includes player/site ownership check
                    assert owners == tuple(sorted(expected))
