"""Deterministic source-to-SVG checks for the card deck pack generator."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "tools" / "generate_card_decks.py"
SUITS = ("s", "h", "d", "c")
RANKS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")
TRIANGLE = "M 10 10 L 90 10 L 50 90 Z"


def _source() -> dict:
    return {
        "pack": {"id": "test-vector-pack", "version": "0.1.0", "license": "CC0-1.0", "attribution": "synthetic test paths"},
        "palette": {
            "face": "#FFFFFF",
            "outline": "#14213D",
            "rank": "#14213D",
            "suits": {"s": "#14213D", "h": "#B00020", "d": "#005EB8", "c": "#006B3C"},
        },
        "ranks": {rank: {"path": TRIANGLE, "compact_path": TRIANGLE} for rank in RANKS},
        "suits": {suit: {"path": TRIANGLE, "compact_path": TRIANGLE} for suit in SUITS},
        "courts": {rank: TRIANGLE for rank in ("j", "q", "k")},
    }


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(GENERATOR), *args],
        check=False,
        capture_output=True,
        text=True,
    )


def _write_source(path: Path, source: dict) -> None:
    path.write_text(json.dumps(source, indent=2), encoding="utf-8")


def test_generates_exactly_52_valid_faces_and_proof_sheets(tmp_path: Path) -> None:
    source_path = tmp_path / "source.json"
    output = tmp_path / "pack"
    proof = tmp_path / "proof-four.svg"
    sheet = tmp_path / "sheet.svg"
    _write_source(source_path, _source())

    result = _run(
        str(source_path),
        "--output",
        str(output),
        "--proof-four",
        str(proof),
        "--sheet",
        str(sheet),
        "--size",
        "compact",
    )

    assert result.returncode == 0, result.stderr
    assert len(list(output.glob("*_*.svg"))) == 52
    assert json.loads((output / "generated-manifest.json").read_text(encoding="utf-8"))["schema_version"] == 1
    assert all(QSvgRenderer(str(face)).isValid() for face in output.glob("*_*.svg"))
    assert QSvgRenderer(str(proof)).isValid()
    assert QSvgRenderer(str(sheet)).isValid()


def test_generation_is_deterministic_and_check_only_detects_drift(tmp_path: Path) -> None:
    source_path = tmp_path / "source.json"
    first, second = tmp_path / "first", tmp_path / "second"
    _write_source(source_path, _source())
    assert _run(str(source_path), "--output", str(first)).returncode == 0
    assert _run(str(source_path), "--output", str(second)).returncode == 0
    assert {p.name: p.read_bytes() for p in first.iterdir()} == {p.name: p.read_bytes() for p in second.iterdir()}

    verified = _run(str(source_path), "--output", str(first), "--check")
    assert verified.returncode == 0, verified.stderr
    (first / "s_a.svg").write_text("<svg/>", encoding="utf-8")
    drift = _run(str(source_path), "--output", str(first), "--check")
    assert drift.returncode != 0
    assert "differs or is missing" in drift.stderr


def test_missing_face_source_is_rejected_without_writing_a_pack(tmp_path: Path) -> None:
    source = _source()
    del source["ranks"]["10"]
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    _write_source(source_path, source)

    result = _run(str(source_path), "--output", str(output))

    assert result.returncode != 0
    assert "ranks mapping mismatch" in result.stderr
    assert not output.exists()


def test_unsafe_path_and_unmarked_output_are_rejected(tmp_path: Path) -> None:
    source = _source()
    source["suits"]["s"]["path"] = '<script>alert(1)</script>'
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    _write_source(source_path, source)
    rejected = _run(str(source_path), "--output", str(output))
    assert rejected.returncode != 0
    assert "path commands only" in rejected.stderr
    assert not output.exists()

    source["suits"]["s"]["path"] = " "
    _write_source(source_path, source)
    blank = _run(str(source_path), "--output", str(output))
    assert blank.returncode != 0
    assert "non-empty SVG path" in blank.stderr
    assert not output.exists()

    source["suits"]["s"]["path"] = TRIANGLE
    _write_source(source_path, source)
    output.mkdir()
    (output / "keep-me.txt").write_text("user data", encoding="utf-8")
    refused = _run(str(source_path), "--output", str(output))
    assert refused.returncode != 0
    assert "unmarked directory" in refused.stderr
    assert (output / "keep-me.txt").read_text(encoding="utf-8") == "user data"


def test_duplicate_json_keys_are_rejected(tmp_path: Path) -> None:
    source_path = tmp_path / "source.json"
    source_path.write_text('{"pack": {}, "pack": {}}', encoding="utf-8")

    result = _run(str(source_path), "--output", str(tmp_path / "pack"))

    assert result.returncode != 0
    assert "duplicate JSON key 'pack'" in result.stderr


@pytest.mark.parametrize("rank", ("10", "a", "j", "q", "k"))
def test_face_names_follow_loader_tokens(tmp_path: Path, rank: str) -> None:
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    _write_source(source_path, _source())
    result = _run(str(source_path), "--output", str(output))

    assert result.returncode == 0, result.stderr
    assert (output / f"h_{rank}.svg").is_file()
