from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any, Self

import pytest

from tools import pt4_audit_pipeline as pipeline


def _manifest() -> dict[str, Any]:
    columns = [
        {"schema": "public", "table": table, "name": name, "data_type": data_type}
        for table, fields in pipeline._JOIN_REQUIRED_COLUMNS.items()
        for name, data_type in fields.items()
    ]
    return {
        "schema_version": 1,
        "catalog_query_version": 4,
        "catalog_inventory_complete": True,
        "catalog_inventory_status": "complete",
        "read_only_gate": {"transaction_read_only": "on", "default_transaction_read_only": "on"},
        "columns": columns,
    }


def _write_private_manifest(path: Path, manifest: dict[str, Any]) -> str:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest), encoding="utf-8")
    os.chmod(path.parent, stat.S_IRWXU)
    os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    return hashlib.sha256(path.read_bytes()).hexdigest()


class _NoTty:
    @staticmethod
    def isatty() -> bool:
        return False


class _Tty:
    @staticmethod
    def isatty() -> bool:
        return True


@pytest.mark.skipif(os.name == "nt", reason="Windows chmod does not implement POSIX permission bits")
def test_v10_manifest_requires_private_mode_and_exact_catalog_version(tmp_path: Path) -> None:
    manifest_path = tmp_path / "schema-run" / "pt4-schema-manifest.json"
    _write_private_manifest(manifest_path, _manifest())
    manifest, fingerprint = pipeline._read_v10_manifest(manifest_path)
    assert manifest["catalog_query_version"] == 4
    assert fingerprint == hashlib.sha256(manifest_path.read_bytes()).hexdigest()

    os.chmod(manifest_path, 0o644)
    with pytest.raises(pipeline.PipelineExitError, match="permissions are not private"):
        pipeline._read_v10_manifest(manifest_path)


def test_v10_manifest_rejects_missing_required_type(tmp_path: Path) -> None:
    manifest = _manifest()
    manifest["columns"] = [row for row in manifest["columns"] if row["table"] != "lookup_actions"]
    path = tmp_path / "schema-run" / "manifest.json"
    _write_private_manifest(path, manifest)
    with pytest.raises(pipeline.PipelineExitError, match="lacks a required reviewed join column"):
        pipeline._verify_manifest_columns(manifest)


def test_no_tty_fails_before_password_prompt_or_database_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest_path = tmp_path / "schema-run" / "pt4-schema-manifest.json"
    fingerprint = _write_private_manifest(manifest_path, _manifest())
    if os.name == "nt":
        monkeypatch.setattr(pipeline, "_read_v10_manifest", lambda _path: (_manifest(), fingerprint))
    monkeypatch.setattr(pipeline.sys, "stdin", _NoTty())
    monkeypatch.setattr(
        pipeline.getpass,
        "getpass",
        lambda *_args, **_kwargs: pytest.fail("password prompt must not run without a TTY"),
    )
    monkeypatch.setattr(
        "fpdb_3_legacy.pt4_adapter.connection.connect_pt4",
        lambda *_args, **_kwargs: pytest.fail("no database connection is allowed without a TTY"),
    )
    expected_commit = pipeline._current_commit(Path(pipeline.__file__).resolve().parents[1])
    with pytest.raises(pipeline.PipelineExitError) as caught:
        pipeline.verify_joins_live(
            manifest_path,
            tmp_path / "new-output",
            expected_manifest_sha256=fingerprint,
            catalog_candidate_commit="a517a81d7d7277a588ff5c85cf93be2f527a5168",
            expected_commit=expected_commit,
        )
    assert caught.value.exit_code == 5
    assert not (tmp_path / "new-output").exists()


def test_live_probe_failure_writes_stage_only_without_exception_details(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class _Connection:
        @staticmethod
        def rollback() -> None:
            return None

        @staticmethod
        def close() -> None:
            return None

    class _QueryTimeout(Exception):
        sqlstate = "57014"

    output = tmp_path / "private-output"
    monkeypatch.setattr(pipeline.sys, "stdin", _Tty())
    monkeypatch.setattr(
        pipeline,
        "_preflight_join_run",
        lambda *_args, **_kwargs: ("candidate", {}, "manifest-fp", ("vpip",)),
    )
    monkeypatch.setattr(pipeline, "_pt4_config_for_masked_password", object)
    monkeypatch.setattr(pipeline, "_connect_join_read_only", lambda _config: _Connection())
    monkeypatch.setattr(pipeline, "_begin_read_only_snapshot", lambda _conn: ("on", "on", "repeatable read"))
    monkeypatch.setattr(pipeline, "_verify_live_schema_manifest", lambda _conn, _manifest: "schema-fp")
    monkeypatch.setattr(
        pipeline,
        "_run_join_probes",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            _QueryTimeout("private query detail /private/fake/path; PLAYER_NAME; fake-password")
        ),
    )

    with pytest.raises(pipeline.PipelineExitError, match="at JOIN_PROBES") as caught:
        pipeline.verify_joins_live(
            Path("AUTO_V10"),
            output,
            expected_manifest_sha256="0" * 64,
            catalog_candidate_commit="a517a81d7d7277a588ff5c85cf93be2f527a5168",
            expected_commit="b" * 40,
        )
    assert caught.value.exit_code == 6
    status_path = output / "join-validation-failure.json"
    status = json.loads(status_path.read_text(encoding="utf-8"))
    assert status["failure_stage"] == "JOIN_PROBES"
    assert status["failure_category"] == "query_timeout_or_cancelled"
    assert status["sqlstate"] == "57014"
    assert status["query_details_emitted"] is False
    status_text = status_path.read_text(encoding="utf-8")
    for sentinel in ("private query detail", "/private/fake/path", "PLAYER_NAME", "fake-password"):
        assert sentinel not in status_text
        assert sentinel not in str(caught.value)
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == ""
    if os.name != "nt":
        assert os.stat(status_path).st_mode & 0o777 == 0o600


