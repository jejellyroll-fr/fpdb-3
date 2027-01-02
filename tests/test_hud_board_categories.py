"""The HUD loads the board for every game dealt one, and only for those (#1155, #1157).

Most of these are flop games. Drawmaha and its siblings draw *and* deal a
flop, a turn and a river, so they load the board too (#1157).
"""

from __future__ import annotations

import ast
import logging
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from fpdb_3_legacy import Card, Hud, loggingFpdb
from fpdb_3_legacy.FulltiltToFpdb import Fulltilt
from fpdb_3_legacy.hud_main_huds import HudMainHudsMixin
from fpdb_3_legacy.hud_read_service import HudReadService
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.MergeToFpdb import Merge
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.WinamaxToFpdb import Winamax

LEGACY_DIR = Path(Card.__file__).parent

FLOP_CATEGORIES = sorted(Card.BOARD_CATEGORIES)
# Draw games that also deal a community board: their hands carry board cards
# once the parser stores them (#1157).
DRAW_BOARD_CATEGORIES = sorted(Card.BOARD_DRAW_CATEGORIES)
NO_BOARD_CATEGORIES = [
    "studhi",
    "studhilo",
    "razz",
    "27_razz",
    "5_studhi",
    "27_3draw",
    "fivedraw",
    "badugi",
    "27_1draw",
]

BOARD = ("Qh", "Jh", "Th", "2c", "3d")
HOLE = {1: ("Ah", "Kh", "As", "Ks", "Ad"), 2: ("2h", "3h", "4h", "5h", "6h")}


def _database() -> MagicMock:
    database = MagicMock()
    database.get_cards.side_effect = lambda _hand: dict(HOLE)
    database.get_common_cards.return_value = {"common": BOARD}
    return database


def _hud_cards(category: str) -> dict:
    hud = SimpleNamespace(poker_game=category, db_hud_connection=_database())
    return Hud.Hud.get_cards(hud, 42)


def _hud_main_cards(category: str) -> dict:
    hud_main = SimpleNamespace(db_connection=_database())
    return HudMainHudsMixin.get_cards(hud_main, "42", category)


def _read_service_cards(category: str) -> dict:
    service = SimpleNamespace(database=_database())
    return HudReadService._cards(service, "42", category)


def _read_service_prefetched_cards(category: str) -> dict:
    service = SimpleNamespace(database=MagicMock())
    prefetched = {"cards": {"42": dict(HOLE)}, "common": {"42": BOARD}, "common_rows": {"42"}}
    return HudReadService._cards(service, "42", category, prefetched)


CARD_PATHS = [
    pytest.param(_hud_cards, id="Hud.get_cards"),
    pytest.param(_hud_main_cards, id="HudMainHudsMixin.get_cards"),
    pytest.param(_read_service_cards, id="HudReadService._cards"),
    pytest.param(_read_service_prefetched_cards, id="HudReadService._cards-prefetched"),
]


@pytest.mark.parametrize("get_cards", CARD_PATHS)
@pytest.mark.parametrize("category", FLOP_CATEGORIES)
def test_flop_games_get_the_board(get_cards, category: str) -> None:
    cards = get_cards(category)

    assert cards["common"] == BOARD
    assert cards[1] == HOLE[1]


@pytest.mark.parametrize("get_cards", CARD_PATHS)
@pytest.mark.parametrize("category", DRAW_BOARD_CATEGORIES)
def test_draw_games_that_deal_a_board_get_it(get_cards, category: str) -> None:
    cards = get_cards(category)

    assert cards["common"] == BOARD
    assert cards[1] == HOLE[1]


@pytest.mark.parametrize("get_cards", CARD_PATHS)
@pytest.mark.parametrize("category", NO_BOARD_CATEGORIES)
def test_stud_and_draw_games_get_no_board(get_cards, category: str) -> None:
    cards = get_cards(category)

    assert "common" not in cards
    assert cards[2] == HOLE[2]


def test_five_card_omaha_hi_lo_has_a_board() -> None:
    assert Card.has_board("5_omaha8")
    assert not Card.has_board(None)
    assert not Card.has_board("studhilo")


@pytest.mark.parametrize(
    ("common_result", "expected_key"),
    [({"common": ()}, "present"), ({}, "absent")],
)
def test_read_trace_distinguishes_an_absent_board_from_an_empty_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, common_result: dict, expected_key: str
) -> None:
    database = _database()
    database.get_common_cards.return_value = common_result
    handler = logging.FileHandler(tmp_path / "hud-trace.log", encoding="utf-8")
    trace_logger = loggingFpdb._hud_trace_log
    old_handlers, old_level = trace_logger.handlers[:], trace_logger.level
    monkeypatch.setattr(trace_logger, "handlers", [handler])
    trace_logger.setLevel(logging.INFO)
    try:
        service = SimpleNamespace(database=database)
        cards = HudReadService._cards(service, "private-hand-id-123", "5_omaha8")
        handler.flush()
    finally:
        handler.close()
        trace_logger.handlers = old_handlers
        trace_logger.setLevel(old_level)

    trace = (tmp_path / "hud-trace.log").read_text(encoding="utf-8")
    assert f"board_key={expected_key}" in trace
    assert "stage=read category=5_omaha8 board_eligible=True" in trace
    assert "cards_source=database board_source=database" in trace
    assert "private-hand-id-123" not in trace
    assert "Qh" not in trace and "Ah" not in trace
    expected_present = common_result.get("common") is not None
    assert ("common" in cards) is expected_present
    if expected_present:
        assert cards["common"] == common_result["common"]


