import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

from tools.windows_candidate_evidence import candidate_record, file_sha256

ROOT = Path(__file__).resolve().parents[1]
RUN = "https://github.com/owner/repo/actions/runs/123"
SHA = "a" * 40


def test_candidate_hashes_and_validation(tmp_path):
    archive = tmp_path / "candidate.tar.gz"
    data = b"x" * (1024 * 1024 + 17)
    archive.write_bytes(data)
    assert file_sha256(archive) == hashlib.sha256(data).hexdigest()
    record = candidate_record(archive, SHA, b"lock", RUN, "3.11.1")
    assert record["archive_sha256"] == hashlib.sha256(data).hexdigest()
    assert record["uv_lock_sha256"] == hashlib.sha256(b"lock").hexdigest()
    for sha, url, version in (("abc", RUN, "1"), (SHA, "https://example.com", "1"), (SHA, RUN, "")):
        with pytest.raises(ValueError):
            candidate_record(archive, sha, b"lock", url, version)


def test_cli_checks_checkout_and_does_not_overwrite(tmp_path):
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    archive = tmp_path / "candidate.tar.gz"
    archive.write_bytes(b"synthetic archive")
    output = tmp_path / "record.json"
    command = [
        sys.executable,
        str(ROOT / "tools/windows_candidate_evidence.py"),
        "--archive",
        str(archive),
        "--source-sha",
        sha,
        "--run-url",
        RUN,
        "--executable-version",
        "test",
        "--checkout",
        str(ROOT),
        "--output",
        str(output),
    ]
    subprocess.run(command, check=True, capture_output=True)
    assert json.loads(output.read_text())["source_sha"] == sha
    assert subprocess.run(command, capture_output=True).returncode != 0
    command[command.index("--source-sha") + 1] = "0" * 40
    assert subprocess.run(command, capture_output=True).returncode != 0


def test_recorded_windows_acceptance_matches_pinned_candidate():
    candidate = json.loads((ROOT / "docs/audits/windows-x64-candidate-20261230.json").read_text(encoding="utf-8"))
    evidence = json.loads((ROOT / "docs/audits/windows-x64-evidence-20261230.json").read_text(encoding="utf-8"))
    for field in ("source_sha", "run_id", "artifact_id", "archive_sha256"):
        assert evidence[field] == candidate[field]
    assert evidence["smoke"] == evidence["recovery_and_replay"] == "passed"
    recovery = evidence["recovery_checks"]
    for field in (
        "import",
        "duplicate",
        "annotations",
        "report_cache",
        "replay",
        "interrupted_write",
        "double_restore",
        "integrity",
        "restart",
        "replay_actions",
    ):
        assert recovery[field] == "passed"
    assert evidence["multi_table_endurance"] == evidence["tournament_restore"] == "passed"
    assert evidence["display_scaling"] == "unverified"
