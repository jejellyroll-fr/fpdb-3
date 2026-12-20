"""Where the replayer's table skin comes from, and which source wins (#1114)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from fpdb_3_legacy import replay_skin_preferences as preferences

SVG = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>'


def _config(graphics: Path, saved: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(graphics_path=str(graphics), general={preferences.SKIN_ATTR: saved} if saved else {})


def test_nothing_set_is_the_builtin_table(tmp_path: Path) -> None:
    assert preferences.resolve_skin(_config(tmp_path), {}) == preferences.SkinChoice()


def test_a_saved_folder(tmp_path: Path) -> None:
    choice = preferences.resolve_skin(_config(tmp_path, str(tmp_path / "mine")), {})

    assert (choice.source, choice.folder) == (preferences.SAVED, tmp_path / "mine")


def test_the_environment_wins_over_the_saved_choice(tmp_path: Path) -> None:
    config = _config(tmp_path, str(tmp_path / "mine"))

    choice = preferences.resolve_skin(config, {preferences.SKIN_ENV: str(tmp_path / "draft")})

    assert (choice.source, choice.folder) == (preferences.FROM_ENVIRONMENT, tmp_path / "draft")
    assert preferences.saved_skin(config) == str(tmp_path / "mine"), "the saved choice is left alone"


def test_an_empty_variable_is_not_an_override(tmp_path: Path) -> None:
    assert preferences.resolve_skin(_config(tmp_path), {preferences.SKIN_ENV: ""}).source == preferences.BUILT_IN


def test_a_shipped_skin_follows_the_graphics_folder(tmp_path: Path) -> None:
    """Saved by name: a portable build that moves still finds it."""
    for install in ("old", "new"):
        pack = tmp_path / install / preferences.PACKS_FOLDER / "plain"
        pack.mkdir(parents=True)
        (pack / "table_felt.svg").write_text(SVG, encoding="utf-8")
    saved = f"{preferences.PACK_PREFIX}plain"

    assert preferences.bundled_packs(tmp_path / "new") == ["plain"]
    assert preferences.resolve_skin(_config(tmp_path / "old", saved), {}).folder == (
        tmp_path / "old" / preferences.PACKS_FOLDER / "plain"
    )
    assert preferences.resolve_skin(_config(tmp_path / "new", saved), {}).folder == (
        tmp_path / "new" / preferences.PACKS_FOLDER / "plain"
    )


def test_folders_without_a_drawing_are_not_packs(tmp_path: Path) -> None:
    (tmp_path / preferences.PACKS_FOLDER / "empty").mkdir(parents=True)

    assert preferences.bundled_packs(tmp_path) == []
    assert preferences.bundled_packs(tmp_path / "nowhere") == []
    assert preferences.bundled_packs(None) == []


@pytest.mark.parametrize("name", ["", "..", ".", "../cards", "a/b", "a\\b", "/etc"])
def test_a_pack_name_cannot_leave_the_packs_folder(tmp_path: Path, name: str) -> None:
    assert preferences.skin_folder(f"{preferences.PACK_PREFIX}{name}", tmp_path) is None


@pytest.mark.parametrize(
    "config", [None, SimpleNamespace(), SimpleNamespace(general=None), SimpleNamespace(general={})]
)
def test_a_config_without_the_setting(config) -> None:
    assert preferences.resolve_skin(config, {}) == preferences.SkinChoice()
