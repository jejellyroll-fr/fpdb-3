"""Synthetic, offline tests for guarded PT4 schema discovery."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from tools import pt4_schema_discovery as schema


def _catalog() -> dict[str, list[tuple[Any, ...]]]:
    tables = [("public", name, "BASE TABLE") for name in schema.RELEVANT_TABLES]
    required = []
    for table, columns in schema.REQUIRED_COLUMNS.items():
        for index, name in enumerate(columns, start=1):
            data_type = "integer"
            if name in {"hand_no", "history", "site_name", "player_name"}:
                data_type = "text"
            elif name == "date_played":
                data_type = "timestamp without time zone"
            required.append(("public", table, name, index, data_type, "int4", "NO", None, None, None))
    # Candidate component fields are inventory items, not presumed join keys.
    required.extend(
        [
            ("public", "cash_hand_player_statistics", "id_limit", 3, "integer", "int4", "NO", None, None, None),
            ("public", "cash_hand_player_statistics", "amt_ante", 4, "numeric", "numeric", "YES", None, 12, 4),
            ("public", "cash_limit", "id_limit", 1, "integer", "int4", "NO", None, None, None),
            ("public", "cash_limit", "amt_bb", 2, "numeric", "numeric", "NO", None, 12, 4),
            ("public", "lookup_actions_p", "id_action", 1, "integer", "int4", "NO", None, None, None),
            ("public", "lookup_actions_p", "action", 2, "text", "text", "YES", None, None, None),
            ("public", "tourney_blinds", "amt_bb", 1, "numeric", "numeric", "NO", None, 12, 4),
        ]
    )
    constraints = [
        (
            "public",
            "cash_hand_player_statistics",
            "cash_stats_hand_fk",
            "FOREIGN KEY",
        ),
        ("public", "cash_hand_player_statistics", "cash_stats_pk", "PRIMARY KEY"),
    ]
    key_columns = [
        ("public", "cash_hand_player_statistics", "cash_stats_hand_fk", "id_hand", 1, 1),
        ("public", "cash_hand_player_statistics", "cash_stats_pk", "id_hand", 1, None),
        ("public", "cash_hand_player_statistics", "cash_stats_pk", "id_player", 2, None),
    ]
    targets = [("public", "cash_hand_summary", "cash_stats_hand_fk", "id_hand", 1)]
    indexes = [
        (
            "public",
            "cash_hand_player_statistics",
            "cash_stats_idx",
            "CREATE INDEX cash_stats_idx ON public.cash_hand_player_statistics USING btree (id_hand, id_player)",
        )
    ]
    links = [
        (
            "public",
            "cash_hand_player_statistics",
            "cash_stats_hand_fk",
            "f",
            ["id_hand"],
            "public",
            "cash_hand_summary",
            ["id_hand"],
            True,
            "a",
            "a",
            "s",
        ),
        (
            "public",
            "cash_hand_player_statistics",
            "cash_stats_pk",
            "p",
            ["id_hand", "id_player"],
            None,
            None,
            [],
            True,
            " ",
            " ",
            " ",
        ),
    ]
    return {
        "tables": tables,
        "columns": required,
        "constraints": constraints,
        "key-columns": key_columns,
        "constraint-targets": targets,
        "referential-constraints": [
            ("public", "cash_stats_hand_fk", "public", "cash_hand_summary_pk", "SIMPLE", "NO ACTION", "NO ACTION")
        ],
        "indexes": indexes,
        "constraint-links": links,
    }


class FakeCursor:
    def __init__(self, conn: FakeConnection) -> None:
        self.conn = conn
        self.rows: list[tuple[Any, ...]] = []

    def __enter__(self) -> FakeCursor:
        return self

    def __exit__(self, *_args: Any) -> None:
        return None

    def execute(self, query: str, _params: Any = None) -> None:
        self.conn.queries.append(query)
        self.conn.executions.append((query, _params))
        if "pt4-schema:" in query and self.conn.catalog_error:
            raise self.conn.catalog_error
        if query.startswith("SHOW transaction_read_only"):
            self.rows = [(self.conn.transaction_read_only,)]
        elif query.startswith("SHOW default_transaction_read_only"):
            self.rows = [(self.conn.default_transaction_read_only,)]
        elif query.startswith("SHOW server_version"):
            self.rows = [("16.4",)]
        elif "pt4-schema:" in query:
            key = query.split("pt4-schema:", 1)[1].split("*/", 1)[0].strip()
            self.rows = self.conn.catalog.get(key, [])
        else:
            self.rows = []

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class FakeConnection:
    def __init__(
        self,
        catalog: dict[str, list[tuple[Any, ...]]] | None = None,
        catalog_error: Exception | None = None,
    ) -> None:
        self.catalog = catalog or _catalog()
        self.catalog_error = catalog_error
        self.transaction_read_only = "on"
        self.default_transaction_read_only = "on"
        self.queries: list[str] = []
        self.executions: list[tuple[str, Any]] = []

    def cursor(self) -> FakeCursor:
        return FakeCursor(self)

    def close(self) -> None:
        return None

    @contextmanager
    def transaction(self):
        yield


def test_discovers_only_allowlisted_catalog_and_builds_manifest() -> None:
    conn = FakeConnection()
    result = schema.discover_schema(conn)

    assert result["catalog_inventory_complete"] is True
    assert result["catalog_inventory_status"] == "complete"
    assert result["native_metric_support"] == {
        metric: "unverified_pending_join_validation" for metric in schema.DEFAULT_METRICS
    }
    assert result["source_mode"] == "live_pt4_catalog_only"
    assert len(result["tables"]) == len(schema.RELEVANT_TABLES)
    assert result["schema_fingerprint"]
    assert result["read_only_gate"] == {"transaction_read_only": "on", "default_transaction_read_only": "on"}
    assert result["constraint_links"][0]["referenced_table"] == "cash_hand_summary"
    assert result["constraint_links"][0]["columns"] == ["id_hand"]
    assert result["constraint_links"][0]["referenced_columns"] == ["id_hand"]
    assert result["constraint_targets"] == [
        {
            "schema": "public",
            "table": "cash_hand_summary",
            "constraint_name": "cash_stats_hand_fk",
            "column": "id_hand",
            "ordinal_position": 1,
        }
    ]
    foreign_key = next(item for item in result["constraints"] if item["type"] == "FOREIGN KEY")
    assert (foreign_key["update_rule"], foreign_key["delete_rule"], foreign_key["match_option"]) == (
        "NO ACTION",
        "NO ACTION",
        "SIMPLE",
    )
    for primary_key in (
        next(item for item in result["constraints"] if item["type"] == "PRIMARY KEY"),
        next(item for item in result["constraint_links"] if item["type"] == "p"),
    ):
        assert (primary_key["update_rule"], primary_key["delete_rule"], primary_key["match_option"]) == (
            None,
            None,
            None,
        )
    assert result["referential_constraint_metadata"][0]["source_table_qualified"] is False
    assert result["unqualified_column_collisions"]["amt_bb"] == ["cash_limit", "tourney_blinds"]
    assert result["indexes"][0]["name"] == "cash_stats_idx"
    assert result["postgres_server_version"] == "16.4"
    assert result["catalog_query_version"] == schema.CATALOG_QUERY_VERSION
    assert result["pt4_definition_provenance"] in {"local_installed_stock_resource_sha256", "unavailable"}
    timeout_query, timeout_params = next(
        (query, params) for query, params in conn.executions if "set_config('statement_timeout'" in query
    )
    assert "%s" in timeout_query
    assert timeout_params == (schema.STATEMENT_TIMEOUT,)
    table_query = next(query for query in conn.queries if "pt4-schema:tables" in query)
    assert "table_name = ANY(%s)" in table_query
    assert not any("SELECT *" in query.upper() for query in conn.queries)


def test_read_only_gate_precedes_every_catalog_query() -> None:
    conn = FakeConnection()
    conn.transaction_read_only = "off"

    with pytest.raises(schema.SchemaDiscoveryError, match="read-only gate failed"):
        schema.discover_schema(conn)

    assert not any("pt4-schema:" in query for query in conn.queries)


def test_missing_table_and_required_column_are_reported() -> None:
    catalog = _catalog()
    catalog["tables"] = [row for row in catalog["tables"] if row[1] != "cash_hand_histories"]
    catalog["columns"] = [row for row in catalog["columns"] if not (row[1] == "player" and row[2] == "id_player")]
    result = schema.discover_schema(FakeConnection(catalog))

    assert result["catalog_inventory_complete"] is False
    assert "cash_hand_histories" in result["missing_tables"]
    assert result["missing_required_columns"] == {"player": ["id_player"]}


@pytest.mark.parametrize(
    "table_rows",
    [
        [("private_pt4", "cash_limit", "BASE TABLE")],
        [("public", "cash_limit", "BASE TABLE"), ("other", "cash_limit", "BASE TABLE")],
    ],
)
def test_unsupported_or_ambiguous_schema_fails_closed(table_rows: list[tuple[str, str, str]]) -> None:
    catalog = _catalog()
    catalog["tables"] = [row for row in catalog["tables"] if row[1] != "cash_limit"] + table_rows
    conn = FakeConnection(catalog)
    result = schema.discover_schema(conn)

    assert result["catalog_inventory_complete"] is False
    assert result["errors"]
    assert not any("pt4-schema:columns" in query for query in conn.queries)


def test_unexpected_required_column_type_is_reported() -> None:
    catalog = _catalog()
    catalog["columns"] = [
        (row[0], row[1], row[2], row[3], "text", *row[5:]) if (row[1], row[2]) == ("player", "id_player") else row
        for row in catalog["columns"]
    ]
    result = schema.discover_schema(FakeConnection(catalog))

    assert result["catalog_inventory_complete"] is False
    assert result["unexpected_required_column_types"] == [
        {
            "table": "player",
            "column": "id_player",
            "observed": "text",
            "expected_any_of": ["smallint", "integer", "bigint"],
        }
    ]


def test_manifest_output_is_private_and_never_overwrites(tmp_path: Path) -> None:
    out = tmp_path / "private-schema"
    path = schema._write_manifest(out, {"schema_version": 1})

    if os.name == "posix":  # Windows has no owner/group/other permission bits
        assert out.stat().st_mode & 0o777 == 0o700
        assert path.stat().st_mode & 0o777 == 0o600
    assert json.loads(path.read_text(encoding="utf-8")) == {"schema_version": 1}
    with pytest.raises(FileExistsError):
        schema._write_manifest(out, {"schema_version": 1})


def test_manifest_writer_does_not_share_existing_directory(tmp_path: Path) -> None:
    out = tmp_path / "existing"
    out.mkdir()
    out.chmod(0o750)
    (out / "keep.txt").write_text("preserve", encoding="utf-8")
    mode_before = out.stat().st_mode & 0o777

    with pytest.raises(FileExistsError):
        schema._write_manifest(out, {"schema_version": 1})

    assert (out / "keep.txt").read_text(encoding="utf-8") == "preserve"
    assert out.stat().st_mode & 0o777 == mode_before


def test_catalog_permission_error_is_sanitized_by_live_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    secret = "synthetic-password-never-print"
    private_connection_text = "permission denied for role local_user at host private-host password=" + secret

    class CatalogPermissionError(PermissionError):
        sqlstate = "42501"

    class InteractiveInput:
        @staticmethod
        def isatty() -> bool:
            return True

    monkeypatch.setattr(schema.sys, "stdin", InteractiveInput())
    monkeypatch.setattr(schema.getpass, "getpass", lambda _prompt: secret)
    monkeypatch.setattr(
        schema,
        "connect_pt4",
        lambda _config, **_kwargs: FakeConnection(catalog_error=CatalogPermissionError(private_connection_text)),
    )
    destination = tmp_path / "private-catalog"

    status = schema.main(["--live", "--metrics", "vpip,pfr", "--output-dir", str(destination)])
    captured = capsys.readouterr()

    assert status == 2
    failure = json.loads(captured.err)
    assert failure == {"failure_category": "catalog_permission", "sqlstate": "42501", "status": "error"}
    assert private_connection_text not in captured.err
    assert secret not in captured.out + captured.err
    assert not destination.exists()


def test_read_only_gate_failure_is_reported_without_server_error_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    secret = "private-server-detail"

    class InteractiveInput:
        @staticmethod
        def isatty() -> bool:
            return True

    monkeypatch.setattr(schema.sys, "stdin", InteractiveInput())
    monkeypatch.setattr(schema.getpass, "getpass", lambda _prompt: "synthetic-password")
    monkeypatch.setattr(
        schema,
        "connect_pt4",
        lambda _config, **_kwargs: (_ for _ in ()).throw(RuntimeError(f"read-only off at {secret}")),
    )
    destination = tmp_path / "private-catalog"

    status = schema.main(["--live", "--metrics", "vpip", "--output-dir", str(destination)])
    captured = capsys.readouterr()

    assert status == 2
    assert json.loads(captured.err) == {"failure_category": "read_only_gate", "status": "error"}
    assert secret not in captured.out + captured.err
    assert not destination.exists()


def test_manifest_write_failure_is_attributed_without_raw_path_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    private_path = "private-directory-name"

    class InteractiveInput:
        @staticmethod
        def isatty() -> bool:
            return True

    def fail_write(_output_dir: Path, _manifest: dict[str, Any]) -> Path:
        raise PermissionError(f"write failed at {private_path}")

    monkeypatch.setattr(schema.sys, "stdin", InteractiveInput())
    monkeypatch.setattr(schema.getpass, "getpass", lambda _prompt: "synthetic-password")
    monkeypatch.setattr(schema, "connect_pt4", lambda _config, **_kwargs: FakeConnection())
    monkeypatch.setattr(schema, "_write_manifest", fail_write)
    destination = tmp_path / "private-catalog"

    status = schema.main(["--live", "--metrics", "vpip", "--output-dir", str(destination)])
    captured = capsys.readouterr()

    assert status == 2
    assert json.loads(captured.err) == {"failure_category": "manifest_output", "status": "error"}
    assert private_path not in captured.out + captured.err


def test_live_cli_keeps_password_out_of_output_and_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    secret = "synthetic-password-never-print"

    class InteractiveInput:
        @staticmethod
        def isatty() -> bool:
            return True

    monkeypatch.setattr(schema.sys, "stdin", InteractiveInput())
    monkeypatch.setattr(schema.getpass, "getpass", lambda _prompt: secret)
    monkeypatch.setattr(schema, "connect_pt4", lambda _config, **_kwargs: FakeConnection())
    out = tmp_path / "safe-catalog"

    status = schema.main(["--live", "--metrics", "vpip,pfr", "--output-dir", str(out)])
    captured = capsys.readouterr()

    assert status == 0
    assert secret not in captured.out + captured.err
    assert all(secret not in path.read_text(encoding="utf-8") for path in out.iterdir() if path.is_file())
    output = json.loads(captured.out)
    assert "supported" not in output
    assert output["catalog_inventory_complete"] is True
    assert all(value == "unverified_pending_join_validation" for value in output["native_metric_support"].values())


def test_output_path_preflight_happens_before_password_or_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    existing = tmp_path / "already-there"
    existing.mkdir()
    called = []

    class InteractiveInput:
        @staticmethod
        def isatty() -> bool:
            return True

    monkeypatch.setattr(schema.sys, "stdin", InteractiveInput())
    monkeypatch.setattr(schema.getpass, "getpass", lambda _prompt: called.append("password") or "unused")
    monkeypatch.setattr(schema, "connect_pt4", lambda _config, **_kwargs: called.append("connect"))

    status = schema.main(["--live", "--metrics", "vpip,pfr", "--output-dir", str(existing)])
    captured = capsys.readouterr()

    assert status == 2
    assert not called
    assert "Schema output path must be new and unused." in captured.err


def test_broken_symlink_is_rejected_by_output_preflight(tmp_path: Path) -> None:
    broken_link = tmp_path / "dangling-output"
    broken_link.symlink_to(tmp_path / "missing-target")

    with pytest.raises(FileExistsError):
        schema._preflight_output_dir(broken_link)


def test_same_constraint_name_on_different_tables_keeps_fk_details_separate() -> None:
    catalog = _catalog()
    catalog["constraints"] = [
        ("public", "cash_hand_player_statistics", "shared_fk_name", "FOREIGN KEY"),
        ("public", "tourney_hand_player_statistics", "shared_fk_name", "FOREIGN KEY"),
    ]
    catalog["constraint-links"] = [
        (
            "public",
            "cash_hand_player_statistics",
            "shared_fk_name",
            "f",
            ["id_hand"],
            "public",
            "cash_hand_summary",
            ["id_hand"],
            True,
            "a",
            "c",
            "s",
        ),
        (
            "public",
            "tourney_hand_player_statistics",
            "shared_fk_name",
            "f",
            ["id_hand"],
            "public",
            "tourney_hand_summary",
            ["id_hand"],
            True,
            "r",
            "n",
            "s",
        ),
    ]
    conn = FakeConnection(catalog)
    result = schema.discover_schema(conn)

    assert [row["referenced_table"] for row in result["constraint_links"]] == [
        "cash_hand_summary",
        "tourney_hand_summary",
    ]
    assert [(row["table"], row["update_rule"], row["delete_rule"]) for row in result["constraints"]] == [
        ("cash_hand_player_statistics", "NO ACTION", "CASCADE"),
        ("tourney_hand_player_statistics", "RESTRICT", "SET NULL"),
    ]
    # Joining this view by name would duplicate each foreign key.
    constraints_query = next(query for query in conn.queries if "pt4-schema:constraints */" in query)
    assert "referential_constraints" not in constraints_query


def test_missing_constraint_metadata_is_explicitly_empty() -> None:
    catalog = _catalog()
    catalog["constraints"] = []
    catalog["key-columns"] = []
    catalog["constraint-targets"] = []
    catalog["referential-constraints"] = []
    catalog["constraint-links"] = []
    result = schema.discover_schema(FakeConnection(catalog))

    assert result["constraints"] == []
    assert result["constraint_links"] == []
    assert result["referential_constraint_metadata"] == []


def test_missing_tournament_export_dependencies_are_reported() -> None:
    catalog = _catalog()
    catalog["tables"] = [row for row in catalog["tables"] if row[1] != "tourney_summary"]
    catalog["columns"] = [
        row for row in catalog["columns"] if not (row[1] == "tourney_hand_summary" and row[2] == "id_tourney")
    ]

    result = schema.discover_schema(FakeConnection(catalog))

    assert result["catalog_inventory_complete"] is False
    assert "tourney_summary" in result["missing_tables"]
    assert result["missing_required_columns"] == {"tourney_hand_summary": ["id_tourney"]}


@pytest.mark.parametrize("table", ["cash_hand_histories", "tourney_hand_histories"])
def test_bytea_history_columns_are_supported(table: str) -> None:
    catalog = _catalog()
    catalog["columns"] = [
        (row[0], row[1], row[2], row[3], "bytea", *row[5:]) if row[1] == table and row[2] == "history" else row
        for row in catalog["columns"]
    ]

    result = schema.discover_schema(FakeConnection(catalog))

    assert result["unexpected_required_column_types"] == []
    assert result["catalog_inventory_complete"] is True


def test_direct_script_invocation_works_outside_repository_cwd(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    # "python" must be the interpreter running the tests, even outside an activated venv.
    env["PATH"] = os.pathsep.join([str(Path(sys.executable).parent), env.get("PATH", "")])
    env["FPDB_TEST_SCRIPT"] = str(Path(schema.__file__).resolve())

    result = subprocess.run(
        [
            "python",
            "-c",
            "import os, runpy, sys; script = os.environ['FPDB_TEST_SCRIPT']; "
            "sys.argv = [script, '--help']; runpy.run_path(script, run_name='__main__')",
        ],
        cwd=tmp_path,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0
    assert "--output-dir" in result.stdout


def test_view_with_relevant_name_is_reported_not_called_missing() -> None:
    catalog = _catalog()
    catalog["tables"] = [(row[0], row[1], "VIEW") if row[1] == "lookup_actions_p" else row for row in catalog["tables"]]
    result = schema.discover_schema(FakeConnection(catalog))

    assert "lookup_actions_p" not in result["missing_tables"]
    assert {"schema": "public", "table": "lookup_actions_p", "kind": "VIEW"} in result["unsupported_object_kinds"]
    assert result["missing_required_columns"] == {}
    assert result["detail_inventory_status"] == "blocked_by_schema_name_or_kind"
