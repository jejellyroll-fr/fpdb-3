"""Build a deterministic, fully relational Hand Review fixture (#976).

The fixture starts with two real imported hands and clones their relational rows.  It
therefore exercises the same database reads and ``Hand`` construction as a production
database without importing one hundred thousand text histories.  Only the output
directory named by the caller is replaced.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import subprocess  # nosec B404  # fixed argument vectors, never a shell
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

CASH_SEED = "regression-test-files/cash/Stars/Flop/NLHE-6max-EUR-0.05-0.10-200911.txt"
TOURNAMENT_SEED = "regression-test-files/tour/Stars/Flop/NLHE-6max-MTT-USD-125-201505.old.converted.tourney.txt"
RELATED_TABLES = ("HandsPlayers", "HandsActions", "HandsShowdown", "HandsCashout", "Boards")
TAG_NAMES = (
    "review",
    "river",
    "thin value",
    "bluff",
    "fold equity",
    "unicode-√",
    "\ufeffBOM tag",
    "é tude",
    "session A",
    "session B",
    "showdown",
    "multiway",
    "3bet pot",
    "straddle",
    "bounty",
    "final table",
    "heads up",
    "deep stack",
    "short stack",
    "follow up",
)


def sha256_file(path: Path) -> str:
    """Return the SHA-256 of a file, read in bounded chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def revision(repo: Path) -> str:
    """Name the exact application revision used for a fixture or measurement."""
    return subprocess.check_output(  # nosec B603  # fixed git argv, no shell
        ("git", "-C", str(repo), "rev-parse", "HEAD"), text=True
    ).strip()


def clone_file(source: Path, destination: Path) -> str:
    """Clone a pristine fixture for one session, using copy-on-write when available."""
    if sys.platform == "darwin":
        subprocess.run(("cp", "-c", "--", str(source), str(destination)), check=True)  # nosec B603  # fixed cp argv
        return "apfs-clone"
    if sys.platform.startswith("linux"):
        subprocess.run(  # nosec B603  # fixed cp argv and option terminator
            ("cp", "--reflink=auto", "--", str(source), str(destination)), check=True
        )
        return "reflink-or-copy"
    shutil.copyfile(source, destination)
    return "file-copy"


def _columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')]  # nosec B608  # nosemgrep  # fixture schema identifier only


def _rows(connection: sqlite3.Connection, table: str, hand_id: int) -> tuple[list[str], list[tuple[Any, ...]]]:
    columns = _columns(connection, table)
    if not columns:
        return [], []
    selected = ", ".join(f'"{column}"' for column in columns)
    select_rows = f'SELECT {selected} FROM "{table}" WHERE handId = ? ORDER BY id'  # nosec B608  # nosemgrep  # fixture schema identifiers only
    rows = connection.execute(select_rows, (hand_id,)).fetchall()  # nosec B608  # nosemgrep  # hand_id is bound
    return columns, [tuple(row) for row in rows]


def _root_row(connection: sqlite3.Connection, hand_id: int) -> tuple[list[str], tuple[Any, ...]]:
    columns = _columns(connection, "Hands")
    selected = ", ".join(f'"{column}"' for column in columns)
    row = connection.execute(f"SELECT {selected} FROM Hands WHERE id = ?", (hand_id,)).fetchone()  # nosec B608  # PRAGMA columns; id bound  # nosemgrep
    if row is None:
        raise ValueError(f"The seed has no hand {hand_id}")
    return columns, tuple(row)


