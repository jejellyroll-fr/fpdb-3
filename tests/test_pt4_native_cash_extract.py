from __future__ import annotations

import io
import json
import os
import stat
from pathlib import Path

from fpdb_3_legacy.pt4_adapter import live_extract
from fpdb_3_legacy.pt4_adapter.connection import Pt4Config
from tools import pt4_native_cash_extract as cli


class _Tty:
    @staticmethod
    def isatty() -> bool:
        return True


class _NoTty:
    @staticmethod
    def isatty() -> bool:
        return False


def test_no_tty_fails_before_prompt_or_output_creation(tmp_path: Path, monkeypatch) -> None:
    output = tmp_path / "private-run"
    monkeypatch.setattr(cli.sys, "stdin", _NoTty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_args: (_ for _ in ()).throw(AssertionError("prompt")))
    stream = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", stream)

    assert cli.main(["--output-dir", str(output)]) == 5
    assert not output.exists()
    assert json.loads(stream.getvalue()) == {"exit_code": 5, "status": "INTERACTIVE_TTY_REQUIRED"}


def test_extract_reports_only_aggregate_status_and_keeps_output_private(tmp_path: Path, monkeypatch) -> None:
    output = tmp_path / "private-run"
    result = live_extract.NativeCashAggregateResult(
        native_projection_counts={"vpip": {"vpip_events": 8, "opportunities": 10}, "pfr": {"pfr_events": 4}},
        native_metric_status={"vpip": "EXACT_COHORT_PROJECTED_CASH_ONLY", "pfr": "EXACT_COHORT_PROJECTED_CASH_ONLY"},
        transaction_read_only="on",
        default_transaction_read_only="on",
        selected_hand_count=10,
        selected_player_hand_count=22,
    )

    def extract(_config, request):
        assert request.metrics == ("vpip", "pfr")
        return result

    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_args: "memory-only-password")
    monkeypatch.setattr("fpdb_3_legacy.pt4_adapter.live_extract.extract_native_cash_aggregates", extract)
    stream = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", stream)

    assert cli.main(["--output-dir", str(output)]) == 0
    emitted = stream.getvalue()
    status = json.loads(emitted)
    assert status["cohort_binding"] == "EXACT_SELECTED_PLAYER_HAND_COHORT"
    assert status["top20_status"] == "NOT_RUN"
    assert status["player_level_comparison"] is False
    assert status["metrics"]["vpip"]["aggregate_counters"]["opportunities"] == 10
    assert status["selected_player_hand_count"] == 22
    assert "memory-only-password" not in emitted
    if os.name != "nt":
        assert stat.S_IMODE(output.stat().st_mode) == 0o700
    assert {path.name for path in output.iterdir()} == {"native-cash-status.json"}


def test_extraction_failure_does_not_emit_exception_details(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_args: "memory-only-password")

    def fail(*_args, **_kwargs):
        raise RuntimeError("sensitive SQL and PT4 identity")

    monkeypatch.setattr("fpdb_3_legacy.pt4_adapter.live_extract.extract_native_cash_aggregates", fail)
    stream = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", stream)

    assert cli.main(["--output-dir", str(tmp_path / "private-run")]) == 6
    assert "sensitive SQL" not in stream.getvalue()
    assert "memory-only-password" not in stream.getvalue()
    assert json.loads(stream.getvalue())["status"] == "NATIVE_EXTRACTION_FAILED_NO_DETAILS_EMITTED"
    assert list((tmp_path / "private-run").iterdir()) == []


def test_invalid_sites_fail_before_password_prompt(tmp_path: Path, monkeypatch) -> None:
    output = tmp_path / "private-run"
    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_args: (_ for _ in ()).throw(AssertionError("prompt")))
    stream = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", stream)

    assert cli.main(["--output-dir", str(output), "--sites", ","]) == 2
    assert not output.exists()
    assert json.loads(stream.getvalue()) == {"exit_code": 2, "status": "INVALID_REQUEST"}


