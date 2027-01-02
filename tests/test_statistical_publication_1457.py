"""Synthetic transaction controls for the test-only repair coordinator."""

import os
import tempfile
from contextlib import ExitStack
from pathlib import Path

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.statistical_repair import SQLiteMaintenanceLock, preview
from tests.helpers import statistical_repair_harness as harness
from tests.helpers.analytics_golden import build_config
from tests.helpers.disposable_repair_sql import enable_card_caches
from tests.test_stars_room_boundaries_2163 import history
from tests.test_statistical_repair_clean_import import _DisposableServerLock

ROOT = Path(__file__).resolve().parents[1]
ENGINES = ["sqlite", *filter(None, os.environ.get("FPDB_ADMISSION_ENGINES", "").split(","))]


def _published(db):
    cursor = db.get_cursor()
    results = []
    for query in (
        "SELECT handId,playerId,street0_SqueezeChance FROM HandsPlayers ORDER BY handId,playerId",
        "SELECT * FROM HudCache ORDER BY id",
        "SELECT * FROM CardsCache ORDER BY id",
        "SELECT * FROM PositionsCache ORDER BY id",
        "SELECT name,value FROM AnalyticsMeta ORDER BY name",
    ):
        cursor.execute(query)
        results.append(tuple(cursor.fetchall()))
    return tuple(results)


def _cache_contents(db):
    cursor = db.get_cursor()
    result = []
    for query in ("SELECT * FROM HudCache", "SELECT * FROM CardsCache", "SELECT * FROM PositionsCache"):
        cursor.execute(query)
        indexes = [i for i, column in enumerate(cursor.description) if column[0].lower() != "id"]
        result.append(sorted((tuple(row[i] for i in indexes) for row in cursor.fetchall()), key=repr))
    return result


def _assess(view, hand_id, _rule):
    cur = view.get_cursor()
    query = {"?": "SELECT street0_SqueezeChance FROM HandsPlayers WHERE handId=? AND seatNo=1",
             "%s": "SELECT street0_SqueezeChance FROM HandsPlayers WHERE handId=%s AND seatNo=1"}
    cur.execute(query[view.sql.query["placeholder"]], (hand_id,))
    return "repairable" if cur.fetchone()[0] else "unchanged"


def _apply(view, hand_id, _rule):
    query = {"?": "UPDATE HandsPlayers SET street0_SqueezeChance=FALSE WHERE handId=? AND seatNo=1",
             "%s": "UPDATE HandsPlayers SET street0_SqueezeChance=FALSE WHERE handId=%s AND seatNo=1"}
    view.get_cursor().execute(query[view.sql.query["placeholder"]], (hand_id,))


def _options(db, backend, clean_caches):
    lock = SQLiteMaintenanceLock(db) if backend == "sqlite" else _DisposableServerLock(db, backend)
    return dict(assess=_assess, apply=_apply, rebuild_caches=lambda view: view.rebuild_hand_caches(commit=False),
                verify=lambda view, h, rule: _assess(view, h, rule) == "unchanged",
                verify_caches=lambda view: _cache_contents(view) == clean_caches,
                maintenance_lock=lock, backup_reference="synthetic", verify_backup=lambda _: True, confirmed=True)


def _config(stack, tmp_path, backend):
    if backend not in {"sqlite", "postgresql", "mariadb", "mysql"}:
        pytest.fail("Unsupported disposable backend")
    config = build_config(tmp_path, config_file=ROOT / "HUD_config.xml.example")
    enable_card_caches(config)
    if backend != "sqlite":
        from tools.wave9_database_parity import _server

        folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-publish-", dir="/tmp"))  # pylint: disable=consider-using-with
        params = stack.enter_context(_server(backend, Path(folder), os.environ.get("FPDB_ADMISSION_MYSQL_BINARY")))
        config.get_db_parameters().update(params)
    return config


@pytest.mark.parametrize("backend", ENGINES)
def test_interrupted_publication_rolls_back_then_retries_once(tmp_path, backend, monkeypatch):  # noqa: PLR0915 - existing cohesive routine
    with ExitStack() as stack:
        config = _config(stack, tmp_path, backend)
        db = Database(config)
        stack.callback(db.disconnect)
        db.recreate_tables()
        importer = Importer(None, {"testData": False, "threads": 1}, config)
        importer.database.disconnect()
        importer.database = db
        source = tmp_path / "synthetic.txt"
        source.write_text(history("PokerStars", 1001), encoding="utf-8")
        declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        assert importer.addImportFile(str(source), source_declaration=declaration)
        assert importer.runImport()[0] == 1
        clean_caches = _cache_contents(db)
        assert all(clean_caches)
        cursor = db.get_cursor()
        cursor.execute("SELECT id FROM Hands")
        (hand,) = cursor.fetchone()
        cursor.execute("UPDATE HandsPlayers SET street0_SqueezeChance=TRUE WHERE handId=? AND seatNo=1"
                       .replace("?", db.sql.query["placeholder"]), (hand,))
        cursor.execute("UPDATE HudCache SET n=n+1")
        assert cursor.rowcount > 0
        db.commit()

        options = _options(db, backend, clean_caches)
        plan = preview(db, ["squeeze"], assess=_assess)
        observer = Database(config)
        stack.callback(observer.disconnect)
        before = _published(observer)
        observer.rollback()
        with pytest.raises(RuntimeError, match="cache verification failed"):
            harness.repair(db, plan, **{**options, "rebuild_caches": lambda _: None})
        assert _published(observer) == before
        observer.rollback()
        stamp = harness._stamp_versions

        def interrupt(view, versions):
            stamp(view, versions)
            assert _published(observer) == before
            observer.rollback()
            raise RuntimeError("synthetic interruption after stamp")

        with monkeypatch.context() as patch:
            patch.setattr(harness, "_stamp_versions", interrupt)
            with pytest.raises(RuntimeError, match="synthetic interruption"):
                harness.repair(db, plan, **options)
        assert _published(observer) == before
        observer.rollback()
        assert harness.repair(db, plan, **options) == (("squeeze", hand),)
        after = _published(observer)
        observer.rollback()
        assert after != before
        assert not harness.repair(db, preview(db, ["squeeze"], assess=_assess), **options)
        assert _published(observer) == after
        observer.rollback()