def _template_ids(connection: sqlite3.Connection) -> tuple[int, int]:
    """Choose small valid cash and tournament hands, deterministically."""
    cash = connection.execute(
        """
        SELECT h.id, COUNT(DISTINCT ha.id) AS action_count, COUNT(DISTINCT hp.id) AS player_count
        FROM Hands h
        JOIN HandsPlayers hp ON hp.handId = h.id
        LEFT JOIN HandsActions ha ON ha.handId = h.id
        WHERE h.tourneyId IS NULL
        GROUP BY h.id
        ORDER BY action_count, player_count, h.id
        LIMIT 1
        """,
    ).fetchone()
    tournament = connection.execute(
        """
        SELECT h.id, COUNT(DISTINCT ha.id) AS action_count, COUNT(DISTINCT hp.id) AS player_count
        FROM Hands h
        JOIN HandsPlayers hp ON hp.handId = h.id
        LEFT JOIN HandsActions ha ON ha.handId = h.id
        WHERE h.tourneyId IS NOT NULL
        GROUP BY h.id
        ORDER BY action_count, player_count, h.id
        LIMIT 1
        """,
    ).fetchone()
    if cash is None or tournament is None:
        raise ValueError("The seed must contain at least one cash hand and one tournament hand")
    return int(cash[0]), int(tournament[0])


def _import_seed(repo: Path, seed_dir: Path) -> Path:
    """Import the two small source histories into a fresh current-schema database."""
    from fpdb_3_legacy.Configuration import Config
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    if seed_dir.exists():
        shutil.rmtree(seed_dir)
    seed_dir.mkdir(parents=True)
    shutil.copyfile(repo / "HUD_config.xml", seed_dir / "HUD_config.xml")
    config = Config(file=str(seed_dir / "HUD_config.xml"))
    params = config.get_db_parameters()
    database_file = seed_dir / "seed.sqlite3"
    params.update(
        {
            "db-server": "sqlite",
            "db-backend": 4,
            "db-databaseName": str(database_file),
            "db-path": "",
        },
    )
    setattr(config, "get_db_parameters", lambda: params)
    schema = Database(config)
    schema.recreate_tables()
    schema.close_connection()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.setCallHud(False)
    try:
        for relative in (CASH_SEED, TOURNAMENT_SEED):
            importer.addImportFile(str(repo / relative), "auto")
            importer.runImport()
    finally:
        importer.close()
    return database_file


def _clear_hand_rows(connection: sqlite3.Connection) -> None:
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    for table in tables:
        columns = {name.lower() for name in _columns(connection, table)}
        if "handid" in columns:
            connection.execute(f'DELETE FROM "{table}"')  # nosec B608  # sqlite_master identifier only  # nosemgrep
    for table in ("HandBookmarkTags", "HandBookmarks", "HandTags", "Hands", "HudCache"):
        if table in tables:
            connection.execute(f'DELETE FROM "{table}"')  # nosec B608  # fixed table name  # nosemgrep


def _insert_rows(
    connection: sqlite3.Connection,
    table: str,
    columns: list[str],
    rows: list[tuple[Any, ...]],
    *,
    include_id: bool,
) -> None:
    if not rows:
        return
    selected = columns if include_id else [column for column in columns if column.lower() != "id"]
    names = ", ".join(f'"{column}"' for column in selected)
    placeholders = ", ".join("?" for _ in selected)
    indexes = [columns.index(column) for column in selected]
    values = [tuple(row[index] for index in indexes) for row in rows]
    connection.executemany(f'INSERT INTO "{table}" ({names}) VALUES ({placeholders})', values)  # nosec B608  # schema identifiers; values bound  # nosemgrep


def _tag_rows() -> list[tuple[Any, ...]]:
    from fpdb_3_legacy.hand_annotation_model import normalize_tag_name

    rows = []
    for index, name in enumerate(TAG_NAMES, start=1):
        _display, key = normalize_tag_name(name)
        rows.append((index, name, key, None, None, "user", None, None, index, False, False, "2020-01-01 00:00:00"))
    return rows


def _bookmark_rows(hand_id: int, site_hand_no: int, site_id: int) -> tuple[Any, ...] | None:
    if hand_id % 5:
        return None
    note = f"private synthetic note {hand_id}" if hand_id % 3 == 0 else ""
    status = "reviewed" if hand_id % 2 == 0 else "unreviewed"
    return (
        hand_id,
        hand_id,
        site_id,
        site_hand_no,
        note,
        status,
        "manual",
        "2020-01-01 00:00:00",
        "2020-01-01 00:00:00",
    )


