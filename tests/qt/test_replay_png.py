"""Anonymous PNG export of a public replay spot (#1117).

``replay_png.render_spot_png`` renders the sanitized scene of one selected
decision into a forum-readable PNG: the #1113 prefix, the #1111 allowlisted
view and its seat aliases, then the #1115 offscreen renderer. These tests pin
the acceptance criteria: the decision frame renders offscreen at the requested
resolution with the preview's exact pixels, a Stud8 decision, a tournament and
PLO export cleanly with synthetic private identifiers (no sentinel reaches the
pixels, the metadata, the file name or the anonymous hand, and renaming every
private field leaves the PNG byte-identical), the file name is neutral, the
save is atomic with write failures reported and cancellation leaving no
partial file, and renders are serialized through the module lock.
"""

# pylint: disable=protected-access,redefined-outer-name  # pytest fixtures and preparation hooks

from __future__ import annotations

import copy
import struct
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtGui import QImage

from fpdb_3_legacy import replay_png as rp
from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.replay_context import ReplayContexts
from fpdb_3_legacy.replay_png import PngOptions, PngRefused, build_spot_hand, render_spot_png
from fpdb_3_legacy.replay_prefix import decision_cutoff, prefix_view
from fpdb_3_legacy.replay_render import RenderCancelled, RenderResult, build_replay_model
from fpdb_3_legacy.replay_share import suggested_filename
from tests.helpers import analytics_golden as golden

pytestmark = [
    pytest.mark.qt,
    pytest.mark.usefixtures("qapp"),
]  # qapp via pytest-qt; declared here so no test carries an unused parameter

ROOT = Path(__file__).resolve().parents[2]  # the repo root (this file lives in tests/qt/)
STARS = ROOT / "regression-test-files" / "cash" / "Stars"
TOUR = ROOT / "regression-test-files" / "tour" / "Stars"

HOLDEM = STARS / "Flop" / "NLHE-9max-USD-0.25-0.50-200801.4.way.split.unequal.rake.txt"
STUD8 = STARS / "Stud" / "7-StudHL-USD-0.04-0.08-200911.txt"
PLO = STARS / "Flop" / "5-Card-PLO-6max-USD-0.50-1.00-201305.shows.one.txt"
DRAW = STARS / "Draw" / "2-7 Single Draw-NL-USD-0.25-0.50-201106.standspat.txt"
TOURNEY = TOUR / "Flop" / "NLHE-2max-USD-STT-20-201209.txt"

SMALL = PngOptions(logical_width=400, logical_height=300)


# -- building hands, timelines and cutoffs ------------------------------------------------------------


@pytest.fixture(scope="module")
def config(tmp_path_factory: Any) -> Any:
    return golden.build_config(tmp_path_factory.mktemp("replay-png"))


def parse(config: Any, path: Path, index: int = 0, derive_stats: bool = True) -> Any:
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    hand = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()[index]
    if derive_stats:
        hand.stats.getStats(hand)
    return hand


def replay_model(hand: Any) -> Any:
    """The Replayer's timeline for ``hand``, built by the Replayer's own code (no widget)."""
    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
    replayer._format_hand_info = lambda _hand: ""
    return GuiReplayer._build_replay_model(replayer, hand)


def cutoff_at(hand: Any, model: Any, street: str, street_action_no: int = 1) -> Any:
    """The cutoff of the first frame waiting for ``street``'s action ``street_action_no``."""
    contexts = ReplayContexts(hand, model.states, model.steps)
    for context in contexts.all():
        next_action = context.next_action
        if (
            next_action is not None
            and next_action.street == street
            and next_action.street_action_no == street_action_no
        ):
            return decision_cutoff(hand, model.states, model.steps, context.frame_index)
    raise AssertionError(f"no frame waiting for {street} action {street_action_no}")


def load_spot(config: Any, path: Path, street: str) -> tuple[Any, Any, Any]:
    """A parsed hand, its timeline and the cutoff of one of its decisions."""
    hand = parse(config, path)
    model = replay_model(hand)
    return hand, model, cutoff_at(hand, model, street)


