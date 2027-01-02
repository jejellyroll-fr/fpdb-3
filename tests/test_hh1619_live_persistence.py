"""Opt-in disposable-server check for the synthetic mixed rotation (#1566)."""

from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.Configuration import Config
from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer
from tests.helpers.hh1619_disposable_db import require_hh1619_disposable_backend
from tests.test_database_backend_integration import _connection, _reset_schema
from tools.make_demo_db import write_config


def _source_actions(source, config):
    from tests.test_mixed_intake_synthetic import _parse

    expected = []
    for hand in _parse(source, config):
        hand.stats.getStats(hand)
        for action in hand.stats.getHandsActions().values():
            expected.append(
                (
                    str(hand.handid),
                    hand.gametype["category"],
                    action["player"],
                    action["street"],
                    action["actionNo"],
                    action["actionType"],
                    action["amount"],
                    action["numDiscarded"],
                    action["toCall"],
                    action["potBefore"],
                )
            )
    return expected


def _hud_rows(db):
    # PostgreSQL folds unquoted column names to lowercase in cursor metadata.
    with closing(db.get_cursor()) as cursor:
        cursor.execute("SELECT * FROM HudCache")
        columns = [column[0].lower() for column in cursor.description]
        rows = {}
        for values in cursor.fetchall():
            row = dict(zip(columns, values, strict=True))
            row.pop("id")
            key = tuple(
                row[name] for name in ("gametypeid", "playerid", "seats", "position", "tourneytypeid", "stylekey")
            )
            assert key not in rows
            rows[key] = {
                name: Decimal(str(value)) if isinstance(value, float) else value for name, value in row.items()
            }
        return rows


@pytest.mark.integration
@pytest.mark.parametrize("backend", ["postgresql", "mysql"])
def test_synthetic_rotation_persists_and_rebuilds_on_disposable_server(backend, tmp_path, monkeypatch):
    settings = require_hh1619_disposable_backend(backend)
    from tests.test_mixed_intake_synthetic import _rotation

    example = Path(__file__).resolve().parents[1] / "HUD_config.xml.example"
    config = Config(file=str(write_config(tmp_path, example)))
    params = config.get_db_parameters()
    params.update(
        {
            "db-server": backend,
            "db-backend": Database.PGSQL if backend == "postgresql" else Database.MYSQL_INNODB,
            "db-host": settings["HOST"],
            "db-port": int(settings["PORT"]),
            "db-databaseName": settings["DB"],
            "db-name": settings["DB"],
            "db-user": settings["USER"],
            "db-password": settings["PASSWORD"],
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    if backend == "postgresql":
        for key in ("HOST", "PORT", "USER", "PASSWORD", "DATABASE"):
            source = "DB" if key == "DATABASE" else key
            monkeypatch.setenv(f"PG{key}", settings[source])
    with _connection(backend) as connection:
        _reset_schema(connection, backend)
    db = Database(config)
    try:
        db.recreate_tables()
    finally:
        db.disconnect()

    source = tmp_path / "rotation.txt"
    source.write_text("\n".join(_rotation()), encoding="utf-8")
    for iteration in range(2):
        importer = Importer(None, {"testData": False, "threads": 1}, config, sql=None)
        importer.setCallHud(False)
        importer.set_progress_callbacks(lambda _total: None, lambda _path, _count: None, lambda: None)
        importer.addImportFile(str(source), "auto", source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
        try:
            stored, duplicates, *rest = importer.runImport()
            assert (stored, duplicates, rest[2]) == ((6, 0, 0) if iteration == 0 else (0, 6, 0))
        finally:
            importer.close()

    # Reconnect independently and compare every action to the parsed source.
    expected = _source_actions(source, config)
    db = Database(config)
    try:
        with closing(db.get_cursor()) as cursor:
            cursor.execute("""SELECT h.siteHandNo, g.category, p.name, a.street, a.actionNo, a.actionType,
                a.amount, a.numDiscarded, a.toCall, a.potBefore FROM HandsActions a
                JOIN Hands h ON h.id = a.handId JOIN Gametypes g ON g.id = h.gametypeId
                JOIN Players p ON p.id = a.playerId ORDER BY h.siteHandNo, a.actionNo""")
            assert [(str(row[0]), *row[1:]) for row in cursor.fetchall()] == expected
        imported = _hud_rows(db)
        assert imported
        db.rebuild_cache(None, None, "HudCache")
        rebuilt = _hud_rows(db)
        assert rebuilt.keys() == imported.keys()
        for key, row in imported.items():
            for name, value in row.items():
                other = rebuilt[key][name]
                if isinstance(value, (float, Decimal)) and isinstance(other, (float, Decimal)):
                    assert abs(Decimal(str(value)) - Decimal(str(other))) <= Decimal("0.000000001"), (key, name)
                else:
                    assert other == value, (key, name, value, other)
    finally:
        db.disconnect()


@pytest.mark.parametrize(
    "changes",
    [
        {"HOST": "localhost"},
        {"HOST": "192.0.2.1"},
        {"DB": "fpdb"},
        {"DB": "fpdb_hh1619_../other"},
        {"PORT": ""},
        {"USER": ""},
        {"PASSWORD": ""},
    ],
)
def test_disposable_guard_rejects_unsafe_settings_before_connecting(monkeypatch, changes):
    from tests.helpers import hh1619_disposable_db as guard

    monkeypatch.setenv("FPDB_HH1619_DISPOSABLE", "1")
    monkeypatch.setattr(guard, "_enabled_backends", lambda: {"postgresql"})
    values = {"HOST": "127.0.0.1", "PORT": "5432", "DB": "fpdb_hh1619_test", "USER": "test", "PASSWORD": "test"}
    values.update(changes)
    for key, value in values.items():
        monkeypatch.setenv(f"FPDB_POSTGRES_{key}", value)
    monkeypatch.setattr(guard, "_connection", lambda _backend: pytest.fail("unsafe connection attempted"))
    with pytest.raises(pytest.fail.Exception, match="explicit loopback"):
        guard.require_hh1619_disposable_backend("postgresql")


def test_disposable_guard_requires_explicit_opt_in(monkeypatch):
    from tests.helpers import hh1619_disposable_db as guard

    monkeypatch.delenv("FPDB_HH1619_DISPOSABLE", raising=False)
    monkeypatch.setattr(guard, "_connection", lambda _backend: pytest.fail("connection attempted"))
    with pytest.raises(pytest.skip.Exception):
        guard.require_hh1619_disposable_backend("postgresql")
