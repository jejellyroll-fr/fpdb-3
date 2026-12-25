"""Fresh-database export integrity tests without PT4 or a production DB."""

import csv
import json
import os
import sqlite3

import pytest

import tools.pt4_fresh_export as fresh_export
from tools.pt4_fresh_export import (
    PLAYER_COUNTERS,
    _quote_identifier,
    build_live_identity_bridge,
    export_fresh_fpdb,
    materialize_pt4_histories,
)


def _write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def test_identifier_quoting_rejects_sql_fragments() -> None:
    with pytest.raises(ValueError, match="unsupported SQL identifier"):
        _quote_identifier('value"; DROP TABLE Hands; --')


def _database(path, *, include_all_columns=True, duplicate_site=False):
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE Hands (id INTEGER, siteHandNo TEXT, gametypeId INTEGER, fileId INTEGER, startTime TEXT);
        CREATE TABLE Files (id INTEGER, file TEXT);
        CREATE TABLE Players (id INTEGER, name TEXT);
        CREATE TABLE Gametypes (id INTEGER, siteId INTEGER);
        CREATE TABLE Sites (id INTEGER, name TEXT);
        CREATE TABLE HandsPlayers (id INTEGER, handId INTEGER, playerId INTEGER, position TEXT, seatNo INTEGER);
        CREATE TABLE HudCache (id INTEGER, playerId INTEGER, position TEXT, gametypeId INTEGER, n INTEGER);
        """
    )
    if include_all_columns:
        for column in PLAYER_COUNTERS.values():
            connection.execute(f"ALTER TABLE HandsPlayers ADD COLUMN {_quote_identifier(column)} INTEGER")  # nosec B608  # nosemgrep
            connection.execute(f"ALTER TABLE HudCache ADD COLUMN {_quote_identifier(column)} INTEGER")  # nosec B608  # nosemgrep
    connection.execute("INSERT INTO Hands VALUES (1, 'private-hand', 1, 1, '2026-01-01')")
    connection.execute("INSERT INTO Files VALUES (1, '/private/hand-file.txt')")
    connection.execute("INSERT INTO Players VALUES (7, 'private-player')")
    connection.execute("INSERT INTO Gametypes VALUES (1, 1)")
    connection.execute("INSERT INTO Sites VALUES (1, 'private-site')")
    if duplicate_site:
        connection.execute("INSERT INTO Sites VALUES (1, 'duplicate-site')")
    hp_columns = ["id", "handId", "playerId", "position", "seatNo"]
    hp_values = [11, 1, 7, "BTN", 2]
    if include_all_columns:
        hp_columns.extend(PLAYER_COUNTERS.values())
        hp_values.extend([None] + [0] * (len(PLAYER_COUNTERS) - 1))
    connection.execute(  # nosec B608  # nosemgrep
        f"INSERT INTO HandsPlayers ({', '.join(_quote_identifier(column) for column in hp_columns)}) "
        f"VALUES ({', '.join('?' for _ in hp_columns)})",
        hp_values,
    )
    hud_columns = ["id", "playerId", "position", "gametypeId", "n"]
    hud_values = [21, 7, "BTN", 1, 1]
    if include_all_columns:
        hud_columns.extend(PLAYER_COUNTERS.values())
        hud_values.extend([None] + [0] * (len(PLAYER_COUNTERS) - 1))
    connection.execute(  # nosec B608  # nosemgrep
        f"INSERT INTO HudCache ({', '.join(_quote_identifier(column) for column in hud_columns)}) "
        f"VALUES ({', '.join('?' for _ in hud_columns)})",
        hud_values,
    )
    connection.commit()
    connection.close()


def test_export_reads_fresh_player_and_cache_rows_preserving_nulls(tmp_path):
    database = tmp_path / "fresh.sqlite3"
    _database(database)
    output = tmp_path / "private"

    result = export_fresh_fpdb(database, output, expected_hands=1)

    assert result["handsplayers_rows"] == 1
    assert result["distinct_joined_handsplayers_rows"] == 1
    assert result["hudcache_rows"] == 1
    assert result["foreign_key_errors"] == 0
    assert result["null_values_preserved"] is True
    with (output / result["player_export_path"]).open(encoding="utf-8", newline="") as stream:
        row = next(csv.DictReader(stream))
    assert row["vpip_done"] == ""
    assert row["pfr_done"] == "0"
    assert "private-player" in row["player_name"]  # private export only
    provenance = json.loads((output / "fresh-export-private-provenance.json").read_text())
    assert provenance["raw_identifiers_in_public_provenance"] is False
    assert "private-player" not in json.dumps(provenance)


def test_export_fails_closed_when_required_counter_is_missing(tmp_path):
    database = tmp_path / "fresh.sqlite3"
    _database(database, include_all_columns=False)
    output = tmp_path / "private"

    with pytest.raises(ValueError, match="missing HandsPlayers fields"):
        export_fresh_fpdb(database, output, expected_hands=1)


def test_export_detects_join_multiplication(tmp_path):
    database = tmp_path / "fresh.sqlite3"
    _database(database, duplicate_site=True)

    with pytest.raises(ValueError, match="join multiplied"):
        export_fresh_fpdb(database, tmp_path / "private", expected_hands=1)


def test_export_requires_current_import_hand_count(tmp_path):
    database = tmp_path / "fresh.sqlite3"
    _database(database)

    with pytest.raises(ValueError, match="hand count differs"):
        export_fresh_fpdb(database, tmp_path / "private", expected_hands=2)


@pytest.mark.skipif(os.name == "nt", reason="Windows restricts the directory ACL instead of rejecting its mode")
def test_export_rejects_non_private_output_directory(tmp_path):
    database = tmp_path / "fresh.sqlite3"
    _database(database)
    output = tmp_path / "public"
    output.mkdir(mode=0o755)
    output.chmod(0o755)

    with pytest.raises(ValueError, match="directory must be private"):
        export_fresh_fpdb(database, output, expected_hands=1)


def test_private_directory_uses_restricted_windows_acl(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(fresh_export.os, "name", "nt")
    monkeypatch.setattr(fresh_export, "_apply_private_windows_dacl", calls.append)
    output = tmp_path / "private"
    output.mkdir()

    fresh_export._ensure_private_dir(output, "live output directory")

    assert calls == [output]


def test_private_directory_fails_closed_when_windows_acl_setup_fails(tmp_path, monkeypatch):
    def fail(_path):
        raise OSError("ACL denied")

    monkeypatch.setattr(fresh_export.os, "name", "nt")
    monkeypatch.setattr(fresh_export, "_apply_private_windows_dacl", fail)
    output = tmp_path / "private"
    output.mkdir()
    with pytest.raises(ValueError, match="ACL could not be restricted"):
        fresh_export._ensure_private_dir(output, "live output directory")


def test_counter_mutation_changes_export_fingerprint(tmp_path):
    database = tmp_path / "fresh.sqlite3"
    _database(database)
    first = export_fresh_fpdb(database, tmp_path / "first", expected_hands=1)
    connection = sqlite3.connect(database)
    connection.execute('UPDATE HandsPlayers SET "street0VPI" = 1 WHERE id = 11')
    connection.commit()
    connection.close()

    second = export_fresh_fpdb(database, tmp_path / "second", expected_hands=1)

    assert first["export_sha256"] != second["export_sha256"]


def test_history_materializer_uses_private_opaque_paths_and_preserves_history(tmp_path):
    source = tmp_path / "histories.csv"
    with source.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["pt4_hand_id", "site", "hand_no", "history"])
        writer.writeheader()
        writer.writerow(
            {
                "pt4_hand_id": "private-id",
                "site": "PokerStars",
                "hand_no": "private-number",
                "history": "PokerStars Hand #7: test\nPlayer: Alice\n",
            }
        )
    output = tmp_path / "private" / "histories"
    index = tmp_path / "private" / "source-index.csv"

    result = materialize_pt4_histories(source, output, index_path=index, pseudonym_key=b"k" * 32)

    assert result["history_count"] == 1
    assert "private-id" not in result["index_path"]
    raw_files = list(output.glob("hand-*.txt"))
    assert len(raw_files) == 1
    assert raw_files[0].read_text(encoding="utf-8").endswith("Player: Alice\n")
    if os.name != "nt":  # Windows files inherit the private directory's ACL; their mode bits say nothing
        assert raw_files[0].stat().st_mode & 0o777 == 0o600
        assert index.stat().st_mode & 0o777 == 0o600


def test_live_bridge_uses_imported_source_file_and_player_alias(tmp_path):
    key = b"z" * 32
    histories = tmp_path / "histories.csv"
    _write_csv(
        histories,
        [
            {
                "pt4_hand_id": "pt4-secret-id",
                "site": "Winamax",
                "hand_no": "private-number",
                "history": "Winamax Hand #9\nAlice folds\n",
            }
        ],
    )
    source_dir = tmp_path / "private" / "history-files"
    index = tmp_path / "private" / "source-index.csv"
    materialize_pt4_histories(histories, source_dir, index_path=index, pseudonym_key=key)
    filename = next(source_dir.iterdir()).name
    pt4 = tmp_path / "pt4-reference.csv"
    fpdb = tmp_path / "fpdb-export.csv"
    _write_csv(
        pt4,
        [
            {
                "pt4_hand_id": "pt4-secret-id",
                "pt4_player_id": "raw-player-id",
                "player_name": "Alice",
                "position": "BTN",
                "flg_p_3bet": "0",
                "flg_p_3bet_opp": "1",
            }
        ],
    )
    _write_csv(
        fpdb,
        [
            {
                # Importer.addFileToList stores the private file without .txt.
                "source_file_path": f"/private/import/{filename.removesuffix('.txt')}",
                "fpdb_hp_id": "1",
                "fpdb_hand_id": "2",
                "fpdb_player_id": "3",
                "player_name": " alice ",
                "site_name": "Winamax",
                "position": "BTN",
                "threebet_done": "0",
                "threebet_opp": "1",
            }
        ],
    )
    output = tmp_path / "private" / "bridge"

    result = build_live_identity_bridge(pt4, fpdb, index, output, pseudonym_key=key)

    assert result["common_rows"] == 1
    bridge_path = output / "live-identity-bridge-private.csv"
    bridge_text = bridge_path.read_text()
    with bridge_path.open(newline="") as stream:
        bridge = next(csv.DictReader(stream))
    assert bridge["pt4_hand_id"] == "pt4-secret-id"
    assert bridge["pt4_player_id"] == "raw-player-id"
    assert bridge["site_key"] == "winamax"
    assert "Alice" not in bridge_text
    if os.name != "nt":
        assert bridge_path.stat().st_mode & 0o777 == 0o600


def test_live_bridge_fails_closed_when_identity_is_missing(tmp_path):
    pt4 = tmp_path / "pt4.csv"
    fpdb = tmp_path / "fpdb.csv"
    index = tmp_path / "source-index.csv"
    filename = f"hand-{'a' * 64}.txt"
    _write_csv(index, [{"pt4_hand_id": "h1", "filename": filename, "site": "Winamax"}])
    _write_csv(pt4, [{"pt4_hand_id": "h1", "pt4_player_id": "p1", "player_name": "Alice"}])
    _write_csv(
        fpdb,
        [
            {
                "source_file_path": f"/private/{filename}",
                "fpdb_player_id": "p2",
                "site_name": "Winamax",
                "player_name": "Bob",
            }
        ],
    )

    with pytest.raises(ValueError, match="populations do not reconcile one-to-one"):
        build_live_identity_bridge(pt4, fpdb, index, tmp_path / "private", pseudonym_key=b"k" * 32)


def _site_bridge_inputs(tmp_path, *, pt4_players=None, fpdb_players=None, fpdb_sites=None, source_sites=None):
    sites = source_sites or ("Winamax", "PokerStars", "Winamax")
    filenames = [f"hand-{letter * 64}.txt" for letter in "abc"]
    index = tmp_path / "index.csv"
    pt4 = tmp_path / "pt4.csv"
    fpdb = tmp_path / "fpdb.csv"
    _write_csv(
        index,
        [
            {"pt4_hand_id": f"h{i}", "filename": filename, "site": site}
            for i, (filename, site) in enumerate(zip(filenames, sites, strict=True))
        ],
    )
    pt4_players = pt4_players or (("p1", "Same Name"), ("p1", "Same Name"), ("p1", "Same Name"))
    fpdb_players = fpdb_players or (("f1", "same name"), ("f2", "same name"), ("f1", "same name"))
    fpdb_sites = fpdb_sites or sites
    _write_csv(
        pt4,
        [
            {"pt4_hand_id": f"h{i}", "pt4_player_id": player_id, "player_name": name}
            for i, (player_id, name) in enumerate(pt4_players)
        ],
    )
    _write_csv(
        fpdb,
        [
            {"source_file_path": filename, "fpdb_player_id": player_id, "player_name": name, "site_name": site}
            for filename, (player_id, name), site in zip(filenames, fpdb_players, fpdb_sites, strict=True)
        ],
    )
    return pt4, fpdb, index


def test_live_bridge_scopes_player_keys_by_site(tmp_path):
    pt4, fpdb, index = _site_bridge_inputs(tmp_path)
    output = tmp_path / "private"
    result = build_live_identity_bridge(pt4, fpdb, index, output, pseudonym_key=b"k" * 32)

    with (output / "pt4-live-keyed-private.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert result["common_rows"] == 3
    assert rows[0]["player_anon"] == rows[2]["player_anon"]
    assert rows[0]["player_anon"] != rows[1]["player_anon"]
    assert all("Same Name" not in str(row) and "p1" not in str(row) for row in rows)


def test_pokerstars_aliases_cover_importer_skins():
    from fpdb_3_legacy.PokerStarsToFpdb import POKERSTARS_SKIN_IDS

    assert fresh_export.PT4_FPDB_SITE_ALIASES["pokerstars"] == {name.casefold() for name in POKERSTARS_SKIN_IDS}


def test_live_bridge_allows_reviewed_pokerstars_subsites(tmp_path):
    pt4, fpdb, index = _site_bridge_inputs(
        tmp_path,
        source_sites=("PokerStars", "PokerStars", "PokerStars"),
        fpdb_sites=("PokerStars.COM", "PokerStars.EU", "PokerStars.COM"),
        fpdb_players=(("f1", "Same Name"), ("f2", "same name"), ("f1", "Same Name")),
    )
    output = tmp_path / "private"
    result = build_live_identity_bridge(pt4, fpdb, index, output, pseudonym_key=b"k" * 32)
    with (output / "live-identity-bridge-private.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert result["common_rows"] == 3
    assert len({row["player_anon"] for row in rows}) == 1
    assert {row["site_key"] for row in rows} == {"pokerstars"}


@pytest.mark.parametrize("skin", ["PokerStars.DE", "PokerStars.IT", "PokerStars.UK", "PokerStars on Betfair"])
def test_live_bridge_allows_importer_pokerstars_skins(tmp_path, skin):
    pt4, fpdb, index = _site_bridge_inputs(
        tmp_path,
        source_sites=("PokerStars",) * 3,
        fpdb_sites=(skin,) * 3,
        fpdb_players=(("f1", "Same Name"),) * 3,
    )
    assert (
        build_live_identity_bridge(pt4, fpdb, index, tmp_path / "private", pseudonym_key=b"k" * 32)["common_rows"] == 3
    )


@pytest.mark.parametrize(
    ("fpdb_sites", "pt4_players", "fpdb_players", "message"),
    [
        (
            ("PokerStars.COM", "Winamax", "PokerStars.COM"),
            None,
            None,
            "site does not match",
        ),
        (
            ("PokerStars.COM", "PokerStars.EU", "PokerStars.COM"),
            (("p1", "Alice"), ("p2", "Bob"), ("p1", "Alice")),
            (("f1", "Alice"), ("f1", "Bob"), ("f1", "Alice")),
            "maps to multiple PT4 identities",
        ),
        (
            ("PokerStars.COM", "PokerStars.EU", "PokerStars.COM"),
            None,
            (("f1", "Same Name"), ("f2", "Different Name"), ("f1", "Same Name")),
            "populations do not reconcile one-to-one",
        ),
        (
            ("PokerStars.COM", "PokerStars.COM", "PokerStars.COM"),
            None,
            (("f1", "Same Name"), ("f2", "Same Name"), ("f1", "Same Name")),
            "name maps to multiple",
        ),
    ],
)
def test_live_bridge_rejects_ambiguous_pokerstars_subsites(tmp_path, fpdb_sites, pt4_players, fpdb_players, message):
    pt4, fpdb, index = _site_bridge_inputs(
        tmp_path,
        source_sites=("PokerStars", "PokerStars", "PokerStars"),
        fpdb_sites=fpdb_sites,
        pt4_players=pt4_players,
        fpdb_players=fpdb_players,
    )
    with pytest.raises(ValueError, match=message):
        build_live_identity_bridge(pt4, fpdb, index, tmp_path / "private", pseudonym_key=b"k" * 32)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"pt4_players": (("p1", "Same Name"), ("p1", "Same Name"), ("p2", " same name "))}, "name maps to multiple"),
        (
            {"pt4_players": (("p1", "Same Name"), ("p1", "Same Name"), ("p1", "Other Name"))},
            "identity maps to multiple",
        ),
        ({"fpdb_players": (("f1", "Same Name"), ("f1", "Same Name"), ("f2", "same name"))}, "name maps to multiple"),
        (
            {"fpdb_players": (("f1", "Same Name"), ("f1", "Same Name"), ("f1", "Other Name"))},
            "identity maps to multiple",
        ),
        ({"fpdb_sites": ("Winamax", "Winamax", "Winamax")}, "site does not match"),
        (
            {"pt4_players": (("", "Same Name"), ("p1", "Same Name"), ("p1", "Same Name"))},
            "missing site or player identity",
        ),
    ],
)
def test_live_bridge_rejects_ambiguous_scoped_identities(tmp_path, overrides, message):
    pt4, fpdb, index = _site_bridge_inputs(tmp_path, **overrides)
    with pytest.raises(ValueError, match=message):
        build_live_identity_bridge(pt4, fpdb, index, tmp_path / "private", pseudonym_key=b"k" * 32)
