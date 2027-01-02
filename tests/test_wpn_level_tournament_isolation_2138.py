"""WPN tournament levels remain attached to hands across imports and reloads."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.WinningToFpdb import Winning
from tests.helpers.analytics_golden import build_config
from tests.test_winning_p0_settlement import OMAHA

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]

# Independent expected values, including one hand with no explicit level.
HANDS = (
    (9000002138, 90000002, "6"),
    (9000002139, 90000002, "7"),
    (9000002140, 90000003, "11"),
    (9000002141, 90000003, "12"),
    (9000002142, 90000003, None),
)


@pytest.mark.parametrize("backend", ENGINES)
def test_wpn_levels_do_not_cross_hands_or_tournaments(tmp_path, backend):
    assert backend in {"sqlite", "postgresql", "mariadb", "mysql"}
    with ExitStack() as stack:
        config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
        if backend != "sqlite":
            from tools.wave9_database_parity import _server

            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-wpn-isolation-"))
            params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
            config.get_db_parameters().update(params)
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        files = []
        for hand_no, tourney_no, level in HANDS:
            source = OMAHA.replace("9000002138", str(hand_no)).replace("90000002", str(tourney_no))
            source = source.replace("Level 6 ", f"Level {level} " if level is not None else "")
            parsed = Winning(config=config, in_path="synthetic.txt", autostart=False).processHand(source)
            assert (parsed.tourNo, parsed.level) == (str(tourney_no), level)
            path = tmp_path / f"{hand_no}.txt"
            path.write_text(source, encoding="utf-8")
            files.append(path)

        # A conflicting duplicate must not replace the original level.
        conflict = tmp_path / "conflicting-duplicate.txt"
        conflict.write_text(files[0].read_text(encoding="utf-8").replace("Level 6 ", "Level 99 "), encoding="utf-8")
        for path, expected in (
            *((path, (1, 0)) for path in files),
            *((path, (0, 1)) for path in reversed(files)),
            (conflict, (0, 1)),
        ):
            importer = Importer(None, {"testData": False, "threads": 1}, config)
            try:
                assert importer.addImportFile(
                    str(path), source_declaration=SourceDeclaration("WinningPoker", SourceKind.NATIVE)
                )
                assert importer.runImport()[:2] == expected
            finally:
                importer.close()

        db.disconnect()
        fresh = Database(config)
        stack.callback(fresh.disconnect)
        cursor = fresh.get_cursor()
        cursor.execute(
            "SELECT h.id, h.siteHandNo, t.siteTourneyNo, h.tourneyLevel "
            "FROM Hands h JOIN Tourneys t ON t.id=h.tourneyId ORDER BY h.siteHandNo"
        )
        rows = cursor.fetchall()
        assert [(int(hand_no), int(tourney_no), level) for _, hand_no, tourney_no, level in rows] == list(HANDS)
        for hand_id, _, _, level in rows:
            restored = hand_factory(hand_id, config, fresh)
            assert restored is not None
            restored.assembleHand()
            assert restored.level == level