def _tag_links(hand_id: int, seed: int) -> list[tuple[int, int]]:
    if hand_id % 5:
        return []
    count = len(TAG_NAMES) if hand_id % 485 == 0 else hand_id % 9
    return [(hand_id, 1 + (hand_id + seed + offset) % len(TAG_NAMES)) for offset in range(count)]


def _clone_hands(
    connection: sqlite3.Connection,
    templates: dict[str, Any],
    cash_hands: int,
    tournament_hands: int,
    seed: int,
    batch_size: int = 500,
) -> None:
    total = cash_hands + tournament_hands
    root_columns = templates["root_columns"]
    related = templates["related"]
    site_ids = templates["site_ids"]
    root_rows: list[tuple[Any, ...]] = []
    related_rows: dict[str, list[tuple[Any, ...]]] = {table: [] for table in related}
    bookmark_rows: list[tuple[Any, ...]] = []
    link_rows: list[tuple[int, int]] = []

    def flush() -> None:
        _insert_rows(connection, "Hands", root_columns, root_rows, include_id=True)
        for table, columns in related.items():
            _insert_rows(connection, table, columns, related_rows[table], include_id=False)
        _insert_rows(
            connection,
            "HandBookmarks",
            _columns(connection, "HandBookmarks"),
            bookmark_rows,
            include_id=True,
        )
        _insert_rows(connection, "HandBookmarkTags", ["bookmarkId", "tagId"], link_rows, include_id=True)
        root_rows.clear()
        bookmark_rows.clear()
        link_rows.clear()
        for rows in related_rows.values():
            rows.clear()

    started = datetime(2020, 1, 1, 12, 0, 0) + timedelta(minutes=seed % 60)
    for hand_id in range(1, total + 1):
        kind = "cash" if hand_id <= cash_hands else "tournament"
        template = templates[kind]
        values = dict(zip(root_columns, template["root"], strict=True))
        site_hand_no = 77_000_000_000 + seed * 1000 + hand_id
        timestamp = (started + timedelta(seconds=15 * (hand_id - 1))).strftime("%Y-%m-%d %H:%M:%S")
        values["id"] = hand_id
        values["siteHandNo"] = site_hand_no
        values["startTime"] = timestamp
        values["importTime"] = timestamp
        values["tableName"] = f"certification-{hand_id % 100:03d}"
        root_rows.append(tuple(values[column] for column in root_columns))
        for table, columns in related.items():
            for row in template["related"][table]:
                changed = dict(zip(columns, row, strict=True))
                changed["handId"] = hand_id
                related_rows[table].append(tuple(changed[column] for column in columns))
        bookmark = _bookmark_rows(hand_id, site_hand_no, site_ids[kind])
        if bookmark is not None:
            bookmark_rows.append(bookmark)
        link_rows.extend(_tag_links(hand_id, seed))
        if hand_id % batch_size == 0:
            flush()
    flush()


def _row_counts(connection: sqlite3.Connection) -> dict[str, int]:
    tables = [
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    counts: dict[str, int] = {}
    for table in sorted(tables):
        counts[table] = int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])  # nosec B608  # sqlite_master identifier  # nosemgrep
    return counts


