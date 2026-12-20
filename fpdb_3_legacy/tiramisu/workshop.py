"""A table skin, checked and drawn by the copy of fpdb it is meant for (#1362, #1363).

The launcher knows nothing about skins. Which files are layers, what Qt draws of them and
how a comparison is made are in fpdb's ``replay_skin_check`` (#1352); this runs that tool
from the chosen source copy, in a test profile, and shows what it says. One definition
serves the artist here, the command line and the replayer.

The artist's files are read, never written.
"""

from __future__ import annotations

import ast
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

from fpdb_3_legacy.tiramisu import launch, profiles
from fpdb_3_legacy.tiramisu.installs import SOURCE, Installation, read_source
from fpdb_3_legacy.version_info import UNKNOWN

#: The slot and the test profile of the workshop, apart from those of the two copies.
WORKSHOP = "workshop"

CHECK_MODULE = "replay_skin_check"
THEMES = {"Dark": "dark_teal.xml", "Light": "light_blue.xml"}
#: Enough invented hands to fill every kind of table, and no more: each takes time to import.
DEMO_HANDS = 200


@dataclass(frozen=True)
class Render:
    """One comparison to make: what against what, on which hand, and how."""

    skin: Path
    #: The other skin; None for the built-in table.
    against: Path | None = None
    scenario: str = ""
    theme: str = THEMES["Dark"]
    dpr: int = 1


def output_image(window_id: str | None = None) -> Path:
    """Where a comparison is drawn before it is kept; its record is the ``.json`` beside it."""
    name = f"{window_id}/comparison.png" if window_id else "comparison.png"
    return profiles.launcher_home() / "workshop" / name


def scenarios(found: Installation) -> list[str]:
    """The invented hands the copy's tool can draw, read from its source."""
    if found.package is None:
        return []
    try:
        tree = ast.parse(read_source(found.package / "replay_skin_preview.py"))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    for node in tree.body:
        named = isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "SCENARIOS"
        if named and isinstance(node.value, ast.Dict):  # type: ignore[attr-defined]
            keys = node.value.keys  # type: ignore[attr-defined]
            return [key.value for key in keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
    return []


def why_not_check(found: Installation | None) -> str:
    """Why a copy cannot check a skin, or "" when it can."""
    if found is None or not found.launchable:
        return "Choose a development copy that opens first."
    if found.kind != SOURCE:
        return "A packaged build has no tool to check a skin: choose a source copy. It can still show one in fpdb."
    if found.package is None or not (found.package / f"{CHECK_MODULE}.py").is_file():
        return "This source copy is older than the skin check. Choose a later one."
    return ""


def check_command(found: Installation, wanted: Render, output: Path) -> tuple[str, ...]:
    """The copy's own tool, asked for a report and a picture."""
    command = [str(found.interpreter), "-m", f"fpdb_3_legacy.{CHECK_MODULE}", str(wanted.skin)]
    command += ["--preview", str(output), "--theme", wanted.theme, "--dpr", str(wanted.dpr)]
    if wanted.scenario:
        command += ["--scenario", wanted.scenario]
    if wanted.against is not None:
        command += ["--against", str(wanted.against)]
    return tuple(command)


def prepare() -> profiles.Profile:
    """The workshop's test profile, made and checked; :class:`LaunchRefusedError` when it leads elsewhere."""
    own = profiles.profile(WORKSHOP)
    reasons = launch.prepare(own)
    if reasons:
        raise launch.LaunchRefusedError(reasons)
    return own


def stamp(image: Path, found: Installation) -> None:
    """Add to a comparison's record which copy of fpdb drew it."""
    record = image.with_suffix(".json")
    content = json.loads(record.read_text(encoding="utf-8"))
    content["drawn_by"] = {
        "build": found.label,
        "revision": found.revision or found.identity.commit or UNKNOWN,
        "modified": found.identity.dirty,
    }
    record.write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8")


def keep(image: Path, target: Path) -> tuple[Path, Path]:
    """Copy a comparison and its record where the user asked."""
    from fpdb_3_legacy.replay_skin_preview import record_path_of

    target = target if target.suffix.lower() == ".png" else target.with_name(f"{target.name}.png")
    shutil.copyfile(image, target)
    record = record_path_of(target)
    shutil.copyfile(image.with_suffix(".json"), record)
    return target, record


# -- in fpdb itself --------------------------------------------------------------------------------------------


def plan(found: Installation, skin: Path | None) -> launch.Plan:
    """fpdb with a skin, or with its built-in table for None, in the workshop's profile."""
    made = launch.plan(WORKSHOP, found, profiles.profile(WORKSHOP), skin=skin)
    if skin is None and made.profile is not None and profiles.saved_setting(made.profile, "general", "replayer_skin"):
        raise launch.LaunchRefusedError(
            ["A table skin was chosen inside this test fpdb. Choose the built-in table there, or empty the profiles."]
        )
    return made


def _copy_settings(found: Installation) -> tuple[Path, Path]:
    """The settings a copy's own tools start from, the first that exists."""
    return found.root / profiles.CONFIG_NAME, found.root / f"{profiles.CONFIG_NAME}.example"


def demo_command(found: Installation, own: profiles.Profile) -> tuple[str, ...] | None:
    """The copy's own generator of invented hands, aimed at the workshop's profile; None without it.

    The generator starts from the copy's own settings, sends their SQLite database to the
    profile and empties the database it opens. In an older copy whose settings only name a
    server, that is the server: refused.
    """
    tool = found.root / "tools" / "make_demo_workspace.py"
    if found.kind != SOURCE or found.interpreter is None or not tool.is_file():
        return None
    settings = next((path for path in _copy_settings(found) if path.is_file()), None)
    if settings is not None and not profiles.names_sqlite(settings):
        reason = (
            f"{settings.name} in this copy names no SQLite database, and making hands would empty the one it names."
        )
        raise launch.LaunchRefusedError([reason, "Add a SQLite database to it, or choose another copy."])
    return (str(found.interpreter), str(tool), "--out", str(own.data), "--hands", str(DEMO_HANDS))


def has_hands(own: profiles.Profile) -> bool:
    """Whether the generator has finished in this profile: its last file is there."""
    return (own.data / "README.md").is_file()