def rename_in_place(hand: Any) -> set[str]:
    """Give a freshly parsed hand synthetic private identifiers in every name field.

    Call this on a hand whose stats have NOT been derived yet, then derive
    them: player names become sentinels, and the hand id and site name become
    sentinels too. Seat order, stacks, actions and cards are untouched, so
    the public content -- and therefore the export -- must not change.
    """
    names = [str(row[1]) for row in hand.players]
    mapping = {name: f"ZzPrivate{i}999" for i, name in enumerate(names)}

    def ren(name: Any) -> Any:
        return mapping.get(str(name), name)

    for row in hand.players:
        row[1] = ren(row[1])
    for street, actions in hand.actions.items():
        hand.actions[street] = [(ren(action[0]), *action[1:]) for action in actions]
    for street, rows in hand.holecards.items():
        hand.holecards[street] = {ren(name): held for name, held in rows.items()}
    for street, rows in (hand.discards or {}).items():
        hand.discards[street] = {ren(name): cards for name, cards in rows.items()}
    hand.hero = ren(hand.hero)
    hand.sitout = {ren(name) for name in (hand.sitout or set())}
    hand.shown = {ren(name) for name in (hand.shown or set())}
    hand.mucked = {ren(name) for name in (hand.mucked or set())}
    hand.collectees = {ren(name): amount for name, amount in (hand.collectees or {}).items()}
    hand.cashOutAmounts = {ren(name): amount for name, amount in (hand.cashOutAmounts or {}).items()}
    hand.splashWinnings = {ren(name): amount for name, amount in (hand.splashWinnings or {}).items()}
    if getattr(hand, "pot", None) is not None:
        hand.pot.returned = {ren(name): amount for name, amount in (hand.pot.returned or {}).items()}
        hand.pot.committed = {ren(name): amount for name, amount in (hand.pot.committed or {}).items()}
        hand.pot.common = {ren(name): amount for name, amount in (hand.pot.common or {}).items()}
        hand.pot.antes = {ren(name): amount for name, amount in (hand.pot.antes or {}).items()}
        hand.pot.contenders = {ren(name) for name in (hand.pot.contenders or set())}
    hand.handid = 987654321
    hand.sitename = "SentinelSiteXYZ"
    return set(mapping.values()) | {"987654321", "SentinelSiteXYZ"}


def _strings_of(obj: Any, acc: set[str]) -> None:
    """Every string reachable in an object graph (for sentinel scans)."""
    if isinstance(obj, str):
        acc.add(obj)
    elif isinstance(obj, dict):
        for key, value in obj.items():
            _strings_of(key, acc)
            _strings_of(value, acc)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for value in obj:
            _strings_of(value, acc)
    elif hasattr(obj, "__dict__"):
        _strings_of(vars(obj), acc)


def _png_chunk_types(data: bytes) -> list[str]:
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    types = []
    pos = 8
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        types.append(data[pos + 4 : pos + 8].decode("latin1"))
        pos += 12 + length
    return types


def _pixels(image: QImage) -> bytes:
    converted = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    return bytes(converted.constBits())


# -- the decision frame renders offscreen, at the requested resolution -----------------------------------------