def test_auto_manifest_resolution_uses_exact_v10_fingerprint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    audit_root = tmp_path / "home" / "Documents" / "fpdb-audits"
    manifest_path = audit_root / "schema-run-v10-test" / "pt4-schema-manifest.json"
    fingerprint = _write_private_manifest(manifest_path, _manifest())
    monkeypatch.setattr(pipeline.Path, "home", staticmethod(lambda: tmp_path / "home"))
    assert pipeline._resolve_v10_manifest(Path("AUTO_V10"), fingerprint) == manifest_path
    with pytest.raises(pipeline.PipelineExitError, match="manifest was not found"):
        pipeline._resolve_v10_manifest(Path("AUTO_V10"), "0" * 64)


def test_live_schema_must_match_exact_v10_definition_fingerprints(monkeypatch: pytest.MonkeyPatch) -> None:
    from tools import pt4_schema_discovery

    manifest = {
        "requested_metrics": ["vpip", "pfr"],
        "schema_fingerprint": "schema-fp",
        "pt4_application_version": "4.19.1",
        "pt4_definition_fingerprint": "definition-fp",
    }
    monkeypatch.setattr(
        pt4_schema_discovery,
        "discover_schema",
        lambda _connection, _metrics, **_kwargs: {
            "catalog_query_version": 4,
            "catalog_inventory_complete": True,
            "schema_fingerprint": "schema-fp",
            "pt4_application_version": "4.19.1",
            "pt4_definition_fingerprint": "definition-fp",
        },
    )
    assert pipeline._verify_live_schema_manifest(object(), manifest) == "schema-fp"

    monkeypatch.setattr(
        pt4_schema_discovery,
        "discover_schema",
        lambda _connection, _metrics, **_kwargs: {
            "catalog_query_version": 4,
            "catalog_inventory_complete": True,
            "schema_fingerprint": "different",
            "pt4_application_version": "4.19.1",
            "pt4_definition_fingerprint": "definition-fp",
        },
    )
    with pytest.raises(pipeline.PipelineExitError, match="catalog fingerprint differs"):
        pipeline._verify_live_schema_manifest(object(), manifest)


def test_join_evidence_keeps_projection_closed_without_a_bound_cohort() -> None:
    result = pipeline._private_join_manifest(
        "JOINS_VERIFIED",
        "1" * 40,
        "a517a81d7d7277a588ff5c85cf93be2f527a5168",
        "2" * 64,
        "3" * 64,
        25_000,
        ("vpip", "pfr"),
        "on",
        "on",
        "repeatable read",
        [],
        [],
    )
    assert result["contract_fingerprint"]
    assert result["probe_plan_fingerprint"]
    assert result["cohort_fingerprint"] is None
    assert result["cohort_binding_status"] == "UNBOUND_PREFIX_SAMPLE"
    assert result["projection_gate"] == "CLOSED"


def test_join_snapshot_starts_repeatable_read_only_and_verifies_it() -> None:  # noqa: C901
    class Cursor:
        def __init__(self) -> None:
            self.value: tuple[str, ...] = ()

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def execute(self, query: str) -> None:
            if query.startswith("SHOW transaction_read_only"):
                self.value = ("on",)
            elif query.startswith("SHOW default_transaction_read_only"):
                self.value = ("on",)
            elif query.startswith("SHOW transaction_isolation"):
                self.value = ("repeatable read",)

        def fetchone(self) -> tuple[str, ...]:
            return self.value

    class Connection:
        _cursor = Cursor()

        def cursor(self) -> Cursor:
            return self._cursor

    connection = Connection()
    assert pipeline._begin_read_only_snapshot(connection) == ("on", "on", "repeatable read")


def test_join_snapshot_rejects_non_repeatable_isolation() -> None:
    class Cursor:
        def __init__(self) -> None:
            self.query = ""

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_args: Any) -> None:
            return None

        def execute(self, query: str) -> None:
            self.query = query

        def fetchone(self) -> tuple[str, ...]:
            if self.query.startswith("SHOW transaction_isolation"):
                return ("read committed",)
            return ("on",)

    class Connection:
        def cursor(self) -> Cursor:
            return Cursor()

    with pytest.raises(pipeline.PipelineExitError, match="repeatable-read"):
        pipeline._begin_read_only_snapshot(Connection())


def test_cli_exposes_guarded_verify_joins_subcommand() -> None:
    parser = pipeline.build_parser()
    args = parser.parse_args(
        [
            "verify-joins",
            "--live",
            "--schema-manifest",
            "/private/manifest.json",
            "--expected-manifest-sha256",
            "0" * 64,
            "--catalog-candidate-commit",
            "a517a81d7d7277a588ff5c85cf93be2f527a5168",
            "--expected-commit",
            "0" * 40,
            "--output-dir",
            "/private/new-run",
        ]
    )
    assert args.command == "verify-joins"
    assert args.sample_limit == 25_000
    assert pipeline.LIVE_JOIN_EXIT_CODES[0] == "JOINS_VERIFIED"
    assert pipeline.LIVE_JOIN_EXIT_CODES[5] == "INTERACTIVE_AUTHENTICATION_REQUIRED"


def test_join_contract_names_match_native_vpip_gates() -> None:
    names = {contract.name for contract in pipeline._reviewed_join_contracts()}
    assert {
        "cash_stats_to_cash_summary",
        "cash_stats_to_action_p",
        "tourney_stats_to_hand_summary",
        "tourney_stats_to_action_p",
    } <= names
