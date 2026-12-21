#!/usr/bin/env python3
"""Build deterministic, self-contained SVG card faces from a JSON vector source.

Source paths use a 0..100 square coordinate system and are kept in an editable
source manifest, outside ``gfx/cards``. Generated filenames follow Deck.py.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

SUITS = ("s", "h", "d", "c")
RANKS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")
NUMERIC_PIPS = {
    2: ((70, 50), (70, 140)),
    3: ((70, 45), (70, 95), (70, 145)),
    4: ((45, 50), (95, 50), (45, 140), (95, 140)),
    5: ((45, 50), (95, 50), (70, 95), (45, 140), (95, 140)),
    6: ((45, 45), (95, 45), (45, 95), (95, 95), (45, 145), (95, 145)),
    7: ((45, 42), (95, 42), (70, 68), (45, 95), (95, 95), (45, 148), (95, 148)),
    8: ((45, 42), (95, 42), (70, 68), (45, 95), (95, 95), (70, 122), (45, 148), (95, 148)),
    9: ((45, 42), (70, 42), (95, 42), (45, 95), (70, 95), (95, 95), (45, 148), (70, 148), (95, 148)),
    10: ((45, 38), (95, 38), (45, 68), (95, 68), (45, 98), (95, 98), (45, 128), (95, 128), (45, 158), (95, 158)),
}
PATH_CHARS = re.compile(r"^[MmLlHhVvCcSsQqTtAaZz0-9eE+.,\-\s]+$")
HEX_COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
PACK_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{1,39}$")


class DeckSourceError(ValueError):
    """The source manifest cannot produce a complete, safe card pack."""


def _require_keys(value: dict[str, Any], keys: set[str], context: str) -> None:
    missing = sorted(keys - value.keys())
    if missing:
        raise DeckSourceError(f"{context} is missing: {', '.join(missing)}")


def _path_data(value: Any, context: str) -> str:
    if not isinstance(value, str) or not value.strip() or not PATH_CHARS.fullmatch(value):
        raise DeckSourceError(f"{context} must be a non-empty SVG path using path commands only")
    if not re.search(r"[Mm]", value) or not re.search(r"[Zz]", value):
        raise DeckSourceError(f"{context} must contain a closed path")
    path = value.strip()
    document = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
        f'<path id="mark" d="{path}" fill="#000000"/>'
        "</svg>"
    )
    renderer = QSvgRenderer(QByteArray(document.encode("utf-8")))
    if not renderer.isValid():
        raise DeckSourceError(f"{context} is not valid SVG path geometry")
    bounds = renderer.boundsOnElement("mark")
    if bounds.isEmpty() or bounds.width() <= 0 or bounds.height() <= 0:
        raise DeckSourceError(f"{context} must contain visible filled geometry")
    tolerance = 1e-6
    if (
        bounds.left() < -tolerance
        or bounds.top() < -tolerance
        or bounds.right() > 100 + tolerance
        or bounds.bottom() > 100 + tolerance
    ):
        raise DeckSourceError(f"{context} must stay within the normalized 0..100 source square")
    image = QImage(100, 100, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    renderer.render(painter, "mark", QRectF(0, 0, 100, 100))
    painter.end()
    if not any(image.pixelColor(x, y).alpha() for y in range(100) for x in range(100)):
        raise DeckSourceError(f"{context} must contain visible filled geometry")
    return path


def _validate_pack(pack: Any) -> None:
    if not isinstance(pack, dict):
        raise DeckSourceError("pack must be a JSON object")
    _require_keys(pack, {"id", "version", "license", "attribution"}, "pack")
    if not isinstance(pack["id"], str) or not PACK_ID.fullmatch(pack["id"]):
        raise DeckSourceError("pack.id must be a lowercase filename-safe identifier")
    if not all(isinstance(pack[key], str) and pack[key].strip() for key in ("version", "license", "attribution")):
        raise DeckSourceError("pack version, license and attribution must be non-empty strings")


def _validate_palette(palette: Any) -> None:
    if not isinstance(palette, dict):
        raise DeckSourceError("palette must be a JSON object")
    _require_keys(palette, {"face", "outline", "rank", "suits"}, "palette")
    for token in ("face", "outline", "rank"):
        if not isinstance(palette[token], str) or not HEX_COLOR.fullmatch(palette[token]):
            raise DeckSourceError(f"palette.{token} must be a #RRGGBB colour")
    suit_colors = palette["suits"]
    if not isinstance(suit_colors, dict) or set(suit_colors) != set(SUITS):
        raise DeckSourceError("palette.suits must contain exactly s, h, d and c")
    for suit, colour in suit_colors.items():
        if not isinstance(colour, str) or not HEX_COLOR.fullmatch(colour):
            raise DeckSourceError(f"palette.suits.{suit} must be a #RRGGBB colour")


def _validate_paths(label: str, paths: Any, expected: set[str]) -> None:
    if not isinstance(paths, dict) or set(paths) != expected:
        actual = set(paths) if isinstance(paths, dict) else set()
        missing, extra = sorted(expected - actual), sorted(actual - expected)
        raise DeckSourceError(f"{label} mapping mismatch (missing={missing}, extra={extra})")
    for token, item in paths.items():
        if not isinstance(item, dict):
            raise DeckSourceError(f"{label}.{token} must be a JSON object")
        if set(item) != {"path"}:
            raise DeckSourceError(f"{label}.{token} must contain only the playable path; size-specific paths are unsupported")
        _path_data(item["path"], f"{label}.{token}.path")
        if "compact_path" in item:
            _path_data(item["compact_path"], f"{label}.{token}.compact_path")


def _validate(source: Any) -> dict[str, Any]:
    if not isinstance(source, dict):
        raise DeckSourceError("source manifest must be a JSON object")
    _require_keys(source, {"pack", "palette", "ranks", "suits", "courts"}, "source manifest")
    _validate_pack(source["pack"])
    _validate_palette(source["palette"])
    _validate_paths("ranks", source["ranks"], set(RANKS))
    _validate_paths("suits", source["suits"], set(SUITS))
    courts = source["courts"]
    if not isinstance(courts, dict) or set(courts) != {"j", "q", "k"}:
        raise DeckSourceError("courts must provide vector paths for j, q and k")
    for token, path in courts.items():
        _path_data(path, f"courts.{token}")
    return source


def _source_hash(source: dict[str, Any]) -> str:
    encoded = json.dumps(source, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _rank_path(source: dict[str, Any], token: str) -> str:
    return source["ranks"][token]["path"]


def _suit_path(source: dict[str, Any], suit: str) -> str:
    return source["suits"][suit]["path"]


def _path(path: str, colour: str, transform: str) -> str:
    return f'<path d="{path}" fill="{colour}" transform="{transform}"/>'


def _card_svg(source: dict[str, Any], suit: str, token: str, *, size: str = "standard") -> str:
    del size  # all proof sizes must render the same playable geometry
    palette = source["palette"]
    suit_colour = palette["suits"][suit]
    rank_path = _rank_path(source, token)
    pip_path = _suit_path(source, suit)
    # Each source path occupies a 100×100 square. These fixed transforms keep
    # the complete index inside the left 45% of the normalized 140×190 face.
    # The lower index uses the same path geometry and is rotated as a group.
    index = (
        _path(rank_path, palette["rank"], "translate(9 7) scale(.38 .38)")
        + _path(pip_path, suit_colour, "translate(12 45) scale(.29 .29)")
        + "<g transform=\"rotate(180 70 95)\">"
        + _path(rank_path, palette["rank"], "translate(9 7) scale(.38 .38)")
        + _path(pip_path, suit_colour, "translate(12 45) scale(.29 .29)")
        + "</g>"
    )
    if token == RANKS[-1]:
        center = _path(pip_path, suit_colour, "translate(35 60) scale(.70 .70)")
    elif token in {"j", "q", "k"}:
        center = _path(source["courts"][token], suit_colour, "translate(24 43) scale(.92 .92)")
    else:
        center = "".join(
            _path(pip_path, suit_colour, f"translate({x - 9} {y - 9}) scale(.18 .18)")
            for x, y in NUMERIC_PIPS[int(token)]
        )
    view = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 140 190">',
        f'<rect x="3" y="3" width="134" height="184" rx="12" fill="{palette["face"]}" stroke="{palette["outline"]}" stroke-width="3"/>',
        f'<g fill="none">{index}</g>',
        f'<g aria-label="{token} of {suit}" role="img">{center}</g>',
        "</svg>",
    ]
    return "\n".join(view) + "\n"


def _proof_svg(source: dict[str, Any], cards: list[tuple[str, str]], size: str, columns: int) -> str:
    face_width, face_height = (70, 95) if size == "compact" else (140, 190) if size == "standard" else (210, 285)
    gap = 12
    rows = (len(cards) + columns - 1) // columns
    out_width, out_height = columns * face_width + (columns + 1) * gap, rows * face_height + (rows + 1) * gap
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {out_width} {out_height}">']
    for index, (suit, token) in enumerate(cards):
        x = gap + (index % columns) * (face_width + gap)
        y = gap + (index // columns) * (face_height + gap)
        face = _card_svg(source, suit, token, size=size)
        inner = face.split("\n", 1)[1].rsplit("</svg>", 1)[0]
        parts.append(f'<svg x="{x}" y="{y}" width="{face_width}" height="{face_height}" viewBox="0 0 140 190">{inner}</svg>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def _expected_files(source: dict[str, Any]) -> dict[str, bytes]:
    files = {
        f"{suit}_{token}.svg": _card_svg(source, suit, token).encode("utf-8")
        for suit in SUITS
        for token in RANKS
    }
    manifest = {
        "generator": "generate_card_decks.py",
        "schema_version": 1,
        "pack": source["pack"],
        "source_sha256": _source_hash(source),
        "faces": {name: hashlib.sha256(content).hexdigest() for name, content in sorted(files.items())},
    }
    files["generated-manifest.json"] = (json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    return files


def _check_output(files: dict[str, bytes], output: Path) -> None:
    if not output.is_dir():
        raise DeckSourceError(f"check-only output directory does not exist: {output}")
    for name, content in files.items():
        path = output / name
        if not path.is_file() or path.read_bytes() != content:
            raise DeckSourceError(f"generated output differs or is missing: {path}")
    unexpected = sorted(p.name for p in output.iterdir() if p.name not in files)
    if unexpected:
        raise DeckSourceError(f"output contains unrelated files: {', '.join(unexpected)}")


def _prepare_output(files: dict[str, bytes], output: Path) -> None:
    if output.is_symlink():
        raise DeckSourceError(f"refusing to write through an output symlink: {output}")
    if output.exists():
        if not output.is_dir():
            raise DeckSourceError(f"output path is not a directory: {output}")
        marker = output / "generated-manifest.json"
        if marker.is_symlink():
            raise DeckSourceError(f"refusing to read a symlinked pack marker: {marker}")
        if not marker.is_file():
            raise DeckSourceError(f"refusing to overwrite an unmarked directory: {output}")
        current = json.loads(marker.read_text(encoding="utf-8"))
        incoming = json.loads(files["generated-manifest.json"].decode("utf-8"))
        if current.get("generator") != "generate_card_decks.py" or current.get("pack", {}).get("id") != incoming["pack"]["id"]:
            raise DeckSourceError(f"refusing to overwrite a different or user-authored pack: {output}")
        allowed = set(files)
        unrelated = sorted(p.name for p in output.iterdir() if p.name not in allowed)
        if unrelated:
            raise DeckSourceError(f"refusing to overwrite a directory with unrelated files: {', '.join(unrelated)}")
        linked = sorted(name for name in allowed if (output / name).is_symlink())
        if linked:
            raise DeckSourceError(f"refusing to overwrite symlinked generated files: {', '.join(linked)}")
    output.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        _atomic_write(output / name, content)


def _atomic_write(path: Path, content: bytes) -> None:
    """Write bytes by replacement so an existing symlink is never followed."""
    fd, temporary_name = tempfile.mkstemp(prefix=".deck-write-", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except OSError:
        temporary.unlink(missing_ok=True)
        raise


def _validate_proof_destinations(
    proof_four: Path | None,
    sheet: Path | None,
    output: Path,
    files: dict[str, bytes],
) -> None:
    destinations = [path for path in (proof_four, sheet) if path is not None]
    resolved = [path.resolve() for path in destinations]
    if len(set(resolved)) != len(resolved):
        raise DeckSourceError("proof and sheet destinations must be different files")
    generated = {(output / name).resolve() for name in files}
    if generated.intersection(resolved):
        raise DeckSourceError("proof and sheet destinations cannot replace generated pack files")
    symlinks = [str(path) for path in destinations if path.is_symlink()]
    if symlinks:
        raise DeckSourceError(f"refusing to write a proof through a symlink: {', '.join(symlinks)}")


def _write_or_check(files: dict[str, bytes], output: Path, *, check: bool) -> None:
    if check:
        _check_output(files, output)
        return
    _prepare_output(files, output)


def _load_source(path: Path) -> dict[str, Any]:
    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise DeckSourceError(f"duplicate JSON key {key!r} in {path}")
            result[key] = value
        return result

    try:
        raw = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)
    except (OSError, json.JSONDecodeError) as exc:
        raise DeckSourceError(f"cannot read JSON source manifest {path}: {exc}") from exc
    return _validate(raw)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="editable JSON vector source manifest")
    parser.add_argument("--output", type=Path, required=True, help="new, isolated generated pack directory")
    parser.add_argument("--check", action="store_true", help="compare generated bytes without writing")
    parser.add_argument("--proof-four", type=Path, help="write a four-card contact proof SVG")
    parser.add_argument("--sheet", type=Path, help="write a 52-face contact sheet SVG")
    parser.add_argument("--size", choices=("compact", "standard", "large"), default="standard", help="proof rendering size")
    args = parser.parse_args(argv)
    try:
        source = _load_source(args.source)
        files = _expected_files(source)
        if args.check and (args.proof_four or args.sheet):
            raise DeckSourceError("--check cannot be combined with --proof-four or --sheet")
        _validate_proof_destinations(args.proof_four, args.sheet, args.output, files)
        _write_or_check(files, args.output, check=args.check)
        proof_cards = [("s", "a"), ("h", "k"), ("d", "q"), ("c", "j")]
        if args.proof_four:
            args.proof_four.parent.mkdir(parents=True, exist_ok=True)
            _atomic_write(args.proof_four, _proof_svg(source, proof_cards, args.size, columns=4).encode("utf-8"))
        if args.sheet:
            args.sheet.parent.mkdir(parents=True, exist_ok=True)
            cards = [(suit, token) for suit in SUITS for token in RANKS]
            _atomic_write(args.sheet, _proof_svg(source, cards, args.size, columns=13).encode("utf-8"))
    except (DeckSourceError, OSError, json.JSONDecodeError) as exc:
        print(f"card deck generation failed: {exc}", file=sys.stderr)
        return 1
    action = "verified" if args.check else "generated"
    print(f"{action} 52 SVG faces for {source['pack']['id']} in {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
