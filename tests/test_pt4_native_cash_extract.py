from __future__ import annotations

import io
import json
import stat
from pathlib import Path
from types import SimpleNamespace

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
    result = SimpleNamespace(
        native_projection_counts={"vpip": {"vpip_events": 8, "opportunities": 10}, "pfr": {"pfr_events": 4}},
        native_metric_status={"vpip": "EXACT_COHORT_PROJECTED_CASH_ONLY", "pfr": "EXACT_COHORT_PROJECTED_CASH_ONLY"},
        transaction_read_only="on",
        default_transaction_read_only="on",
        selected_hand_count=10,
        pt4_player_row_count=22,
        manifest_path="/private/never-print-this/manifest.json",
    )

    def extract(_config, request, output_dir):
        assert request.metrics == ("vpip", "pfr")
        assert stat.S_IMODE(output_dir.stat().st_mode) == 0o700
        return result

    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_args: "memory-only-password")
    monkeypatch.setattr("fpdb_3_legacy.pt4_adapter.live_extract.extract_live_bundle", extract)
    stream = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", stream)

    assert cli.main(["--output-dir", str(output)]) == 0
    emitted = stream.getvalue()
    status = json.loads(emitted)
    assert status["cohort_binding"] == "EXACT_SELECTED_PLAYER_HAND_COHORT"
    assert status["top20_status"] == "NOT_RUN"
    assert status["player_level_comparison"] is False
    assert status["metrics"]["vpip"]["aggregate_counters"]["opportunities"] == 10
    assert "never-print-this" not in emitted
    assert "memory-only-password" not in emitted


def test_extraction_failure_does_not_emit_exception_details(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(cli.sys, "stdin", _Tty())
    monkeypatch.setattr(cli.getpass, "getpass", lambda *_args: "memory-only-password")

    def fail(*_args, **_kwargs):
        raise RuntimeError("sensitive SQL and PT4 identity")

    monkeypatch.setattr("fpdb_3_legacy.pt4_adapter.live_extract.extract_live_bundle", fail)
    stream = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", stream)

    assert cli.main(["--output-dir", str(tmp_path / "private-run")]) == 6
    assert "sensitive SQL" not in stream.getvalue()
    assert "memory-only-password" not in stream.getvalue()
    assert json.loads(stream.getvalue())["status"] == "NATIVE_EXTRACTION_FAILED_NO_DETAILS_EMITTED"


def test_missing_native_projection_is_incomplete_not_success() -> None:
    result = SimpleNamespace(
        native_projection_counts={},
        native_metric_status={"vpip": "UNAVAILABLE", "pfr": "UNAVAILABLE"},
        transaction_read_only="on",
        default_transaction_read_only="on",
        selected_hand_count=10,
        pt4_player_row_count=22,
    )

    status = cli._status(result)

    assert status["exit_code"] == 7
    assert status["status"] == "NATIVE_CASH_PROJECTION_INCOMPLETE"
    assert status["native_projection_executed"] is False