def build_fixture(
    repo: Path,
    out_dir: Path,
    *,
    cash_hands: int = 90_000,
    tournament_hands: int = 10_000,
    seed: int = 976,
) -> dict[str, Any]:
    """Build the fixture and write its database, manifest, and schema artifacts."""
    if cash_hands < 1 or tournament_hands < 1:
        raise ValueError("Both cash and tournament populations must be non-empty")
    out_dir.mkdir(parents=True, exist_ok=True)
    database_file = out_dir / "fixture.sqlite3"
    seed_file = _import_seed(repo, out_dir / "seed")
    shutil.copyfile(seed_file, database_file)
    connection = sqlite3.connect(database_file)
    try:
        cash_id, tournament_id = _template_ids(connection)
        templates: dict[str, Any] = {"related": {}, "site_ids": {}}
        for kind, hand_id in (("cash", cash_id), ("tournament", tournament_id)):
            root_columns, root = _root_row(connection, hand_id)
            gametype_id = root[root_columns.index("gametypeId")]
            site_id = connection.execute("SELECT siteId FROM Gametypes WHERE id = ?", (gametype_id,)).fetchone()[0]  # nosec B608  # nosemgrep  # gametype_id is bound
            related = {}
            for table in RELATED_TABLES:
                columns, rows = _rows(connection, table, hand_id)
                if columns:
                    related[table] = rows
                    templates["related"][table] = columns
            templates[kind] = {"root": root, "related": related}
            templates["site_ids"][kind] = int(site_id)
        templates["root_columns"] = _columns(connection, "Hands")
        _clear_hand_rows(connection)
        tag_columns = _columns(connection, "HandTags")
        _insert_rows(connection, "HandTags", tag_columns, _tag_rows(), include_id=True)
        _clone_hands(connection, templates, cash_hands, tournament_hands, seed)
        connection.execute("CREATE INDEX IF NOT EXISTS certification_hands_start ON Hands (startTime)")
        connection.execute("CREATE INDEX IF NOT EXISTS certification_players_hand ON HandsPlayers (handId)")
        connection.execute("CREATE INDEX IF NOT EXISTS certification_actions_hand ON HandsActions (handId)")
        connection.commit()
        connection.execute("VACUUM")
        connection.execute("ANALYZE")
        connection.commit()
        counts = _row_counts(connection)
        schema_rows = connection.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE sql IS NOT NULL ORDER BY type, name",
        ).fetchall()
        distributions = {
            "cash_hands": connection.execute("SELECT COUNT(*) FROM Hands WHERE tourneyId IS NULL").fetchone()[0],
            "tournament_hands": connection.execute("SELECT COUNT(*) FROM Hands WHERE tourneyId IS NOT NULL").fetchone()[
                0
            ],
            "reviewed": connection.execute(
                "SELECT COUNT(*) FROM HandBookmarks WHERE reviewStatus = 'reviewed'",
            ).fetchone()[0],
            "unreviewed": connection.execute(
                "SELECT COUNT(*) FROM HandBookmarks WHERE reviewStatus = 'unreviewed'",
            ).fetchone()[0],
            "notes": connection.execute("SELECT COUNT(*) FROM HandBookmarks WHERE note <> ''").fetchone()[0],
            "overflow_bookmarks": connection.execute(
                "SELECT COUNT(*) FROM (SELECT bookmarkId FROM HandBookmarkTags GROUP BY bookmarkId HAVING COUNT(*) > 8)",
            ).fetchone()[0],
        }
    finally:
        connection.close()
    schema_text = "\n\n".join(f"{row[0]} {row[1]};\n{row[2]}" for row in schema_rows) + "\n"
    schema_file = out_dir / "schema.sql"
    schema_file.write_text(schema_text, encoding="utf-8")
    manifest: dict[str, Any] = {
        "generator": "tools/hand_review_certification/fixture.py",
        "seed": seed,
        "revision": revision(repo),
        "repo": str(repo),
        "source_files": {relative: sha256_file(repo / relative) for relative in (CASH_SEED, TOURNAMENT_SEED)},
        "template_hand_ids": {"cash": cash_id, "tournament": tournament_id},
        "tag_names": list(TAG_NAMES),
        "database": database_file.name,
        "database_bytes": database_file.stat().st_size,
        "database_sha256": sha256_file(database_file),
        "schema_artifact": schema_file.name,
        "schema_sha256": sha256_file(schema_file),
        "row_counts": counts,
        "distributions": distributions,
    }
    manifest_file = out_dir / "fixture-manifest.json"
    manifest_file.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest
