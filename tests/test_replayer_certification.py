"""The certification of the replayer's tables (#1116): its hands, its checks, its report."""

from __future__ import annotations

import json
import subprocess  # nosec B404  # git with fixed arguments, in a repository of the test's own
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import defusedxml.ElementTree as DefusedElementTree
import pytest
from PySide6.QtCore import QRect, QRectF
from PySide6.QtGui import QColor, QImage

from fpdb_3_legacy import Deck, deck_preferences
from fpdb_3_legacy.replay_render import RenderOptions
from tools import make_demo_db
from tools.replayer_certification import __main__ as command_line
from tools.replayer_certification import campaign, hands, report, scenes, skins, workspace
from tools.replayer_certification.hand_text import HandText, InventedHandError, Table

SCENARIO = hands.Scenario(1, "a test", 2)
#: The general settings every campaign runs with.
SETTLED = {
    "check_for_updates": "False",
    "replayer_skin": "",
    "replayer_deck_type": "simple",
    "replayer_card_back": "back04",
}


def _hand(stacks: dict[str, int]) -> HandText:
    return HandText(Table(1, "Hold'em No Limit", (100, 200), len(stacks), button=1), stacks)


# -- the hands ---------------------------------------------------------------------------------------------------


def test_the_hands_are_the_same_at_every_run() -> None:
    assert hands.histories() == hands.histories()


def test_the_histories_name_invented_players_only() -> None:
    seated = {
        line.split(": ", 1)[1].rsplit(" (", 1)[0]
        for text in hands.histories().values()
        for line in text.splitlines()
        if line.startswith("Seat ") and "in chips" in line
    }
    assert seated <= {*hands.NAMES, *hands.LONG_NAMES}


def test_the_mixed_tournament_changes_game_inside_one_tournament() -> None:
    games = [text.splitlines()[0] for text in hands.mixed_tournament()]
    assert len(games) == 20
    assert all(str(hands.MIXED_TOURNAMENT) in game for game in games)
    for game in ("Hold'em Limit", "Omaha Hi/Lo Limit", "Razz Limit", "7 Card Stud Limit", "7 Card Stud Hi/Lo Limit"):
        assert sum(game in line for line in games) == 4, game


def test_a_card_cannot_be_dealt_twice() -> None:
    hand = _hand({"alice": 10000, "bob": 10000})
    hand.cards("Ah Kd")
    with pytest.raises(InventedHandError):
        hand.cards("2c Ah")


def test_every_scenario_of_the_issue_has_a_hand() -> None:
    assert {2, 6, 8, 9, 10} <= {scenario.seats for scenario in hands.SCENARIOS.values()}
    assert any(scenario.pots_at_end == 3 for scenario in hands.SCENARIOS.values())
    assert sum(scenario.boards == 2 for scenario in hands.SCENARIOS.values()) == 2


# -- the checks: each one seen to fail on a table that has the fault ---------------------------------------------


def _scene(**changes: Any) -> Any:
    """Two seats facing each other, everything where it should be."""
    seats = {
        "alice": SimpleNamespace(panel_rect=QRectF(400, 700, 200, 50), cards_rect=QRectF(450, 600, 100, 90)),
        "bob": SimpleNamespace(panel_rect=QRectF(400, 20, 200, 50), cards_rect=QRectF(450, 80, 100, 90)),
    }
    scene: dict[str, Any] = {
        "options": SimpleNamespace(
            canvas_rect=QRect(0, 0, 1000, 800), heroes="alice", gametype={"base": "hold"}, header_lines=[]
        ),
        "layout": SimpleNamespace(seats=seats),
        "board_areas": [QRectF(350, 350, 300, 90)],
        "card_areas": {name: seat.cards_rect for name, seat in seats.items()},
        "faces": {"alice": ["Ah", "Kd"], "bob": ["0", "0"]},
        "chips": SimpleNamespace(pills=[_pill("$5.00", "alice", QRectF(460, 550, 80, 24))], dealer_rect=None),
    }
    return SimpleNamespace(**(scene | changes))


def _pill(text: str, owner: str, rect: QRectF) -> Any:
    return SimpleNamespace(text=text, owner=owner, rect=rect)


def _found(scene: Any, scenario: hands.Scenario = SCENARIO, step: str = hands.LAST_ACTION) -> list[str]:
    return [problem["check"] for problem in scenes.geometry_problems(scene, scenario, step)]


def test_a_clean_table_has_no_problem() -> None:
    assert _found(_scene()) == []


@pytest.mark.parametrize(
    ("fault", "changes"),
    [
        ("outside the canvas", {"board_areas": [QRectF(-30, 350, 300, 90)]}),
        ("covered", {"board_areas": [QRectF(350, 530, 300, 90)], "chips": None}),
        (
            "bet nearer another seat",
            {"chips": SimpleNamespace(pills=[_pill("$5.00", "alice", QRectF(460, 200, 80, 24))], dealer_rect=None)},
        ),
        ("hidden card shown", {"faces": {"alice": ["Ah", "Kd"], "bob": ["Qs", "0"]}}),
        ("hero card hidden", {"faces": {"alice": ["Ah", "0"], "bob": ["0", "0"]}}),
    ],
)
def test_each_fault_is_found(fault: str, changes: dict[str, Any]) -> None:
    assert _found(_scene(**changes)) == [fault]


