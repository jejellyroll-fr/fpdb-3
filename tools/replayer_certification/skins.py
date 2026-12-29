"""The table looks compared, and which version of each artwork was used (#1116)."""

from __future__ import annotations

import hashlib
import json
import subprocess  # nosec B404  # fixed git argument vectors, never a shell
from dataclasses import dataclass, field
from pathlib import Path

from fpdb_3_legacy.replay_skin_renderer import LAYER_FILES, LAYER_REFERENCE_SIZES, SKIN_METADATA_FILE

BUILTIN = "built-in"
SYNTHETIC = "synthetic"
SKIN_FILES = (*LAYER_FILES.values(), SKIN_METADATA_FILE)


@dataclass(frozen=True)
class Look:
    """One table look: no folder for the built-in table."""

    name: str
    folder: Path | None = None
    #: Where the files come from, with the commit when it is a git tree.
    origin: str = ""
    #: The SHA-256 of each file of the skin.
    files: dict[str, str] = field(default_factory=dict)


def _digests(folder: Path) -> dict[str, str]:
    return {
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest()
        for name in SKIN_FILES
        if (folder / name).is_file()
    }


def _git(repo: Path, *arguments: str) -> bytes:
    return subprocess.run(  # nosec B603  # nosemgrep  # fixed git argv, no shell
        ("git", "-C", str(repo), *arguments), check=True, capture_output=True
    ).stdout


def from_git(repo: Path, name: str, revision: str, tree: str, into: Path) -> Look:
    """The skin ``tree`` as it is at ``revision``, copied to a folder of its own."""
    commit = _git(repo, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}").decode().strip()
    listed = _git(repo, "ls-tree", "--name-only", commit, f"{tree.rstrip('/')}/").decode().splitlines()
    folder = into / name
    folder.mkdir(parents=True, exist_ok=True)
    for name_of_file in SKIN_FILES:  # a file this revision does not have must not survive from another one
        (folder / name_of_file).unlink(missing_ok=True)
    for path in listed:
        if Path(path).name in SKIN_FILES:
            (folder / Path(path).name).write_bytes(_git(repo, "show", f"{commit}:{path}"))
    files = _digests(folder)
    if not files:
        raise ValueError(f"{tree} holds no skin file at {revision}")
    return Look(name, folder, f"{tree} at {commit}", files)


def synthetic(into: Path) -> Look:
    """A plain skin of flat colours: what shows here and not on Obsidian belongs to Obsidian's artwork."""
    folder = into / SYNTHETIC
    folder.mkdir(parents=True, exist_ok=True)

    def svg(width: int, height: int, body: str) -> str:
        return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}">{body}</svg>\n'

    table = 'x="{0}" y="{0}" width="{1}" height="{2}" rx="{3}" ry="{3}"'
    felt_width, felt_height = LAYER_REFERENCE_SIZES["table_felt"]
    frame_width, frame_height = LAYER_REFERENCE_SIZES["table_frame"]
    panel = '<rect x="2" y="2" width="364" height="96" rx="16" fill="#182430" stroke="{0}" stroke-width="{1}"/>'
    drawings = {
        "background.svg": svg(1920, 1080, '<rect width="1920" height="1080" fill="#26313c"/>'),
        "table_felt.svg": svg(
            felt_width, felt_height, f'<rect {table.format(0, felt_width, felt_height, felt_height // 2)} fill="#1f6f4a"/>'
        ),
        "table_frame.svg": svg(
            frame_width, frame_height,
            f'<rect {table.format(8, frame_width - 16, frame_height - 16, frame_height // 2 - 8)} '
            'fill="none" stroke="#6b4a2b" stroke-width="16"/>'
        ),
        "player_frame.svg": svg(368, 100, panel.format("#c8d2dc", 4)),
        "player_active_frame.svg": svg(368, 100, panel.format("#ffd34d", 7)),
        "tournament_header.svg": svg(680, 116, '<rect width="680" height="116" rx="10" fill="#101820"/>'),
        SKIN_METADATA_FILE: json.dumps({"felt_shape": "stadium"}) + "\n",
    }
    for name, text in drawings.items():
        (folder / name).write_text(text, encoding="utf-8")
    return Look(SYNTHETIC, folder, "written by tools/replayer_certification/skins.py", _digests(folder))
