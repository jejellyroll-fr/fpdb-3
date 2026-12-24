"""Run exact-cohort cash VPIP/PFR projections without a player comparator."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import stat
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _status(result: Any) -> dict[str, Any]:
    """Return only aggregate, non-identifying extraction evidence."""
    metrics = {
        name: {
            "aggregate_counters": result.native_projection_counts.get(name, {}),
            "status": result.native_metric_status.get(name, "UNAVAILABLE"),
        }
        for name in ("vpip", "pfr")
    }
    complete = all(
        item["status"] == "EXACT_COHORT_PROJECTED_CASH_ONLY" and bool(item["aggregate_counters"])
        for item in metrics.values()
    )
    return {
        "cohort_binding": "EXACT_SELECTED_PLAYER_HAND_COHORT",
        "comparison_executed": False,
        "exit_code": 0 if complete else 7,
        "metrics": metrics,
        "native_projection_executed": bool(result.native_projection_counts),
        "player_level_comparison": False,
        "read_only_verified": result.transaction_read_only == "on" and result.default_transaction_read_only == "on",
        "selected_hand_count": result.selected_hand_count,
        "selected_player_hand_count": result.selected_player_hand_count,
        "status": "NATIVE_CASH_PROJECTION_COMPLETE" if complete else "NATIVE_CASH_PROJECTION_INCOMPLETE",
        "top20_status": "NOT_RUN",
        "tournament_projection_status": "UNAVAILABLE",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--limit", type=int, default=1182)
    parser.add_argument("--sites", default="PokerStars,Winamax,iPoker")
    parser.add_argument("--seed", type=int, default=20261222)
    args = parser.parse_args(argv)

    from fpdb_3_legacy.pt4_adapter.live_extract import LiveExtractRequest

    try:
        request = LiveExtractRequest(
            limit=args.limit,
            sites=tuple(item.strip() for item in args.sites.split(",") if item.strip()),
            seed=args.seed,
            metrics=("vpip", "pfr"),
        )
        request.validate()
    except ValueError:
        print(json.dumps({"exit_code": 2, "status": "INVALID_REQUEST"}, sort_keys=True))
        return 2
    if not sys.stdin.isatty():
        print(json.dumps({"exit_code": 5, "status": "INTERACTIVE_TTY_REQUIRED"}, sort_keys=True))
        return 5
    output_dir = args.output_dir.expanduser().resolve()
    if output_dir.exists() or output_dir.is_symlink():
        print(json.dumps({"exit_code": 3, "status": "OUTPUT_COLLISION"}, sort_keys=True))
        return 3

    try:
        from fpdb_3_legacy.pt4_adapter.connection import Pt4Config
        from fpdb_3_legacy.pt4_adapter.live_extract import NativeCashAggregateError, extract_native_cash_aggregates

        password = getpass.getpass("PokerTracker 4 PostgreSQL password: ")
        if not password:
            print(json.dumps({"exit_code": 5, "status": "PASSWORD_NOT_SUPPLIED"}, sort_keys=True))
            return 5
        config = Pt4Config(
            host=os.environ.get("PT4_HOST", "localhost"),
            port=int(os.environ.get("PT4_PORT", "5432")),
            user=os.environ.get("PT4_USER", "postgres"),
            password=password,
            database=os.environ.get("PT4_DATABASE", "PT4 DB"),
        )
        os.umask(0o077)
        output_dir.mkdir(parents=False, mode=stat.S_IRWXU, exist_ok=False)
        os.chmod(output_dir, stat.S_IRWXU)
        result = extract_native_cash_aggregates(config, request)
        status = _status(result)
        if not status["read_only_verified"]:
            raise RuntimeError
        status_path = output_dir / "native-cash-status.json"
        status_path.write_text(json.dumps(status, sort_keys=True, indent=2), encoding="utf-8")
        status_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        print(json.dumps(status, sort_keys=True, indent=2))
        return status["exit_code"]
    except NativeCashAggregateError as exc:
        status = {"exit_code": 6, "failure_stage": exc.stage, "status": "NATIVE_EXTRACTION_FAILED_NO_DETAILS_EMITTED"}
        if exc.sqlstate:
            status["sqlstate"] = exc.sqlstate
        if output_dir.is_dir():
            status_path = output_dir / "native-cash-status.json"
            status_path.write_text(json.dumps(status, sort_keys=True, indent=2), encoding="utf-8")
            status_path.chmod(stat.S_IRUSR | stat.S_IWUSR)
        print(json.dumps(status, sort_keys=True))
        return 6
    except Exception:
        status = {
            "exit_code": 6,
            "failure_stage": "CLI_SETUP_OR_STATUS_WRITE",
            "status": "NATIVE_EXTRACTION_FAILED_NO_DETAILS_EMITTED",
        }
        print(json.dumps(status, sort_keys=True))
        return 6


if __name__ == "__main__":
    raise SystemExit(main())