def test_the_opponents_cards_may_show_at_the_end() -> None:
    assert _found(_scene(faces={"alice": ["Ah", "Kd"], "bob": ["Qs", "Qd"]}), step=hands.END) == []


def test_stud_hides_the_down_cards_and_shows_the_others() -> None:
    options = SimpleNamespace(
        canvas_rect=QRect(0, 0, 1000, 800), heroes="alice", gametype={"base": "stud"}, header_lines=[]
    )
    fair = {"bob": ["0", "0", "Qs", "Qd", "2c", "3c", "0"]}
    assert _found(_scene(options=options, faces=fair)) == []
    assert _found(_scene(options=options, faces={"bob": ["0", "Kd", "Qs", "Qd"]})) == ["hidden card shown"]
    assert _found(_scene(options=options, faces={"bob": ["0", "0", "0", "Qd"]})) == ["up card hidden"]


def test_a_missing_side_pot_or_board_is_found() -> None:
    both = hands.Scenario(1, "a test", 2, boards=2, pots_at_end=2)
    assert _found(_scene(), both) == ["side pots missing"]
    assert _found(_scene(), both, hands.END) == ["board missing"]


def test_the_difference_counts_the_pixels_beyond_the_tolerance() -> None:
    first = QImage(4, 2, QImage.Format.Format_RGB32)
    first.fill(QColor(10, 10, 10))
    second = first.copy()
    second.setPixelColor(0, 0, QColor(12, 10, 10))
    second.setPixelColor(1, 0, QColor(90, 10, 10))
    assert scenes.difference(first, first.copy()) == 0
    assert scenes.difference(first, second) == 2
    assert scenes.difference(first, second, tolerance=8) == 1
    assert scenes.difference(first, QImage(5, 2, QImage.Format.Format_RGB32)) == 10


# -- the looks ---------------------------------------------------------------------------------------------------


def _git(folder: Path, *arguments: str) -> None:
    identity = ("-c", "user.name=alice", "-c", "user.email=alice@example.invalid", "-c", "commit.gpgsign=false")
    subprocess.run(  # nosec B603 B607  # nosemgrep  # git, fixed argv, no shell
        ("git", "-C", str(folder), *identity, *arguments), check=True, capture_output=True
    )


def test_a_skin_is_read_at_its_own_revision(tmp_path: Path) -> None:
    repo, skin = tmp_path / "repo", tmp_path / "repo" / "skin"
    skin.mkdir(parents=True)
    _git(repo, "init", "--quiet")
    for text in ("<svg>first</svg>", "<svg>second</svg>"):
        (skin / "background.svg").write_text(text, encoding="utf-8")
        (skin / "notes.txt").write_text("not a part of the skin", encoding="utf-8")
        _git(repo, "add", ".")
        _git(repo, "commit", "--quiet", "-m", text)
    old = skins.from_git(repo, "old", "HEAD~1", "skin", tmp_path / "looks")
    new = skins.from_git(repo, "new", "HEAD", "skin", tmp_path / "looks")
    assert old.folder is not None and new.folder is not None
    assert (old.folder / "background.svg").read_text(encoding="utf-8") == "<svg>first</svg>"
    assert list(old.files) == list(new.files) == ["background.svg"]
    assert old.files != new.files
    # The same folder again, at a revision that has another file: nothing of the first one stays.
    (skin / "background.svg").unlink()
    (skin / "table_felt.svg").write_text("<svg>third</svg>", encoding="utf-8")
    _git(repo, "add", "--all", ".")
    _git(repo, "commit", "--quiet", "-m", "third")
    again = skins.from_git(repo, "new", "HEAD", "skin", tmp_path / "looks")
    assert list(again.files) == ["table_felt.svg"]
    assert not (new.folder / "background.svg").exists()
    with pytest.raises(ValueError, match="no skin file"):
        skins.from_git(repo, "none", "HEAD", "elsewhere", tmp_path / "looks")


# -- the command line and the report -----------------------------------------------------------------------------


def test_pictures_are_refused_inside_the_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inside = str(campaign.REPO / "docs" / "pictures")
    assert command_line.main(["--root", str(tmp_path), "--out", inside, "all"]) == 2
    assert "inside the repository" in capsys.readouterr().err
    assert not Path(inside).exists()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "name",
        "name=revision",
        "name=:path",
        "=revision:path",
        "../up=revision:path",
        "..=revision:path",
        "synthetic=revision:path",
    ],
)
def test_a_skin_without_a_revision_is_refused(value: str, tmp_path: Path) -> None:
    root, out = str(tmp_path / "root"), str(tmp_path / "out")
    assert command_line.main(["--root", root, "--out", out, "all", "--skin", value]) == 2
    assert not (tmp_path / "root").exists()


