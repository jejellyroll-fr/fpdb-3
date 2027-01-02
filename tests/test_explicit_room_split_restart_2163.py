"""Compare separate first imports with isolated controls across room boundaries."""

import itertools
import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from tests.helpers.analytics_golden import build_config
from tests.test_explicit_room_permutations_2163 import identities, sample
from tests.test_provenance_server_restarts_2163 import _import
from tests.test_stars_room_boundaries_2163 import history

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


@pytest.mark.parametrize("backend", ENGINES)
def test_split_first_imports_with_unsupported_boundaries(tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-split-explicit-", dir="/tmp"))
            config.get_db_parameters().update(stack.enter_context(
                _server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY"))
            ))
        db = Database(config)
        try:
            db.recreate_tables()
        finally:
            db.disconnect()

        rooms = ("MPLPoker", "SupremaPoker", "PokerBros", "PokerMaster")
        controls = {}
        expected = {}
        for index, room in enumerate(rooms):
            number = 1000 + index
            path = tmp_path / f"control-{index}.txt"
            path.write_text(sample(room, number), encoding="utf-8")
            assert _import(config, path) == (1, 0, 0)
            actual = identities(config)
            assert actual[number][0] == room
            controls[room] = actual[number]
            expected[number] = actual[number]

        invalid = history("MysteryPoker", 9999)
        number = 2000
        for third in rooms[2:]:
            for order in itertools.permutations((*rooms[:2], third)):
                paths = []
                hands = []
                for position, room in enumerate(order):
                    number += 1
                    hand = sample(room, number)
                    path = tmp_path / f"split-{number}.txt"
                    parts = (invalid, hand) if position % 2 == 0 else (hand, invalid)
                    path.write_text("\n".join(parts), encoding="utf-8")
                    assert _import(config, path)[:2] == (1, 0)
                    expected[number] = controls[room]
                    paths.append(path)
                    hands.append(hand)
                assert identities(config) == expected

                mixed = tmp_path / f"replay-{number}.txt"
                mixed.write_text("\n".join((invalid, *reversed(hands), invalid)), encoding="utf-8")
                assert _import(config, mixed)[:2] == (0, len(paths))
                assert identities(config) == expected