def test_single_read_keeps_a_missing_board_absent() -> None:
    database = _database()
    database.get_common_cards.return_value = {"common": None}
    cards = HudReadService._cards(SimpleNamespace(database=database), "42", "5_omaha8")

    assert "common" not in cards


def test_bulk_read_keeps_absent_and_empty_boards_distinct_without_fallback() -> None:
    database = MagicMock()
    absent = HudReadService._cards(
        SimpleNamespace(database=database),
        "42",
        "5_omaha8",
        {"cards": {"42": dict(HOLE)}, "common": {"42": []}, "common_rows": set()},
    )
    empty = HudReadService._cards(
        SimpleNamespace(database=database),
        "43",
        "5_omaha8",
        {"cards": {"43": dict(HOLE)}, "common": {"43": ()}, "common_rows": {"43"}},
    )

    assert "common" not in absent
    assert empty["common"] == ()
    database.get_common_cards.assert_not_called()


def test_direct_hud_read_trace_records_counts_without_names_or_card_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "hud-trace.log"
    handler = logging.FileHandler(target, encoding="utf-8")
    trace_logger = loggingFpdb._hud_trace_log
    old_handlers, old_level = trace_logger.handlers[:], trace_logger.level
    monkeypatch.setattr(trace_logger, "handlers", [handler])
    trace_logger.setLevel(logging.INFO)
    try:
        hud = SimpleNamespace(db_hud_connection=_database(), poker_game="5_omaha8")
        Hud.Hud.get_cards(hud, "private-hand-id-456")
        handler.flush()
    finally:
        handler.close()
        trace_logger.handlers = old_handlers
        trace_logger.setLevel(old_level)

    trace = target.read_text(encoding="utf-8")
    assert "stage=read category=5_omaha8 board_eligible=True" in trace
    assert "cards_source=database board_source=database board_key=present visible_cards=5 known_seats=2" in trace
    assert "private-hand-id-456" not in trace
    assert "Qh" not in trace and "Ah" not in trace


def test_the_drawmaha_hybrids_have_a_board_and_the_other_draw_games_do_not() -> None:
    for category in DRAW_BOARD_CATEGORIES:
        assert Card.has_board(category), category
    for category in NO_BOARD_CATEGORIES:
        assert not Card.has_board(category), category


def _base_tuple(node: ast.Tuple, parent: ast.AST) -> bool:
    # These are lists of game bases, not (base, category) pairs.
    if [getattr(item, "value", None) for item in node.elts] != ["hold", "draw"]:
        return False
    if (isinstance(parent, ast.Compare) and parent.comparators[0] is node
            and isinstance(parent.ops[0], (ast.In, ast.NotIn))):
        left = parent.left
        return (
            isinstance(left, ast.Name) and left.id == "base"
            or isinstance(left, ast.Call) and isinstance(left.func, ast.Attribute)
            and left.func.attr == "get" and len(left.args) == 1
            and isinstance(left.args[0], ast.Constant) and left.args[0].value == "base"
        )
    return (
        isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name)
        and parent.func.id == "StepContract" and len(parent.args) > 4 and parent.args[4] is node
    )


def _hold_categories_in_source(source: str) -> set[str]:
    """Find literal category pairs, excluding verified uses as lists of bases."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Tuple) or len(node.elts) != 2:
            continue
        if not all(isinstance(item, ast.Constant) and isinstance(item.value, str) for item in node.elts):
            continue
        if node.elts[0].value == "hold" and not _base_tuple(node, parents[node]):
            found.add(node.elts[1].value)
    return found


def _parser_hold_categories() -> set[str]:
    found: set[str] = set()
    for path in LEGACY_DIR.glob("*.py"):
        found.update(_hold_categories_in_source(path.read_text(encoding="utf-8")))
    return found


def test_hold_category_scanner_ignores_only_base_lists() -> None:
    source = """
if base in ("hold", "draw"):
    pass
if gametype.get("base") in ("hold", "draw"):
    pass
StepContract("blinds", (), (), "description", ("hold", "draw"))
"""
    assert _hold_categories_in_source(source) == set()


def test_hold_category_scanner_detects_new_and_misclassified_pairs() -> None:
    source = """
games = {"new": ("hold", "new_category"), "bad": ("hold", "draw")}
arbitrary_name = ("hold", "future_category")
base, category = ("hold", "assigned_category")
if base == ("hold", "draw"):
    pass
