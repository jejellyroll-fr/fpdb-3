"""Validate a Windows candidate manifest before downloading its pinned artifact."""

import argparse
import json
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT = "docs/audits/windows-x64-candidate-20261230.json"
HASH_FIELDS = (
    "artifact_zip_sha256", "archive_sha256", "uv_lock_sha256", "recovery_fixture_sha256",
    "fpdb_exe_sha256", "hud_exe_sha256",
)


def load_manifest(name, root=ROOT):
    """Accept only tracked-location audit names and strictly formatted identifiers."""
    if not re.fullmatch(r"docs/audits/windows-x64-candidate-[0-9]{8}(?:-[a-z0-9-]+)?\.json", name):
        raise ValueError("Invalid candidate manifest path")
    path = (root / name).resolve()
    if not path.is_relative_to((root / "docs/audits").resolve()):
        raise ValueError("Candidate manifest escapes audit directory")
    data = json.loads(path.read_text(encoding="utf-8"))
    validate_manifest(data)
    return data


def validate_manifest(data):
    if not isinstance(data, dict):
        raise ValueError("Invalid candidate manifest")
    for field in ("run_id", "artifact_id"):
        if not isinstance(data.get(field), str) or not re.fullmatch(r"[1-9][0-9]*", data[field]):
            raise ValueError(f"Invalid {field}")
    if data.get("artifact_name") != "fpdb-pyinstaller-windows-x64":
        raise ValueError("Invalid artifact_name")
    if not isinstance(data.get("source_sha"), str) or not re.fullmatch(r"[0-9a-f]{40}", data["source_sha"]):
        raise ValueError("Invalid source_sha")
    for field in HASH_FIELDS:
        if not isinstance(data.get(field), str) or not re.fullmatch(r"[0-9a-f]{64}", data[field]):
            raise ValueError(f"Invalid {field}")
    fixtures = data.get("tournament_fixture_sha256")
    if not isinstance(fixtures, dict) or set(fixtures) != {"tournament_ko.txt", "tournament_pko.txt"}:
        raise ValueError("Invalid tournament fixtures")
    if not all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) for value in fixtures.values()):
        raise ValueError("Invalid tournament fixture hash")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=DEFAULT)
    parser.add_argument("--github-output", action="store_true")
    args = parser.parse_args()
    data = load_manifest(args.manifest)
    if args.github_output:
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for key, value in (("manifest", args.manifest), ("run_id", data["run_id"]),
                               ("artifact_id", data["artifact_id"])):
                print(f"{key}={value}", file=output)


if __name__ == "__main__":
    main()
