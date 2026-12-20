"""The throwaway database and configuration the certification runs on (#1116).

Everything goes into the folder the caller names: the invented hands, the demo cash
corpus that gives the HUD a past to read, and a copy of the shipped configuration.
``HOME`` points there too, so no personal setting or database is read or written.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path
from typing import Any

from tools.replayer_certification import hands

#: Demo hands imported for the HUD: enough for every seat to have statistics.
DEMO_HANDS = 400
DEMO_SEED = 1116
HERO = "alice"
#: What fpdb ships. ``HUD_config.xml`` beside it is the file fpdb saves to when run from the repository.
SHIPPED_CONFIG = Path(__file__).resolve().parents[2] / "HUD_config.xml.example"


def isolate(root: Path) -> None:
    """Keep this process away from the user's own fpdb folder. Call before importing fpdb."""
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    for name in ("HOME", "USERPROFILE", "XDG_CONFIG_HOME", "APPDATA"):
        os.environ[name] = str(home)
    os.environ.pop("FPDB_REPLAY_SKIN", None)


def settle(config_path: Path, demo_hero: str) -> None:
    """Make the copied configuration the same on every machine, whatever its owner had saved in it."""
    from defusedxml import ElementTree as DefusedElementTree

    from fpdb_3_legacy.deck_preferences import DEFAULT_BACK, DEFAULT_FACE, REPLAYER

    tree = DefusedElementTree.parse(config_path)
    root = tree.getroot()
    if root.find("general") is None:
        root.append(root.makeelement("general", {}))
    for site in root.iter("site"):
        if site.get("screen_name") == demo_hero:
            site.set("screen_name", HERO)
    for general in root.iter("general"):
        # The first start would ask whether to look for a new release: no, and no request is sent.
        general.set("check_for_updates", "False")
        # Each look is chosen by the campaign: a saved skin would be drawn in place of the built-in table.
        general.set("replayer_skin", "")
        # The deck of the offscreen tables: without it the windows would draw the cards of the HUD.
        general.set(f"{REPLAYER}_deck_type", DEFAULT_FACE)
        general.set(f"{REPLAYER}_card_back", DEFAULT_BACK)
    tree.write(config_path, encoding="utf-8", xml_declaration=True)


def build(root: Path, *, demo_hands: int = DEMO_HANDS) -> dict[str, int]:
    """Create the workspace from nothing and return how many hands of each kind it holds."""
    from tools import make_demo_db

    data = root / "data"
    if data.exists():
        shutil.rmtree(data)
    data.mkdir(parents=True)
    hands_dir = make_demo_db.generate(data, demo_hands, DEMO_SEED)
    for history in hands_dir.glob("*.txt"):
        # One hero for every hand, so that the viewers list them all.
        text = history.read_text(encoding="utf-8").replace(make_demo_db.HERO, HERO)
        history.write_text(text, encoding="utf-8")
    for name, text in hands.histories().items():
        (hands_dir / name).write_text(text, encoding="utf-8")
    config_path = make_demo_db.write_config(data, SHIPPED_CONFIG)
    settle(config_path, make_demo_db.HERO)
    total = make_demo_db.import_hands(config_path, hands_dir)
    certified = len(hand_ids(root))
    expected = sum(text.count("PokerStars Hand #") for text in hands.histories().values())
    if certified != expected:
        raise RuntimeError(f"{certified} of the {expected} invented hands were imported")
    return {"certified": certified, "demo": total - certified}


def database_path(root: Path) -> Path:
    return next((root / "data").glob("**/demo.db3"))


def hand_ids(root: Path) -> dict[int, int]:
    """The database id of each invented hand, by its history number."""
    with sqlite3.connect(database_path(root)) as connection:
        rows = connection.execute("SELECT siteHandNo, id FROM Hands WHERE siteHandNo BETWEEN 7000 AND 8999")
        return {int(number): int(hand) for number, hand in rows}


def open_config(root: Path) -> Any:
    from fpdb_3_legacy.Configuration import Config

    return Config(file=str(root / "data" / "HUD_config.xml"))


class Hands:
    """The scenarios' hands, as the replayer loads them."""

    def __init__(self, root: Path) -> None:
        from fpdb_3_legacy.Database import Database

        self.config = open_config(root)
        self.database = Database(self.config)
        self.ids = hand_ids(root)

    def load(self, scenario: hands.Scenario) -> Any:
        from fpdb_3_legacy import Hand

        if callable(scenario.hand):
            return scenario.hand()
        hand = Hand.hand_factory(self.ids[scenario.hand], self.config, self.database)
        if hand is None:
            raise RuntimeError(f"hand {scenario.hand} could not be read back")
        return hand

    def close(self) -> None:
        self.database.disconnect()