"""
    assert _hold_categories_in_source(source) == {
        "new_category", "draw", "future_category", "assigned_category",
    }


def test_hold_category_scanner_reads_invalid_pair(tmp_path, monkeypatch) -> None:
    (tmp_path / "synthetic.py").write_text('games = {"bad": ("hold", "draw")}', encoding="utf-8")
    monkeypatch.setitem(globals(), "LEGACY_DIR", tmp_path)
    assert _parser_hold_categories() == {"draw"}


def test_every_hold_category_a_parser_emits_has_a_board() -> None:
    categories = _parser_hold_categories()

    assert "5_omaha8" in categories  # the scan really reads the parsers
    assert categories <= Card.BOARD_CATEGORIES, sorted(categories - Card.BOARD_CATEGORIES)


def test_every_category_a_parser_assigns_is_classified() -> None:
    """Categories set as ``info["category"] = "..."`` (AoF, for one) are covered too."""
    assignment = re.compile(r'\["category"\]\s*=\s*"([a-z0-9_]+)"')
    found: set[str] = set()
    for path in LEGACY_DIR.glob("*.py"):
        found.update(assignment.findall(path.read_text(encoding="utf-8")))
    # GGPokerSummary unpacks ``base, category = "hold", "holdem"`` on one line.
    found.discard("hold")

    assert "aof_omaha" in found  # the scan really reads the parsers
    unclassified = found - Card.BOARD_CATEGORIES - set(NO_BOARD_CATEGORIES)
    assert not unclassified, sorted(unclassified)


def test_every_all_in_or_fold_category_has_a_board() -> None:
    from fpdb_3_legacy import autonotes_aof

    registered = set(autonotes_aof._RULESETS)

    assert {autonotes_aof.AOF_HOLDEM_CATEGORY, autonotes_aof.AOF_OMAHA_CATEGORY} <= registered
    assert registered <= Card.BOARD_CATEGORIES, sorted(registered - Card.BOARD_CATEGORIES)


# Real hand histories: flop variants, and mixed games whose hands keep the
# category of the game being played (the mix is stored apart, in ``mix``).
REGRESSION_CASH = Path(__file__).resolve().parents[1] / "regression-test-files" / "cash"
VARIANT_FILES = [
    pytest.param("PokerStars", "Stars/Flop/NLH-PLO-6max-USD-0.10-0.20-201204.txt", id="mixed-nlh_plo"),
    pytest.param("PokerStars", "Stars/Flop/Omaha8-FL-USD-200802.HOSE.txt", id="mixed-hose-omaha8"),
    pytest.param("PokerStars", "Stars/Stud/7-StudHL-USD-0.04-0.08-200801.HOSE.two.hands.txt", id="mixed-hose-stud8"),
    pytest.param("Merge", "Merge/Mixed/HORSE-8max-USD-0.25-0.50-201409.new.format.txt", id="mixed-horse"),
    pytest.param(
        "Winamax", "Winamax/Draw/Triple Draw 2-7-FL-6max-EUR-25-50-201611._8games_.txt", id="mixed-8game-draw"
    ),
    pytest.param("KingsClub", "KingsClub/Flop/5-Card-PLO8-USD-11-22-202010.txt", id="5_omaha8"),
    pytest.param("Fulltilt", "FTP/Flop/PL-Courchevel-6max-play-25-50-201305.txt", id="courchevel"),
    pytest.param("Fulltilt", "FTP/Flop/NL-Irish-6max-USD-2.00-4.00-201304.txt", id="irish"),
    pytest.param("PokerStars", "Stars/Flop/6+Holdem-6max-USD-0.25-0.25.multiple.Cash.Out.txt", id="6_holdem"),
    pytest.param("KingsClub", "KingsClub/Draw/2-7 Drawmaha-FL-USD-60-120-202108.showdown.txt", id="drawmaha"),
    pytest.param("KingsClub", "KingsClub/Draw/2-7 Drawmaha-FL-USD-60-120-202108.txt", id="drawmaha-four-handed"),
    pytest.param("KingsClub", "KingsClub/Draw/2-7 Triple Draw Lowball-FL-USD-40-80-202101.txt", id="27_3draw"),
]
PARSERS = {
    "PokerStars": PokerStars,
    "Merge": Merge,
    "Winamax": Winamax,
    "KingsClub": KingsClub,
    "Fulltilt": Fulltilt,
}


@pytest.mark.parametrize(("parser", "relative"), VARIANT_FILES)
def test_real_hands_get_a_board_exactly_when_their_category_has_one(legacy_config, parser: str, relative: str) -> None:
    hands = PARSERS[parser](
        config=legacy_config, in_path=str(REGRESSION_CASH / relative), autostart=True
    ).getProcessedHands()

    assert hands
    for hand in hands:
        category = hand.gametype["category"]
        dealt = any(hand.board.get(street) for street in ("FLOP", "TURN", "RIVER"))
        if dealt:
            assert Card.has_board(category), (hand.handid, category, hand.gametype.get("mix"))
        if not Card.has_board(category):
            assert not dealt, (hand.handid, category)
    if Card.has_board(hands[0].gametype["category"]):
        assert any(hand.board.get("FLOP") for hand in hands), "no hand of the file reached the flop"
