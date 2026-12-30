"""Candidate selection must preserve immutable artifact and fixture identities."""

import json
import subprocess
import sys

import pytest

from tools.windows_candidate_manifest import DEFAULT, ROOT, load_manifest


def write_manifest(root, data):
    path = root / DEFAULT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_existing_candidate_is_valid():
    candidate = load_manifest(DEFAULT)
    assert candidate["artifact_name"] == "fpdb-pyinstaller-windows-x64"


@pytest.mark.parametrize("name", ["../" + DEFAULT, "/" + DEFAULT, DEFAULT + "\nrun_id=1", "uv.lock"])
def test_manifest_rejects_non_audit_paths(name):
    with pytest.raises(ValueError, match="path"):
        load_manifest(name)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("run_id", "0"),
        ("artifact_id", "12\nother=1"),
        ("artifact_name", "other"),
        ("source_sha", "abc"),
        ("archive_sha256", "0" * 63),
        ("uv_lock_sha256", 123),
        ("tournament_fixture_sha256", {"tournament_ko.txt": "0" * 64}),
    ],
)
def test_invalid_candidate_is_rejected(tmp_path, field, value):
    candidate = load_manifest(DEFAULT)
    candidate[field] = value
    write_manifest(tmp_path, candidate)
    with pytest.raises(ValueError):
        load_manifest(DEFAULT, tmp_path)


def test_github_outputs_use_validated_values(tmp_path, monkeypatch):
    output = tmp_path / "outputs"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    subprocess.run(
        [sys.executable, "tools/windows_candidate_manifest.py", "--github-output"], cwd=ROOT, check=True
    )
    candidate = load_manifest(DEFAULT)
    assert dict(line.split("=", 1) for line in output.read_text().splitlines()) == {
        "manifest": DEFAULT,
        "run_id": candidate["run_id"],
        "artifact_id": candidate["artifact_id"],
    }


def test_manifest_symlink_cannot_escape_audit_directory(tmp_path):
    target = tmp_path / "outside.json"
    target.write_text(json.dumps(load_manifest(DEFAULT)), encoding="utf-8")
    link = tmp_path / DEFAULT
    link.parent.mkdir(parents=True)
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(ValueError, match="escapes"):
        load_manifest(DEFAULT, tmp_path)
