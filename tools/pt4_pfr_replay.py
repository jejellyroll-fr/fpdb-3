"""Compare two fresh FPDB player-hand exports without exposing source identities.

This is an offline regression aid, not native or legal certification. The input
exports must be created from the same authorized corpus in disposable databases.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import hmac
import json
import secrets
import unicodedata
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

METRICS = ("vpip_done", "vpip_opp", "pfr_done", "pfr_opp", "threebet_done", "threebet_opp")
POSITIONS = frozenset(("B", "S", "0", "1", "2", "3", "4", "5", "6", "7"))


def _identity(row: Mapping[str, str]) -> tuple[str, str, str]:
    def normalize(value: str) -> str:
        return unicodedata.normalize("NFC", " ".join(value.split())).casefold()

    key = tuple(normalize(row.get(field, "")) for field in ("site_name", "siteHandNo", "player_name"))
    if not all(key):
        raise ValueError("missing player-hand identity")
    return key  # type: ignore[return-value]


def _flag(value: str) -> bool | None:
    if value in ("1", "True", "true"):
        return True
    if value in ("0", "False", "false"):
        return False
    if value in ("", "None", "NULL"):
        return None
    raise ValueError("unsupported flag representation")


def _index(rows: Iterable[Mapping[str, str]]) -> dict[tuple[str, str, str], Mapping[str, str]]:
    result = {}
    for row in rows:
        key = _identity(row)
        if key in result:
            raise ValueError("duplicate player-hand identity")
        if not all(metric in row for metric in METRICS):
            raise ValueError("missing metric column")
        result[key] = row
    return result


def compare_exports(
    before: Iterable[Mapping[str, str]],
    after: Iterable[Mapping[str, str]],
    *,
    pseudonym_key: bytes,
) -> dict[str, Any]:
    """Compare exact identities and raw flags. Never return names or hand numbers."""
    if len(pseudonym_key) < 16:
        raise ValueError("a private key of at least 16 bytes is required")
    left, right = _index(before), _index(after)
    if not left or left.keys() != right.keys():
        raise ValueError("player-hand populations differ or are empty")
    changes = []
    other_changes = dict.fromkeys(METRICS, 0)
    for key in sorted(left):
        a, b = left[key], right[key]
        old = {metric: _flag(a[metric]) for metric in METRICS}
        new = {metric: _flag(b[metric]) for metric in METRICS}
        for metric in METRICS:
            if old[metric] != new[metric]:
                other_changes[metric] += 1
        if old["pfr_opp"] != new["pfr_opp"]:
            digest = hmac.new(pseudonym_key, json.dumps(key, ensure_ascii=False).encode(), hashlib.sha256).hexdigest()
            position = b.get("position", "")
            changes.append(
                {
                    "residual_id": "PFR-" + digest[:20],
                    "position": position if position in POSITIONS else "UNMAPPED",
                    "pfr_opportunity_before": old["pfr_opp"],
                    "pfr_opportunity_after": new["pfr_opp"],
                    "pfr_event_before": old["pfr_done"],
                    "pfr_event_after": new["pfr_done"],
                    "native_status": "UNAVAILABLE",
                    "independent_rights_status": "UNVERIFIED",
                }
            )
    return {
        "player_hand_rows": len(left),
        "raw_flag_change_counts": other_changes,
        "pfr_opportunity_changes": sorted(changes, key=lambda x: x["residual_id"]),
        "scope": "OFFLINE_FPDB_EXPORTS_ONLY",
        "certification": "UNVERIFIED",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path, required=True)
    parser.add_argument("--after", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    # Do not overwrite any existing report or expose input locations on errors.
    try:
        with (
            args.before.open(newline="", encoding="utf-8-sig") as a,
            args.after.open(newline="", encoding="utf-8-sig") as b,
        ):
            result = compare_exports(csv.DictReader(a), csv.DictReader(b), pseudonym_key=secrets.token_bytes(32))
        with args.output.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2, sort_keys=True)
            out.write("\n")
    except (OSError, ValueError, csv.Error):
        print(json.dumps({"status": "BLOCKED", "exit_code": 2}))
        return 2
    print(json.dumps({"status": "OFFLINE_COMPARISON_COMPLETE", "exit_code": 0}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
