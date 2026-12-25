"""Export and compare synthetic Draw Research snapshots on guarded databases.

Run with python -m tools.hh1619_sql_export --output NEW_DIRECTORY.
Live engines require the same disposable database settings as the SQL tests.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import tempfile
from pathlib import Path

import pytest

from tests.helpers.hh1619_disposable_db import require_hh1619_disposable_backend
from tests.test_hh1619_draw_sql_parity import _exercise


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def _differences(expected, observed, path=()):
    if type(expected) is not type(observed):
        return [{"path": list(path), "expected": expected, "observed": observed}]
    if isinstance(expected, dict):
        result = []
        for key in sorted(set(expected) | set(observed)):
            if key not in expected or key not in observed:
                result.append({"path": [*path, key], "expected": expected.get(key), "observed": observed.get(key)})
            else:
                result.extend(_differences(expected[key], observed[key], (*path, key)))
        return result
    if isinstance(expected, list):
        result = []
        for index in range(max(len(expected), len(observed))):
            if index >= len(expected) or index >= len(observed):
                result.append(
                    {
                        "path": [*path, index],
                        "expected": expected[index] if index < len(expected) else None,
                        "observed": observed[index] if index < len(observed) else None,
                    }
                )
            else:
                result.extend(_differences(expected[index], observed[index], (*path, index)))
        return result
    return [] if expected == observed else [{"path": list(path), "expected": expected, "observed": observed}]


def _decision_fingerprints(snapshot):
    report = snapshot["reports"]["all"]
    groups = {}
    for row in report["decision_ledger"]:
        groups.setdefault(("decision", *row["decision_id"]), []).append(row)
    for row in report["transition_ledger"]:
        identity = (
            "transition",
            row["database_hand_id"],
            row["player_id"],
            row["kind"],
            row["draw_number"],
            row["source_action_no"],
        )
        groups.setdefault(identity, []).append(row)
    return [{"identity": list(key), "sha256": _fingerprint(rows)} for key, rows in sorted(groups.items(), key=str)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New directory for synthetic exports")
    parser.add_argument("--backends", default="sqlite,postgresql,mysql", help="Comma-separated SQL test backends")
    args = parser.parse_args()
    backends = args.backends.split(",")
    if not backends or backends[0] != "sqlite" or len(set(backends)) != len(backends):
        parser.error("backends must start with sqlite and contain no duplicates")
    if any(backend not in {"sqlite", "postgresql", "mysql"} for backend in backends):
        parser.error("unsupported backend")
    # Verify all live targets before starting any exercise.
    try:
        settings = {
            backend: None if backend == "sqlite" else require_hh1619_disposable_backend(backend) for backend in backends
        }
    except (pytest.skip.Exception, pytest.fail.Exception) as exc:
        parser.error(str(exc))
    args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
    exports, versions = {}, {}
    with tempfile.TemporaryDirectory(prefix="hh1619-export-") as directory, pytest.MonkeyPatch.context() as monkeypatch:
        for backend in backends:
            with contextlib.redirect_stdout(io.StringIO()) as output:
                exports[backend] = _exercise(Path(directory) / backend, backend, monkeypatch, settings[backend])
            versions[backend] = output.getvalue().split(" version=", 1)[1].split(" canonical_sha256=", 1)[0].strip()
    comparisons = {}
    for backend, snapshot in exports.items():
        engine = "mariadb" if backend == "mysql" and "mariadb" in versions[backend].lower() else backend
        differences = _differences(exports["sqlite"], snapshot)
        comparisons[engine] = {
            "driver_backend": backend,
            "version": versions[backend],
            "canonical_sha256": _fingerprint(snapshot),
            "difference_count": len(differences),
            "differences": differences,
            "decision_fingerprints": _decision_fingerprints(snapshot),
        }
        (args.output / f"{engine}-synthetic.json").write_text(
            json.dumps(snapshot, ensure_ascii=False, sort_keys=True, indent=2, default=str) + "\n", encoding="utf-8"
        )
    (args.output / "differential-results.json").write_text(
        json.dumps(
            {"synthetic_only": True, "reference": "sqlite", "comparisons": comparisons},
            ensure_ascii=False,
            indent=2,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )
    return int(any(result["difference_count"] for result in comparisons.values()))


if __name__ == "__main__":
    raise SystemExit(main())
