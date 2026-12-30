"""Local first-run settings and validation for the desktop setup wizard."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy.config_write_lock import config_write_lock
from fpdb_3_legacy.disabled_sites import is_site_disabled
from fpdb_3_legacy.i18n import gettext as _

SETUP_STATES = frozenset({"pending", "skipped", "complete"})


@dataclass(frozen=True)
class RoomSetup:
    site: str
    hero: str
    history: str
    summaries: str = ""


def is_placeholder_hero(name: str) -> bool:
    normalized = "".join(c for c in name.upper() if c.isalnum())
    return not normalized or normalized in {"YOURSCREENNAME", "YOURSCREENNAMEHERE"}


def is_new_profile(config, bootstrap=None) -> bool:
    if config.example_copy:
        return True
    return bool(
        bootstrap is not None
        and bootstrap.example_copy
        and os.path.realpath(config.file) == os.path.realpath(bootstrap.file)
    )


def should_start_setup(config, *, forced=False, hidden=False, bootstrap=None) -> bool:
    if hidden:
        return False
    if forced:
        return True
    state = config.general.get("desktop_setup")
    return state == "pending" or (state is None and is_new_profile(config, bootstrap))


def _update_config(config, update) -> None:
    """Apply edits to the latest file while sharing the HUD's write lock."""
    with config_write_lock(config.file):
        if config.reload() is False:
            raise OSError("Could not reload the configuration")
        try:
            update()
            config.save()
        except Exception:
            config.reload()
            raise
        if config.reload() is False:
            raise OSError("Could not reload the saved configuration")


def save_setup_state(config, state: str) -> None:
    if state not in SETUP_STATES:
        raise ValueError("Invalid setup state")

    def update():
        node = cx.find_first(config.doc, "general")
        if node is None:
            raise ValueError("Configuration has no general settings")
        cx.set_attr(node, "desktop_setup", state)
        config.general["desktop_setup"] = state

    _update_config(config, update)


def save_appearance(config, theme: str, popup_theme: str) -> None:
    """Persist appearance in this profile, including when it was selected with -c."""

    def update():
        node = cx.find_first(config.doc, "general")
        if node is None:
            raise ValueError("Configuration has no general settings")
        for key, value in (("qt_material_theme", theme), ("popup_theme", popup_theme)):
            cx.set_attr(node, key, value)
            config.general[key] = value

    _update_config(config, update)


def _readable_folder(value: str) -> str:
    if not value.strip():
        return ""
    folder = str(Path(value.strip()).expanduser())
    try:
        with os.scandir(folder):
            pass
    except OSError as exc:
        raise ValueError(_("Cannot read the selected folder: {folder}").format(folder=folder)) from exc
    return folder


def validate_rooms(rooms: list[RoomSetup], supported) -> list[RoomSetup]:
    if not rooms:
        raise ValueError(_("Add at least one room."))
    sites = set()
    paths = set()
    cleaned = []
    for room in rooms:
        site, hero = room.site.strip(), room.hero.strip()
        if site not in supported or is_site_disabled(site):
            raise ValueError(_("Choose a supported room."))
        if site in sites:
            raise ValueError(_("Each room can be configured only once."))
        if is_placeholder_hero(hero):
            raise ValueError(_("Enter the hero name for each room."))
        history = _readable_folder(room.history)
        if not history:
            raise ValueError(_("Choose a hand-history folder for each room."))
        key = os.path.normcase(os.path.realpath(history))
        if key in paths:
            raise ValueError(_("Two rooms use the same hand-history folder."))
        summaries = _readable_folder(room.summaries)
        if summaries and os.path.normcase(os.path.realpath(summaries)) in paths:
            raise ValueError(_("Two rooms use the same hand-history folder."))
        sites.add(site)
        paths.add(key)
        if summaries:
            paths.add(os.path.normcase(os.path.realpath(summaries)))
        cleaned.append(RoomSetup(site, hero, history, summaries))
    return cleaned


def save_rooms(config, rooms: list[RoomSetup]) -> list[RoomSetup]:
    rooms = validate_rooms(rooms, config.supported_sites)

    def update():
        if config.general.get("desktop_setup") == "pending":
            selected = {room.site for room in rooms}
            for site in config.supported_sites:
                if site not in selected:
                    cx.set_attr(config.get_site_node(site), "enabled", "False")
        for room in rooms:
            old_aliases = config.get_hero_aliases(room.site)
            config.edit_site(room.site, "True", room.hero, room.history, room.summaries)
            cx.set_attr(config.get_site_node(room.site), "TS_path", room.summaries)
            config.set_hero_aliases(room.site, [room.hero, *old_aliases[1:]])

    _update_config(config, update)
    return rooms