def test_renders_the_decision_frame_offscreen(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    png = render_spot_png(hand, cutoff, SMALL)

    assert not png.image.isNull()
    assert (png.image.width(), png.image.height()) == (400, 300)
    assert png.logical_width == 400 and png.logical_height == 300 and png.dpr == 1.0
    assert png.frame_index == png.frame_count - 2  # the state the cutoff waits for, not the end state
    assert "Turn" in png.header and "to act" in png.header
    assert png.elapsed_ms >= 0 and png.memory_bytes > 0


def test_nine_max_first_flop_exports_at_desktop_resolution(config: Any) -> None:
    """The preview and forum export may scale differently but use the same spot."""
    hand, _model, cutoff = load_spot(config, HOLDEM, "FLOP")
    compact = render_spot_png(hand, cutoff, PngOptions(logical_width=480, logical_height=300))
    export = render_spot_png(hand, cutoff, PngOptions(logical_width=1200, logical_height=800))

    assert compact.frame_index == export.frame_index
    assert compact.header == export.header and "Flop" in export.header
    assert (compact.image.width(), compact.image.height()) == (480, 300)
    assert (export.image.width(), export.image.height()) == (1200, 800)
    assert export.png_bytes()  # a complete PNG survives export encoding at the desktop size


def test_preview_matches_saved_pixels_at_requested_resolution(config: Any, tmp_path: Path) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    png = render_spot_png(hand, cutoff, PngOptions(logical_width=400, logical_height=300, dpr=2.0))

    assert (png.image.width(), png.image.height()) == (800, 600)  # logical size x DPR
    assert png.image.width() * 3 == png.image.height() * 4  # the 4:3 aspect ratio is preserved
    data = png.png_bytes()
    saved = png.save(tmp_path)
    assert saved.name == png.filename
    assert saved.read_bytes() == data  # the file carries exactly the encoded preview
    decoded = QImage()
    assert decoded.loadFromData(data)
    assert (decoded.width(), decoded.height()) == (800, 600)
    assert _pixels(decoded) == _pixels(png.image)  # saved pixels == preview pixels


def test_renders_are_byte_identical_for_equal_inputs(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    first = render_spot_png(hand, cutoff, SMALL)
    second = render_spot_png(hand, cutoff, SMALL)
    assert first.png_bytes() == second.png_bytes()


def test_a_mobile_portrait_resolution_renders(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    png = render_spot_png(hand, cutoff, PngOptions(logical_width=480, logical_height=800))
    assert not png.image.isNull()
    assert (png.image.width(), png.image.height()) == (480, 800)


# -- acceptance: a Stud8 decision, a tournament and PLO, with synthetic private identifiers --------------------


@pytest.mark.parametrize(
    ("path", "street"),
    [
        (HOLDEM, "TURN"),
        (STUD8, "FIFTH"),
        (PLO, "FLOP"),
        (TOURNEY, "PREFLOP"),
        (DRAW, "DRAWONE"),
    ],
    ids=["holdem", "stud8", "plo", "tournament", "draw"],
)
def test_games_export_anonymously_with_synthetic_private_identifiers(config: Any, path: Path, street: str) -> None:
    hand, _model, cutoff = load_spot(config, path, street)
    clone = parse(config, path, derive_stats=False)  # fresh parse: rename before stats are derived
    sentinels = rename_in_place(clone)
    clone.stats.getStats(clone)
    clone_model = replay_model(clone)
    clone_cutoff = cutoff_at(clone, clone_model, street)

    assert cutoff.seat == clone_cutoff.seat  # same decision, different private names
    assert prefix_view(hand, cutoff) == prefix_view(clone, clone_cutoff)  # the text path is name-blind too

    original = render_spot_png(hand, cutoff, SMALL)
    renamed = render_spot_png(clone, clone_cutoff, SMALL)
    assert not renamed.image.isNull()
    assert original.png_bytes() == renamed.png_bytes()  # no private field reaches the pixels
    assert original.header == renamed.header
    assert original.filename == renamed.filename

    data = renamed.png_bytes()
    assert not [s for s in sentinels if s.encode() in data]  # no sentinel in the file bytes
    assert not [s for s in sentinels if s in renamed.header or s in renamed.filename]

    spot = build_spot_hand(clone, clone_cutoff)
    strings: set[str] = set()
    _strings_of(vars(spot), strings)
    assert not [s for s in sentinels if any(s in text for text in strings)]  # none in the anonymous hand either


def test_stud8_keeps_only_face_up_cards_for_opponents(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, STUD8, "FIFTH")
    spot = build_spot_hand(hand, cutoff)
    hero_cards = spot.join_holecards(spot.hero, asList=True)
    assert hero_cards and "0x" not in hero_cards  # the hero's own cards, all known
    villain = next(row[1] for row in spot.players if row[1] != spot.hero)
    villain_cards = spot.join_holecards(villain, asList=True)
    assert "0x" in villain_cards  # down cards are backs, never stored cards


def test_plo_hero_keeps_their_own_cards_and_opponents_get_backs(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, PLO, "FLOP")
    spot = build_spot_hand(hand, cutoff)
    hero_cards = spot.join_holecards(spot.hero, asList=True)
    assert len(hero_cards) == 5 and "0x" not in hero_cards  # 5-Card PLO: five own cards
    villain = next(row[1] for row in spot.players if row[1] != spot.hero)
    assert set(spot.join_holecards(villain, asList=True)) == {"0x"}  # opponents: backs only


def test_tournament_export_carries_its_public_context(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, TOURNEY, "PREFLOP")
    png = render_spot_png(hand, cutoff, SMALL)
    view = prefix_view(hand, cutoff)
    assert view.tournament and view.chips
    assert "tournament" in png.filename
    assert "tournament" in png.header


# -- the file name and the metadata are neutral ------------------------------------------------------------------


def test_filename_is_neutral_deterministic_and_shared_with_the_text_export(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    png = render_spot_png(hand, cutoff, SMALL)
    assert png.filename == suggested_filename(prefix_view(hand, cutoff), "png")
    assert png.filename == render_spot_png(hand, cutoff, SMALL).filename  # deterministic
    assert png.filename.endswith(".png")
    assert all(part.isalnum() or part == "-" for part in png.filename[: -len(".png")].split("-"))


def test_png_metadata_carries_no_text_chunks(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    data = render_spot_png(hand, cutoff, SMALL).png_bytes()
    types = _png_chunk_types(data)
    assert set(types) <= {"IHDR", "pHYs", "IDAT", "IEND"}  # no tEXt/zTXt/iTXt chunk exists
    assert types[0] == "IHDR" and types[-1] == "IEND"


# -- atomic save, write failures, cancellation -------------------------------------------------------------------


def test_save_is_atomic_and_leaves_no_partial_file(config: Any, tmp_path: Path) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    png = render_spot_png(hand, cutoff, SMALL)
    saved = png.save(tmp_path)
    assert saved.read_bytes() == png.png_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == [png.filename]  # no .part file left
    again = png.save(tmp_path)  # an overwrite is still one atomic replace
    assert again.read_bytes() == png.png_bytes()
    assert sorted(p.name for p in tmp_path.iterdir()) == [png.filename]


def test_save_reports_write_failures_and_cleans_up(config: Any, tmp_path: Path, monkeypatch: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    png = render_spot_png(hand, cutoff, SMALL)

    with pytest.raises(PngRefused):
        png.save(tmp_path / "missing" / "dir")

    def broken_replace(src: Any, dst: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(rp.os, "replace", broken_replace)
    with pytest.raises(PngRefused, match="disk full"):
        png.save(tmp_path)
    assert not list(tmp_path.iterdir())  # the temporary file was removed


def test_cancel_leaves_no_partial_file(config: Any, tmp_path: Path) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    png = render_spot_png(hand, cutoff, SMALL)
    with pytest.raises(RenderCancelled):
        png.save(tmp_path, cancel=lambda: True)
    assert not list(tmp_path.iterdir())
    with pytest.raises(RenderCancelled):
        render_spot_png(hand, cutoff, SMALL, cancel=lambda: True)


# -- serial rendering: the process-global gettext/locale swap is locked ------------------------------------------


def test_the_render_lock_is_held_during_the_render(config: Any, monkeypatch: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    assert isinstance(rp._RENDER_LOCK, type(threading.Lock()))
    held: list[bool] = []
    real_render = rp.render_frame_image

    def checking_render(*args: Any, **kwargs: Any) -> RenderResult:
        held.append(rp._RENDER_LOCK.locked())
        return real_render(*args, **kwargs)

    monkeypatch.setattr(rp, "render_frame_image", checking_render)
    render_spot_png(hand, cutoff, SMALL)
    assert held == [True]


def test_concurrent_requests_queue_on_the_lock(config: Any, monkeypatch: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    # a stand-in result built on the GUI thread: real rendering must stay there
    # (Deck enforces it), so the stub returns this instead of rendering
    probe = RenderResult(
        image=QImage(8, 8, QImage.Format.Format_ARGB32_Premultiplied),
        logical_width=8,
        logical_height=8,
        dpr=1.0,
        frame_index=0,
        frame_count=2,
        elapsed_ms=0.0,
        memory_bytes=256,
    )
    active = 0
    peak = 0
    counter_lock = threading.Lock()

    def slow_render(*args: Any, **kwargs: Any) -> RenderResult:  # pylint: disable=unused-argument  # the stub must match the real render's signature
        nonlocal active, peak
        with counter_lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with counter_lock:
            active -= 1
        return probe

    monkeypatch.setattr(rp, "render_frame_image", slow_render)
    errors: list[Exception] = []

    def worker() -> None:
        try:
            render_spot_png(hand, cutoff, SMALL)
        except Exception as error:  # noqa: BLE001 - collected for the assertion below
            errors.append(error)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors
    assert peak == 1  # renders never interleave: they queue on the module lock


# -- the decision frame includes the cutoff street's opening ------------------------------------------------------


def test_the_decision_frame_opens_the_cutoff_street(config: Any) -> None:
    """A stud street dealt but not yet bet on must still be opened (#1117 frame rule)."""
    hand, _model, cutoff = load_spot(config, STUD8, "FOURTH")
    spot = build_spot_hand(hand, cutoff)
    opened = build_replay_model(spot, info="", open_streets=(cutoff.street,))
    assert getattr(opened.states[-2], "street", None) == "FOURTH"  # the decision frame
    stopped = build_replay_model(spot, info="")
    assert getattr(stopped.states[-2], "street", None) != "FOURTH"  # without open_streets it stops early
    png = render_spot_png(hand, cutoff, SMALL)  # the export uses the opening internally
    assert not png.image.isNull()
    assert "4th street" in png.header


# -- fail-closed refusals -----------------------------------------------------------------------------------------


def test_unknown_game_base_is_refused(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    clone = copy.deepcopy(hand)
    clone.gametype["base"] = "exotic"
    # the #1111 layer refuses unmodeled visibility first; the export propagates it
    with pytest.raises(ValueError, match="game base"):
        build_spot_hand(clone, cutoff)


def test_unknown_table_size_is_refused(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    clone = copy.deepcopy(hand)
    clone.maxseats = None
    with pytest.raises(PngRefused, match="table size"):
        build_spot_hand(clone, cutoff)


def test_a_shared_seventh_street_card_is_refused(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, STUD8, "FIFTH")
    clone = copy.deepcopy(hand)
    clone.sharedCard7Players = {str(clone.players[0][1])}
    with pytest.raises(PngRefused, match="shared seventh"):
        build_spot_hand(clone, cutoff)


def test_a_stud_prefix_with_no_second_betting_street_is_refused(config: Any) -> None:
    hand, model, _cutoff = load_spot(config, STUD8, "FIFTH")
    bring_in = cutoff_at(hand, model, hand.actionStreets[0], 1)  # the very first action of the hand
    with pytest.raises(PngRefused, match="second betting street"):
        build_spot_hand(hand, bring_in)


def test_a_sitout_player_is_excluded_like_the_text_view(config: Any) -> None:
    hand, model, _cutoff = load_spot(config, HOLDEM, "TURN")
    cutoff = cutoff_at(hand, model, "PREFLOP", 1)  # before anyone but the blinds has acted
    blind_posters = {str(action[0]) for action in hand.actions.get("BLINDSANTES", [])}
    sitout = next(
        str(row[1]) for row in hand.players if str(row[1]) not in blind_posters and str(row[1]) != str(hand.hero)
    )
    clone = copy.deepcopy(hand)
    clone.sitout = {sitout}
    spot = build_spot_hand(clone, cutoff)
    view = prefix_view(clone, cutoff)
    assert [row[1] for row in spot.players] == [seat.alias for seat in view.seats]  # same seats as the text view
    assert sitout not in {str(row[1]) for row in spot.players}


# -- the source hand is only read ---------------------------------------------------------------------------------


def test_the_source_hand_is_not_mutated(config: Any) -> None:
    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    before = {
        "players": copy.deepcopy(hand.players),
        "actions": copy.deepcopy(hand.actions),
        "holecards": copy.deepcopy(hand.holecards),
        "gametype": copy.deepcopy(hand.gametype),
        "handText": hand.handText,
        "handid": hand.handid,
        "sitename": hand.sitename,
    }
    render_spot_png(hand, cutoff, SMALL)
    build_spot_hand(hand, cutoff)
    assert hand.players == before["players"]
    assert hand.actions == before["actions"]
    assert hand.holecards == before["holecards"]
    assert hand.gametype == before["gametype"]
    assert hand.handText == before["handText"]
    assert hand.handid == before["handid"]
    assert hand.sitename == before["sitename"]


# -- the hero_cards visibility option (Codex P1: the anonymous hand must honor it) -------------------------------


def _rgba(image: QImage) -> Any:
    import numpy as np

    converted = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    arr = np.frombuffer(bytes(converted.constBits()), dtype=np.uint8)
    return arr.reshape(converted.height(), converted.bytesPerLine())[:, : converted.width() * 4].reshape(
        converted.height(), converted.width(), 4
    )


def hero_cards_rect(hand: Any, cutoff: Any, width: int, height: int) -> Any:
    """The hero seat's card rectangle, computed with the render's own public functions."""
    from fpdb_3_legacy.GuiReplayer import build_replay_layout, order_players_clockwise
    from fpdb_3_legacy.replay_render import frame_from_state

    spot = build_spot_hand(hand, cutoff)
    model = build_replay_model(spot, info="", open_streets=(cutoff.street,))
    frame = frame_from_state(spot, model.states[-2])
    players = order_players_clockwise(frame.players, spot.hero or None)
    layout = build_replay_layout(
        width,
        height,
        [player.name for player in players],
        spot.hero or None,
        spot.gametype.get("category", ""),
        timeline=False,
        reserved_bottom=0,
    )
    return layout.seats[spot.hero].cards_rect


def test_hero_cards_false_hides_the_hero_cards(config: Any) -> None:
    """ExportOptions(hero_cards=False) must hide the hero's cards like the text export does."""
    import numpy as np

    from fpdb_3_legacy.replay_share import ExportOptions, render_export

    hand, _model, cutoff = load_spot(config, HOLDEM, "TURN")
    hidden = ExportOptions(hero_cards=False)

    # text-export parity, at the view level: the hero's reveals disappear
    view_shown = prefix_view(hand, cutoff)
    view_hidden = prefix_view(hand, cutoff, hidden)
    hero_seat = next(seat.seat for seat in view_shown.seats if seat.alias == "Hero")
    shown_reveals = [r for s in view_shown.streets for r in s.reveals if r.seat == hero_seat]
    hidden_reveals = [r for s in view_hidden.streets for r in s.reveals if r.seat == hero_seat]
    assert shown_reveals and not hidden_reveals
    hero_cards = [card for reveal in shown_reveals for card in reveal.cards]
    text_shown = render_export(view_shown, "text")
    text_hidden = render_export(view_hidden, "text")
    assert all(card in text_shown for card in hero_cards)
    assert all(card not in text_hidden for card in hero_cards)

    # data level: the anonymous hand carries no hero card, only unknown sentinels
    spot = build_spot_hand(hand, cutoff, hidden)
    assert set(spot.join_holecards(spot.hero, asList=True)) <= {"0", "0x", "??"}
    strings: set[str] = set()
    _strings_of(vars(spot), strings)
    assert not [card for card in hero_cards if any(card in text for text in strings)]

    # pixel level: the renders differ, and the difference is exactly the hero card region
    shown = render_spot_png(hand, cutoff, SMALL)
    hidden_png = render_spot_png(hand, cutoff, SMALL, hidden)
    assert shown.png_bytes() != hidden_png.png_bytes()
    diff = (_rgba(shown.image) != _rgba(hidden_png.image)).any(axis=2)
    ys, xs = np.nonzero(diff)
    assert len(xs) > 0
    rect = hero_cards_rect(hand, cutoff, SMALL.logical_width, SMALL.logical_height)
    margin_x, margin_top = 12, 0.35 * rect.height() + 12  # card lift + antialiasing
    assert xs.min() >= rect.left() - margin_x and xs.max() <= rect.right() + margin_x
    assert ys.min() >= rect.top() - margin_top and ys.max() <= rect.bottom() + margin_x


def test_hero_cards_false_hides_stud_hero_cards(config: Any) -> None:
    """Stud: the hero's up cards hide too (text parity); opponents' up cards stay public."""
    from fpdb_3_legacy.replay_share import ExportOptions

    hand, _model, cutoff = load_spot(config, STUD8, "FIFTH")
    hidden = ExportOptions(hero_cards=False)
    spot = build_spot_hand(hand, cutoff, hidden)
    assert set(spot.join_holecards(spot.hero, asList=True)) <= {"0", "0x", "??"}
    villain = next(row[1] for row in spot.players if row[1] != spot.hero)
    villain_cards = spot.join_holecards(villain, asList=True)
    assert any(card not in {"0", "0x", "??"} for card in villain_cards)  # public up cards remain
    view_hidden = prefix_view(hand, cutoff, hidden)
    hero_seat = next(seat.seat for seat in view_hidden.seats if seat.alias == "Hero")
    assert not [r for s in view_hidden.streets for r in s.reveals if r.seat == hero_seat]
    shown = render_spot_png(hand, cutoff, SMALL)
    hidden_png = render_spot_png(hand, cutoff, SMALL, hidden)
    assert shown.png_bytes() != hidden_png.png_bytes()
