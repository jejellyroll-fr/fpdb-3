import json
from io import StringIO

import pytest

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.poker_mavens_import import MavensImportResult, import_mavens_file
from tests.test_poker_mavens_text_2147 import example


def _import(importer, path, **kwargs):
    return import_mavens_file(
        importer, path, server_scope="test-server", server_timezone="UTC", buyin_currency="USD",
        max_seats=6, **kwargs,
    )


def test_offline_import_duplicate_reload_and_source_ids(tmp_path, importer, fresh_db, legacy_config):
    path = tmp_path / "synthetic.txt"
    path.write_text(example(True))
    assert _import(importer, path, native_declared=True) == MavensImportResult(1, 0, 0, 0)
    assert _import(importer, path, native_declared=True) == MavensImportResult(0, 1, 0, 0)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, tourneyId, sourceResolved FROM Hands")
    hand_id, tourney_id, resolved = cursor.fetchone()
    assert resolved
    cursor.execute("SELECT sourceToken FROM HandExternalIds WHERE handId=?", (hand_id,))
    assert json.loads(bytes(cursor.fetchone()[0])) == ["700-2", ["test-server", "Example", "42"]]
    cursor.execute("SELECT sourceToken FROM TourneyExternalIds WHERE tourneyId=?", (tourney_id,))
    assert json.loads(bytes(cursor.fetchone()[0])) == ["42", ["test-server", "Example"]]
    cursor.close()
    hand = hand_factory(hand_id, legacy_config, fresh_db)
    assert hand.handid == "700-2"
    assert hand.tourNo == "42"
    assert hand.source_hand_identity.comparison == "700-2"
    assert hand.handid_selected == hand_id
    assert hand.totalpot == 8150
    assert hand.collectees["Aster"] == 8150
    replay = StringIO()
    hand.writeHand(replay)
    assert "700-2" in replay.getvalue()
    assert "42" in replay.getvalue()


def test_invalid_middle_and_unresolved_source_are_isolated(tmp_path, importer, fresh_db):
    path = tmp_path / "mixed.txt"
    first = example().replace("700-2", "700-1")
    bad = example().split("** Summary **")[0].replace("700-2", "700-2")
    last = example(True).replace("700-2", "700-3")
    path.write_text("\n".join((first, bad, last)))
    assert _import(importer, path) == MavensImportResult(2, 0, 0, 1)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT sourceResolved FROM Hands")
    assert [bool(row[0]) for row in cursor.fetchall()] == [False, False]
    cursor.execute("SELECT COUNT(*) FROM HudCache")
    assert cursor.fetchone() == (0,)
    cursor.close()


@pytest.mark.parametrize("scope,zone", [("", "UTC"), ("test-server", "Not/AZone")])
def test_invalid_configuration_does_not_write(tmp_path, importer, fresh_db, scope, zone):
    path = tmp_path / "synthetic.txt"
    path.write_text(example())
    with pytest.raises((ValueError, KeyError)):
        import_mavens_file(importer, path, server_scope=scope, server_timezone=zone, buyin_currency="USD", max_seats=6)
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone() == (0,)
    cursor.close()


def test_distinct_servers_do_not_share_projected_ids(tmp_path, importer, fresh_db):
    path = tmp_path / "synthetic.txt"
    path.write_text(example(True))
    assert _import(importer, path, native_declared=True).stored == 1
    result = import_mavens_file(
        importer, path, server_scope="another-server", server_timezone="UTC",
        buyin_currency="USD", max_seats=6, native_declared=True,
    )
    assert result.stored == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(DISTINCT handId) FROM HandExternalIds")
    assert cursor.fetchone() == (2,)
    cursor.execute("SELECT COUNT(DISTINCT tourneyId) FROM TourneyExternalIds")
    assert cursor.fetchone() == (2,)
    cursor.close()


def test_failure_rolls_back_roots_and_restores_foreign_keys(tmp_path, importer, fresh_db, monkeypatch):
    from fpdb_3_legacy import poker_mavens_import

    path = tmp_path / "synthetic.txt"
    path.write_text(example(True))
    cursor = fresh_db.get_cursor()
    cursor.execute("PRAGMA foreign_keys")
    original = cursor.fetchone()[0]

    def fail(*_args):
        raise RuntimeError("simulated failure")

    monkeypatch.setattr(poker_mavens_import, "store_hand_provenance", fail)
    with pytest.raises(RuntimeError, match="simulated failure"):
        _import(importer, path, native_declared=True)
    for query in ("SELECT COUNT(*) FROM Hands", "SELECT COUNT(*) FROM Tourneys",
                  "SELECT COUNT(*) FROM HandExternalIds", "SELECT COUNT(*) FROM TourneyExternalIds",
                  "SELECT COUNT(*) FROM Files"):
        cursor.execute(query)
        assert cursor.fetchone() == (0,)
    cursor.execute("PRAGMA foreign_keys")
    assert cursor.fetchone()[0] == original
    cursor.close()


def test_cli_imports_with_explicit_configuration(tmp_path, legacy_config, fresh_db, monkeypatch, capsys):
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
    history.write_text(example(True))
    args = [str(history), "--config", str(config), "--server-scope", "test-server",
            "--timezone", "UTC", "--buyin-currency", "USD", "--max-seats", "6"]
    assert main(args) == 0
    assert "Stored 1; duplicates 0; conflicts 0; invalid 0" in capsys.readouterr().out
    assert main([*args, "--declare-native"]) == 1
    assert "Stored 0; duplicates 0; conflicts 1; invalid 0" in capsys.readouterr().out
    assert main(args) == 0
    assert "Stored 0; duplicates 1; conflicts 0; invalid 0" in capsys.readouterr().out
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT COUNT(*), SUM(sourceResolved) FROM Hands")
    assert cursor.fetchone() == (1, 0)
    cursor.close()
