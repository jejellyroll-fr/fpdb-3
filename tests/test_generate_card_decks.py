"""Deterministic source-to-SVG checks for the card deck pack generator."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parents[1]
GENERATOR = ROOT / "tools" / "generate_card_decks.py"
GENERATOR_SPEC = importlib.util.spec_from_file_location("generate_card_decks", GENERATOR)
assert GENERATOR_SPEC is not None and GENERATOR_SPEC.loader is not None
GENERATOR_MODULE = importlib.util.module_from_spec(GENERATOR_SPEC)
GENERATOR_SPEC.loader.exec_module(GENERATOR_MODULE)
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
        "ranks": {rank: {"path": TRIANGLE} for rank in RANKS},
        "suits": {suit: {"path": TRIANGLE} for suit in SUITS},
        "courts": {rank: TRIANGLE for rank in ("j", "q", "k")},
    }


def _run(*args: str) -> SimpleNamespace:
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
        returncode = GENERATOR_MODULE.main(list(args))
    return SimpleNamespace(returncode=returncode, stdout=stdout.getvalue(), stderr=stderr.getvalue())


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


def test_rendered_suit_glyph_pixels_meet_contrast_target(tmp_path: Path) -> None:
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    source = _source()
    _write_source(source_path, source)
    result = _run(str(source_path), "--output", str(output))
    assert result.returncode == 0, result.stderr

    def luminance(rgb: tuple[int, int, int]) -> float:
        channels = [component / 255 for component in rgb]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
        return sum(weight * value for weight, value in zip((0.2126, 0.7152, 0.0722), linear, strict=True))

    face_luminance = luminance((255, 255, 255))
    for suit, colour in source["palette"]["suits"].items():
        renderer = QSvgRenderer(str(output / f"{suit}_a.svg"))
        image = QImage(30, 42, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        renderer.render(painter, QRectF(0, 0, 30, 42))
        painter.end()
        expected = tuple(int(colour[index : index + 2], 16) for index in (1, 3, 5))
        assert any(image.pixelColor(x, y).getRgb()[:3] == expected for y in range(42) for x in range(30))
        glyph_luminance = luminance(expected)
        contrast = (face_luminance + 0.05) / (glyph_luminance + 0.05)
        assert contrast >= 3, f"rendered {suit} suit pixel contrast was {contrast:.2f}:1"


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


@pytest.mark.parametrize("path", ("M 0 0 Z", "M 10 10 L 50 50 L 90 90 Z"))
def test_degenerate_closed_paths_are_rejected(tmp_path: Path, path: str) -> None:
    source = _source()
    source["ranks"]["a"]["path"] = path
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    _write_source(source_path, source)

    result = _run(str(source_path), "--output", str(output))

    assert result.returncode != 0
    assert "visible filled geometry" in result.stderr
    assert not output.exists()


def test_paths_outside_the_normalized_source_square_are_rejected(tmp_path: Path) -> None:
    source = _source()
    source["suits"]["s"]["path"] = "M 10 10 L 110 10 L 50 90 Z"
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    _write_source(source_path, source)

    result = _run(str(source_path), "--output", str(output))

    assert result.returncode != 0
    assert "normalized 0..100 source square" in result.stderr
    assert not output.exists()


def test_size_specific_source_paths_are_refused_until_the_renderer_supports_them(tmp_path: Path) -> None:
    source = _source()
    source["ranks"]["a"]["compact_path"] = "M 10 10 L 90 10 L 50 90 Z"
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    _write_source(source_path, source)

    result = _run(str(source_path), "--output", str(output))

    assert result.returncode != 0
    assert "size-specific paths are unsupported" in result.stderr
    assert not output.exists()


@pytest.mark.parametrize("option", ("--proof-four", "--sheet"))
def test_check_mode_rejects_proof_outputs_without_writing(tmp_path: Path, option: str) -> None:
    source_path, output, proof = tmp_path / "source.json", tmp_path / "pack", tmp_path / "proof.svg"
    _write_source(source_path, _source())
    assert _run(str(source_path), "--output", str(output)).returncode == 0
    before = {path.name: path.read_bytes() for path in output.iterdir()}

    result = _run(str(source_path), "--output", str(output), "--check", option, str(proof))

    assert result.returncode != 0
    assert "--check cannot be combined" in result.stderr
    assert not proof.exists()
    assert {path.name: path.read_bytes() for path in output.iterdir()} == before


def test_proof_cannot_replace_a_generated_face(tmp_path: Path) -> None:
    source_path, output = tmp_path / "source.json", tmp_path / "pack"
    _write_source(source_path, _source())

    result = _run(str(source_path), "--output", str(output), "--proof-four", str(output / "s_a.svg"))

    assert result.returncode != 0
    assert "cannot replace generated pack files" in result.stderr
    assert not output.exists()


def test_generation_rejects_symlinked_output_and_reserved_face(tmp_path: Path) -> None:
    source_path, output, outside = tmp_path / "source.json", tmp_path / "pack", tmp_path / "outside"
    _write_source(source_path, _source())
    output.mkdir()
    (output / "generated-manifest.json").write_text(
        json.dumps({"generator": "generate_card_decks.py", "pack": {"id": "test-vector-pack"}}),
        encoding="utf-8",
    )
    outside.write_text("keep", encoding="utf-8")
    (output / "s_a.svg").symlink_to(outside)

    result = _run(str(source_path), "--output", str(output))

    assert result.returncode != 0
    assert "symlinked generated files" in result.stderr
    assert outside.read_text(encoding="utf-8") == "keep"


def test_generation_rejects_symlinked_output_directory(tmp_path: Path) -> None:
    source_path, target, output = tmp_path / "source.json", tmp_path / "target", tmp_path / "pack-link"
    _write_source(source_path, _source())
    target.mkdir()
    output.symlink_to(target, target_is_directory=True)

    result = _run(str(source_path), "--output", str(output))

    assert result.returncode != 0
    assert "output symlink" in result.stderr
    assert not list(target.iterdir())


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