def test_native_error_emits_only_stage_and_sqlstate(tmp_path: Path, monkeypatch) -> None:
    output = tmp_path / "private-run"
    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_args: "memory-only-password")
    monkeypatch.setattr(
        "fpdb_3_legacy.pt4_adapter.live_extract.extract_native_cash_aggregates",
        lambda *_args: (_ for _ in ()).throw(live_extract.NativeCashAggregateError("SCHEMA_PREFLIGHT", "42P01")),
    )
    stream = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", stream)

    assert cli.main(["--output-dir", str(output)]) == 6
    status = json.loads(stream.getvalue())
    assert status == {
        "exit_code": 6,
        "failure_stage": "SCHEMA_PREFLIGHT",
        "sqlstate": "42P01",
        "status": "NATIVE_EXTRACTION_FAILED_NO_DETAILS_EMITTED",
    }
    assert "memory-only-password" not in stream.getvalue()
    assert json.loads((output / "native-cash-status.json").read_text()) == status
    unsafe_error = live_extract.NativeCashAggregateError("PT4_PASSWORD=/private/Player", "abcdef")
    assert unsafe_error.stage == "UNKNOWN"
    assert unsafe_error.sqlstate is None


def test_missing_native_projection_is_incomplete_not_success() -> None:
    result = live_extract.NativeCashAggregateResult(
        native_projection_counts={},
        native_metric_status={"vpip": "UNAVAILABLE", "pfr": "UNAVAILABLE"},
        transaction_read_only="on",
        default_transaction_read_only="on",
        selected_hand_count=10,
        selected_player_hand_count=22,
    )

    status = cli._status(result)

    assert status["exit_code"] == 7
    assert status["status"] == "NATIVE_CASH_PROJECTION_INCOMPLETE"
    assert status["native_projection_executed"] is False


def test_native_aggregate_function_uses_identity_only_population_without_raw_rows(monkeypatch) -> None:
    class _Transaction:
        @staticmethod
        def __enter__():
            return None

        @staticmethod
        def __exit__(*_args):
            return False

    class _Connection:
        closed = False

        class _Cursor:
            @staticmethod
            def __enter__():
                return _Connection._Cursor()

            @staticmethod
            def __exit__(*_args):
                return False

            @staticmethod
            def execute(*_args, **_kwargs):
                return None

        @staticmethod
        def transaction():
            return _Transaction()

        @staticmethod
        def cursor():
            return _Connection._Cursor()

        def close(self):
            self.closed = True

    connection = _Connection()
    monkeypatch.setattr(live_extract, "connect_pt4", lambda _config: connection)
    monkeypatch.setattr(live_extract, "_gate", lambda _conn: ("on", "on"))
    monkeypatch.setattr(
        live_extract, "_preflight_live_schema", lambda *_args: ({}, [], [], {}, ("id_hand", "id_player"))
    )

    def fetch_population(_conn, _request, _columns, *, transaction_open, include_raw_rows):
        assert transaction_open is True
        assert include_raw_rows is False
        return (
            [1, 2],
            [],
            [],
            (),
            {"vpip": "EXACT_COHORT_PROJECTED_CASH_ONLY", "pfr": "EXACT_COHORT_PROJECTED_CASH_ONLY"},
            {
                "vpip": {"player_hand_rows": 4, "vpip_events": 2, "opportunities": 3},
                "pfr": {"player_hand_rows": 4, "pfr_events": 1, "pfr_opportunities": 3},
            },
        )

    monkeypatch.setattr(live_extract, "_fetch_population", fetch_population)

    result = live_extract.extract_native_cash_aggregates(
        Pt4Config(), live_extract.LiveExtractRequest(limit=2, sites=("PokerStars",), metrics=("vpip", "pfr"))
    )

    assert result.selected_hand_count == 2
    assert result.selected_player_hand_count == 4
    assert result.native_metric_status["pfr"] == "EXACT_COHORT_PROJECTED_CASH_ONLY"
    assert connection.closed is True