@pytest.mark.parametrize("saved", ["", 'check_for_updates="True" replayer_skin="mine" replayer_deck_type="colour" '])
def test_a_saved_preference_does_not_reach_the_campaign(tmp_path: Path, saved: str) -> None:
    config = tmp_path / "HUD_config.xml"
    config.write_text(
        f'<FreePokerToolsConfig><general {saved}version="1"/><site screen_name="demo"/><site screen_name="bob"/>'
        "</FreePokerToolsConfig>",
        encoding="utf-8",
    )
    workspace.settle(config, "demo")
    root = DefusedElementTree.parse(config).getroot()
    assert root.find("general").attrib == {"version": "1", **SETTLED}
    assert [site.get("screen_name") for site in root.iter("site")] == [workspace.HERO, "bob"]


def test_a_configuration_without_general_settings_gets_them(tmp_path: Path) -> None:
    config = tmp_path / "HUD_config.xml"
    config.write_text("<FreePokerToolsConfig/>", encoding="utf-8")
    workspace.settle(config, "demo")
    general = DefusedElementTree.parse(config).getroot().find("general")
    assert general.attrib == SETTLED


def test_the_windows_draw_the_deck_of_the_offscreen_tables() -> None:
    hud_deck = {"deck_type": "colour", "card_back": "back03"}
    config = SimpleNamespace(general={**SETTLED, "deck_share": "replayer.all"}, get_hud_ui_parameters=lambda: hud_deck)
    choice = deck_preferences.resolve_deck_choice(config, deck_preferences.REPLAYER)
    assert (choice.face, choice.back) == (RenderOptions().deck_type, Deck.DEFAULT_CARD_BACK)


def test_the_configuration_is_the_shipped_one_not_the_saved_one(tmp_path: Path) -> None:
    assert workspace.SHIPPED_CONFIG.name == "HUD_config.xml.example"
    shipped = tmp_path / "shipped.xml"
    shipped.write_text('<FreePokerToolsConfig><general version="7"/></FreePokerToolsConfig>', encoding="utf-8")
    copied = make_demo_db.write_config(tmp_path, shipped)
    assert DefusedElementTree.parse(copied).getroot().find("general").attrib == {"version": "7"}


@pytest.mark.parametrize(
    ("asked", "full", "other"),
    [
        ([], ["built-in", "synthetic"], ["built-in", "synthetic"]),
        (["mine"], ["built-in", "synthetic", "mine"], ["built-in", "mine"]),
        (["draft", "final"], ["built-in", "synthetic", "final"], ["built-in", "final"]),
    ],
)
def test_the_windows_open_with_looks_that_were_prepared(asked: list[str], full: list[str], other: list[str]) -> None:
    names = ["built-in", "synthetic", *asked]
    assert campaign.window_looks(names, everything=True) == full
    assert campaign.window_looks(names, everything=False) == other


def test_an_earlier_run_is_forgotten_and_nothing_else(tmp_path: Path) -> None:
    _record(tmp_path, "built-in", "one", [])
    _record(tmp_path / "again", "gone", "two", [])
    (tmp_path / "desk-dark-en.json").write_text("{}", encoding="utf-8")
    (tmp_path / "notes.json").write_text("{}", encoding="utf-8")
    campaign.forget_results(tmp_path)
    assert [path.name for path in sorted(tmp_path.rglob("*.json"))] == ["notes.json"]


def test_the_looks_keep_the_order_they_were_asked_in(tmp_path: Path) -> None:
    for order, look in enumerate(("built-in", "synthetic", "zebra", "artist")):
        _record(tmp_path, look, "one", [], order=order)
    assert list(report.scene_records(tmp_path)) == ["built-in", "synthetic", "zebra", "artist"]


def _record(out: Path, look: str, pixels: str, problems: list[dict[str, Any]], order: int = 0) -> None:
    out.mkdir(parents=True, exist_ok=True)
    shot = {"scenario": "holdem-2max", "step": "end", "view": "v", "pixels": pixels, "problems": problems}
    (out / f"scenes-{look}.json").write_text(
        json.dumps({"look": look, "order": order, "shots": [shot]}), encoding="utf-8"
    )


def test_a_picture_that_changes_by_itself_is_named(tmp_path: Path) -> None:
    _record(tmp_path, "built-in", "one", [])
    _record(tmp_path, "synthetic", "two", [])
    _record(tmp_path / "again", "built-in", "one", [])
    _record(tmp_path / "again", "synthetic", "other", [])
    assert report.unstable(tmp_path) == ["synthetic holdem-2max--end--v"]


def test_a_problem_is_told_once_with_the_looks_it_is_on(tmp_path: Path) -> None:
    problem = {"check": "covered", "what": "a / b", "area": 3}
    _record(tmp_path, "built-in", "one", [problem])
    _record(tmp_path, "synthetic", "two", [problem])
    assert report.findings(report.scene_records(tmp_path), "problems") == [
        {
            "scenario": "holdem-2max",
            "check": "covered",
            "what": "a / b",
            "on": {"built-in": ["end v"], "synthetic": ["end v"]},
        }
    ]
