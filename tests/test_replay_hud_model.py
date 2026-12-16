"""The dynamic replay HUD's view model (#986): what a seat shows, and where.

Every check here reads a real hand through the Replayer's own timeline
(``GuiReplayer._build_replay_model``) and the frame contexts of #984, so the
panel is stated against the contract it consumes rather than against a
dictionary a test wrote. The statistics are stand-ins: a
:class:`~fpdb_3_legacy.hud_point_in_time.PointInTimeStats` built here says what
the provider would have said, which is what the panel has to render.

Three things are checked deliberately, because they are the ones a panel can get
wrong without failing visibly:

* a seat only ever shows *its own* numbers -- never the actor's spot, never the
  player who sat there in the hand before; a waiting seat shows the street's
  panel, named from what the whole table knows;
* a state is explicit: loading, no sample, unsupported and error are four
  different words, and an unknown statistic prints the HUD's unavailable mark;
* a block never covers what it describes: the felt, the board, the pot, the
  cards, or another seat.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.hud_presentation import PANEL_TITLES, SAMPLE_HIGH, SAMPLE_LOW, UNAVAILABLE_TEXT, panel_title
from fpdb_3_legacy.replay_context import (
    PHASE_PRE_ACTION,
    SEAT_FOLDED,
    ReplayContext,
    ReplayContexts,
)
from fpdb_3_legacy.replay_hud_model import (
    CORE_STATS,
    HUD_BLOCK_MAX_ROWS,
    HUD_ERROR,
    HUD_LOADING,
    HUD_NO_SAMPLE,
    HUD_READY,
    HUD_REFUSED,
    HUD_STAT_ALIASES,
    HUD_UNSUPPORTED,
    BlockSize,
    HudRect,
    Placement,
    SeatReadout,
    SeatSlot,
    build_hud_view,
    format_reading,
    place_blocks,
    sample_tone,
    street_context,
    street_title,
)
from fpdb_3_legacy.replay_stat_inventory import (
    FACTS_CONTEXT,
    FACTS_MANUAL,
    MANUAL_ENTRIES,
    MANUAL_STATS,
    MISSING,
    UNSUPPORTED,
)
from tests.helpers import analytics_golden as golden
from tests.helpers.replay_hud import profile, reading, stats_for

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "hands" / "pokerstars"


# -- the hand, through the replayer's own code ------------------------------------------------------


def _parse(config: Any, path: Path) -> list[Any]:
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    hands = PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()
    for hand in hands:
        hand.stats.getStats(hand)
    return hands


def replay_model(hand: Any) -> Any:
    """The Replayer's timeline for ``hand``, built by the Replayer's own code (no widget)."""
    from fpdb_3_legacy.GuiReplayer import GuiReplayer

    replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
    replayer._format_hand_info = lambda _hand: ""
    return GuiReplayer._build_replay_model(replayer, hand)


def contexts_of(hand: Any) -> ReplayContexts:
    model = replay_model(hand)
    return ReplayContexts(hand, model.states, model.steps, table_size=6)


@pytest.fixture(scope="module")
def config(tmp_path_factory) -> Any:
    return golden.build_config(tmp_path_factory.mktemp("replay-hud-model"))


@pytest.fixture(scope="module")
def six_max(config) -> Any:
    return _parse(config, FIXTURES / "holdem" / "cash_nl_6max.txt")[0]


@pytest.fixture(scope="module")
def six_max_contexts(six_max) -> ReplayContexts:
    return contexts_of(six_max)


@pytest.fixture(scope="module")
def three_way(config) -> Any:
    return _parse(config, FIXTURES / "holdem" / "cash_nl_3way_allin.txt")[0]


def pre_action(contexts: ReplayContexts) -> list[ReplayContext]:
    """Every frame the contract calls a decision: the frames a panel is about."""
    return [context for context in contexts.all() if context.phase == PHASE_PRE_ACTION]


# ---------------------------------------------------------------------------------------------------
# The profile: the HUD's names, mapped to what a population can answer.
# ---------------------------------------------------------------------------------------------------


class TestTheProfile:
    """The selector offers stat sets; a stat set's cells are HUD names."""

    def test_the_hud_names_a_population_can_answer_are_mapped(self) -> None:
        resolved = profile(names=("n", "vpip", "pfr", "three_B", "f_3bet", "cb1", "f_cb1", "saw_f", "wtsd", "wmsd"))

        assert [stat.name for stat in resolved.core] == [
            "hands",
            "vpip",
            "pfr",
            "three_bet",
            "fold_to_three_bet",
            "cbet_flop",
            "fold_to_cbet_flop",
            "saw_flop",
            "wtsd",
            "won_at_showdown",
        ]
        assert not resolved.unsupported
        assert set(HUD_STAT_ALIASES.values()) <= set(MANUAL_STATS)

    def test_a_stat_no_population_answers_is_kept_with_its_reason(self) -> None:
        resolved = profile(names=("vpip", "ffreq1", "totally_unknown"))

        assert [stat.name for stat in resolved.core] == ["vpip"]
        assert [name for name, _reason in resolved.unsupported] == ["ffreq1", "totally_unknown"]
        assert all(reason for _name, reason in resolved.unsupported)

    def test_a_profile_with_no_number_of_its_own_falls_back_to_the_core_set(self) -> None:
        resolved = profile(names=("ffreq1",))

        assert [stat.name for stat in resolved.core] == list(CORE_STATS)
        assert resolved.unsupported

    def test_an_analytics_definition_is_read_as_a_contextual_stat(self) -> None:
        from fpdb_3_legacy.replay_stat_inventory import inventory

        contextual = [entry for entry in inventory() if entry.family == FACTS_CONTEXT]
        assert contextual, "the shipped registry has no contextual definition to check"
        resolved = profile(names=(contextual[0].name,))

        assert [stat.name for stat in resolved.contextual] == [contextual[0].name]
        assert resolved.contextual[0].contextual

    def test_a_manual_stat_keeps_its_inventory_label_and_family(self) -> None:
        resolved = profile(names=("vpip",))

        assert resolved.core[0].label == MANUAL_ENTRIES["vpip"].label
        assert resolved.core[0].family == FACTS_MANUAL


# ---------------------------------------------------------------------------------------------------
# The frame: the actor's spot, the others' core, and no borrowing.
# ---------------------------------------------------------------------------------------------------


class TestTheFrame:
    """One frame, one panel: the actor's spot is the actor's alone."""

    def test_only_the_actor_gets_the_contextual_block(self, six_max_contexts: ReplayContexts) -> None:
        context = next(entry for entry in pre_action(six_max_contexts) if entry.hud is not None)
        actor = context.actor
        assert actor is not None
        readouts = {
            seat.name: SeatReadout(
                core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)}),
                contextual=stats_for(seat.name, {"vpip": reading("vpip", 9000, 40)}, context=(("street", "flop"),)),
            )
            for seat in context.seats
        }
        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts, panel_id="srp_cbet_ip")

        acting = view.seat(actor)
        assert acting is not None
        assert acting.acting and acting.block.title == panel_title("srp_cbet_ip")
        for seat in view.seats:
            if seat.player == actor:
                continue
            assert seat.block.title != panel_title("srp_cbet_ip")
            assert seat.block.role != acting.block.role

    def test_a_folded_seat_never_inherits_the_actors_context(self, six_max_contexts: ReplayContexts) -> None:
        context = next(
            entry
            for entry in pre_action(six_max_contexts)
            if entry.hud is not None and any(seat.status == SEAT_FOLDED for seat in entry.seats)
        )
        readouts = {seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)})) for seat in context.seats}
        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts, panel_id="core")

        folded = [seat for seat in view.seats if seat.status == SEAT_FOLDED]
        assert folded
        for seat in folded:
            assert seat.block.cells == ()
            assert seat.state == HUD_UNSUPPORTED
            assert seat.block.title != panel_title("core")

    def test_every_waiting_seat_shows_the_street_panel_over_its_own_numbers(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        """The street's panel is for the whole table; the actor keeps its precise spot (#986)."""
        context = next(
            entry
            for entry in pre_action(six_max_contexts)
            if entry.hud is not None and any(seat.status == SEAT_FOLDED for seat in entry.seats)
        )
        readouts = {
            seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 1000 + index * 100, 100)}))
            for index, seat in enumerate(context.seats)
        }
        view = build_hud_view(
            context,
            profile=profile(names=("vpip",)),
            readouts=readouts,
            panel_id="srp_cbet_ip",
            street_panel_id="fourbet_pot",
        )

        waiting = [seat for seat in view.seats if not seat.acting and seat.status != SEAT_FOLDED]
        assert waiting, "the frame has no waiting seat to check"
        for seat in waiting:
            assert seat.block.title == panel_title("fourbet_pot")
            assert [cell.name for cell in seat.block.cells] == ["vpip"]
        assert len({seat.block.cells[0].text for seat in waiting}) == len(waiting), "a seat shows another's numbers"
        acting = view.seat(context.actor or "")
        assert acting is not None and acting.block.title == panel_title("srp_cbet_ip")
        for seat in view.seats:
            if seat.status == SEAT_FOLDED:
                assert seat.block.cells == () and not seat.block.drawn

    def test_with_no_street_rule_the_waiting_seats_name_the_street(self, six_max_contexts: ReplayContexts) -> None:
        for context in pre_action(six_max_contexts):
            view = build_hud_view(context, profile=profile(names=("vpip",)), readouts={})
            expected = street_title(context.street)
            assert expected, f"street {context.street!r} has no name"
            for seat in view.seats:
                if not seat.acting and seat.status != SEAT_FOLDED:
                    assert seat.block.title == expected

    def test_a_frame_between_streets_still_names_its_street(self, six_max_contexts: ReplayContexts) -> None:
        frames = [entry for entry in six_max_contexts.all() if entry.phase != PHASE_PRE_ACTION]
        assert frames
        for context in frames:
            view = build_hud_view(context, profile=profile(names=("vpip",)), readouts={})
            title = street_title(context.street) or "Core"
            for seat in view.seats:
                if seat.status != SEAT_FOLDED:
                    assert seat.block.title == title

    def test_the_street_context_keeps_what_the_table_knows_and_nothing_of_the_actor(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        context = next(
            entry for entry in pre_action(six_max_contexts) if entry.hud is not None and entry.hud.position
        )
        spot = context.hud
        assert spot is not None
        table = street_context(context)

        assert table is not None
        assert (table.street, table.pot_type, table.players_in_hand) == (spot.street, spot.pot_type, spot.players_in_hand)
        assert table.position == "" and table.in_position is None
        assert not table.is_preflop_aggressor and not table.is_aggressor

    def test_a_frame_with_no_decision_has_no_street_context(self, six_max_contexts: ReplayContexts) -> None:
        context = next(entry for entry in six_max_contexts.all() if entry.hud is None)
        assert street_context(context) is None
        assert street_context(None) is None

    def test_each_seat_shows_its_own_numbers(self, six_max_contexts: ReplayContexts) -> None:
        context = next(entry for entry in pre_action(six_max_contexts) if entry.hud is not None)
        readouts = {}
        for index, seat in enumerate(context.seats):
            readouts[seat.name] = SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 1000 + index * 100, 100)}))
        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts)

        values = {
            seat.player: next((cell.text for cell in seat.block.cells if cell.name == "vpip"), "")
            for seat in view.seats
        }
        shown = {player: text for player, text in values.items() if text}
        assert len(shown) >= 3
        assert len(set(shown.values())) == len(shown), "two seats show the same value: the reads leaked"

    def test_the_actor_with_no_describable_decision_shows_its_core_block(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        context = next(
            entry
            for entry in six_max_contexts.all()
            if entry.phase == PHASE_PRE_ACTION and entry.hud is None and entry.next_action is not None
        )
        readouts = {seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)})) for seat in context.seats}
        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts)

        acting = view.seat(context.next_action.actor) if context.next_action else None
        assert acting is not None
        assert acting.acting
        assert acting.block.role != "contextual"
        assert view.panel_id == ""

    def test_a_frame_that_waits_for_no_decision_says_so(self, six_max_contexts: ReplayContexts) -> None:
        context = next(entry for entry in six_max_contexts.all() if entry.phase != PHASE_PRE_ACTION)
        view = build_hud_view(context, profile=profile())

        assert view.seats
        assert view.notes
        assert all(seat.block.role != "contextual" for seat in view.seats)


# ---------------------------------------------------------------------------------------------------
# The states: loading, no sample, unsupported, error -- four words, four meanings.
# ---------------------------------------------------------------------------------------------------


class TestTheStates:
    """A number that is not there is never a zero, and never silence."""

    def test_no_readout_yet_is_loading(self, six_max_contexts: ReplayContexts) -> None:
        context = pre_action(six_max_contexts)[0]
        view = build_hud_view(context, profile=profile(names=("vpip",)), state=HUD_READY)

        assert all(seat.state == HUD_LOADING for seat in view.seats)
        assert all(cell.text == UNAVAILABLE_TEXT for seat in view.seats for cell in seat.block.cells)

    def test_a_population_with_no_hand_is_no_sample(self, six_max_contexts: ReplayContexts) -> None:
        context = pre_action(six_max_contexts)[0]
        empty = stats_for(
            context.seats[0].name,
            {"vpip": reading("vpip", None, None, availability=MISSING)},
            hands=0,
            decisions=0,
        )
        readouts = {seat.name: SeatReadout(core=replace(empty, spec=replace(empty.spec, player=seat.name))) for seat in context.seats}
        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts)

        assert view.state == HUD_NO_SAMPLE
        assert all(seat.state == HUD_NO_SAMPLE for seat in view.seats)

    def test_a_stat_nothing_computes_is_unsupported_and_says_why(self, six_max_contexts: ReplayContexts) -> None:
        context = pre_action(six_max_contexts)[0]
        unsupported = stats_for(
            context.seats[0].name,
            {"vpip": reading("vpip", None, None, availability=UNSUPPORTED)},
        )
        readouts = {seat.name: SeatReadout(core=unsupported) for seat in context.seats}
        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts)

        assert view.state == HUD_UNSUPPORTED
        cells = [cell for seat in view.seats for cell in seat.block.cells]
        assert cells and all(cell.text == UNAVAILABLE_TEXT for cell in cells)
        assert all(cell.availability == UNSUPPORTED for cell in cells)

    def test_a_failed_read_is_an_error_and_is_not_painted_as_loading(self, six_max_contexts: ReplayContexts) -> None:
        context = pre_action(six_max_contexts)[0]
        view = build_hud_view(
            context,
            profile=profile(names=("vpip",)),
            state=HUD_ERROR,
            reason="the database went away",
        )

        assert view.state == HUD_ERROR
        assert "the database went away" in view.status_line()
        assert not view.visible

    def test_a_session_in_progress_keeps_the_panel_shut(self, six_max_contexts: ReplayContexts) -> None:
        context = pre_action(six_max_contexts)[0]
        view = build_hud_view(
            context,
            profile=profile(),
            state=HUD_REFUSED,
            reason="a session is in progress",
        )

        assert view.state == HUD_REFUSED
        assert view.status_line().endswith(view.header.label)
        assert "a session is in progress" in view.status_line()
        assert not view.visible

    def test_a_profile_with_no_contextual_stat_shows_the_panel_over_the_core_numbers(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        """The spot is still named, and the actor's own numbers fill it -- not a lone dash (#986)."""
        context = next(entry for entry in pre_action(six_max_contexts) if entry.hud is not None)
        assert context.actor is not None
        readouts = {seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)})) for seat in context.seats}
        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts, panel_id="srp_cbet_ip")

        acting = view.seat(context.actor)
        assert acting is not None
        assert acting.state == HUD_READY
        assert acting.block.title == panel_title("srp_cbet_ip")
        assert [cell.name for cell in acting.block.cells] == ["vpip"]
        assert acting.block.cells[0].text != UNAVAILABLE_TEXT
        assert all(cell.label != "Context" for cell in acting.block.cells)


# ---------------------------------------------------------------------------------------------------
# What the reader is told: the cutoff, the population, the profile, the caveat.
# ---------------------------------------------------------------------------------------------------


class TestTheHeader:
    """The panel always says what its numbers are, in one line."""

    def test_the_line_names_the_cutoff_the_profile_the_sample_and_the_caveat(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        context = pre_action(six_max_contexts)[0]
        readouts = {seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)}, hands=77)) for seat in context.seats}
        view = build_hud_view(context, profile=profile("holdem_cg_expert", ("vpip",)), readouts=readouts)

        line = view.status_line()
        assert view.header.cutoff is not None
        assert view.header.cutoff_text in line
        assert "holdem_cg_expert" in line
        assert "n=77" in line
        assert view.header.label in line
        assert "before" in view.header.population.lower()
        assert view.sample == 77

    def test_the_rate_prints_through_the_analytics_display_and_cents_with_the_currency(self) -> None:
        assert format_reading(reading("vpip", 2450, 100)) == "24.5%"
        assert format_reading(reading("hands", 6, 6)) == "6"
        assert format_reading(reading("profit", 1234, 6)).startswith("$")
        assert format_reading(reading("vpip", None, None, availability=MISSING)) == UNAVAILABLE_TEXT

    @pytest.mark.parametrize(
        ("sample", "tone"),
        [(None, ""), (SAMPLE_LOW - 1, "low"), (SAMPLE_LOW, "mid"), (SAMPLE_HIGH + 1, "high")],
    )
    def test_the_sample_band_follows_the_hud_thresholds(self, sample: int | None, tone: str) -> None:
        assert sample_tone(sample) == tone

    def test_every_panel_title_the_rules_can_name_has_a_readable_label(self) -> None:
        assert all(label and label != key for key, label in PANEL_TITLES.items())


# ---------------------------------------------------------------------------------------------------
# What a block draws: a few numbers beside the seat, every state said in words.
# ---------------------------------------------------------------------------------------------------


class TestWhatABlockDraws:
    """A block beside a seat is an anchor, not a table; it never goes silent."""

    def test_a_block_beside_the_seat_shows_a_few_statistics_and_the_sample(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        context = pre_action(six_max_contexts)[0]
        names = ("n", "vpip", "pfr", "three_B", "f_3bet", "cb1", "f_cb1", "wtsd")
        resolved = profile(names=names)
        readouts = {
            seat.name: SeatReadout(
                core=stats_for(
                    seat.name,
                    {"vpip": reading("vpip", 2400, 100), "hands": reading("hands", 120, 120)},
                )
            )
            for seat in context.seats
        }

        view = build_hud_view(context, profile=resolved, readouts=readouts)

        seat = view.seat(context.seats[0].name)
        assert seat is not None
        # The profile names more cells than a block shows; the inspector keeps them all.
        assert len(seat.block.cells) > HUD_BLOCK_MAX_ROWS
        drawn = seat.block.rows(compact=False)
        assert drawn[:HUD_BLOCK_MAX_ROWS] == seat.block.cells[:HUD_BLOCK_MAX_ROWS]
        assert len(drawn) == HUD_BLOCK_MAX_ROWS + len(seat.block.compact_cells)

    def test_a_seat_with_no_number_still_draws_what_it_could_not_read(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        context = pre_action(six_max_contexts)[0]
        readouts = {
            seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)}))
            for seat in context.seats
        }
        silent = context.seats[0].name
        readouts[silent] = SeatReadout(
            core=stats_for(silent, {"vpip": reading("vpip", None, None, availability=UNSUPPORTED)})
        )

        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts)

        seat = view.seat(silent)
        assert seat is not None
        assert seat.state == HUD_UNSUPPORTED
        # Not silence: the block is drawn, with the HUD's own unavailable mark.
        assert seat.block.drawn
        assert [cell.text for cell in seat.block.cells] == [UNAVAILABLE_TEXT]

    def test_a_folded_seat_draws_no_block_of_its_own(self, six_max_contexts: ReplayContexts) -> None:
        context = next(
            (entry for entry in six_max_contexts.all() if any(seat.status == SEAT_FOLDED for seat in entry.seats)),
            None,
        )
        assert context is not None, "the fixture hand never folds a seat"
        folded = next(seat for seat in context.seats if seat.status == SEAT_FOLDED)
        readouts = {
            seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)}))
            for seat in context.seats
        }

        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts)

        seat = view.seat(folded.name)
        assert seat is not None
        assert not seat.block.drawn
        assert seat.block.cells == ()
        assert "Folded" in seat.block.title

    def test_a_panel_with_no_sample_leaves_the_table_clear(
        self, six_max_contexts: ReplayContexts
    ) -> None:
        context = pre_action(six_max_contexts)[0]
        empty = stats_for(
            context.seats[0].name,
            {"vpip": reading("vpip", None, None, availability=MISSING)},
            hands=0,
            decisions=0,
        )
        readouts = {
            seat.name: SeatReadout(core=replace(empty, spec=replace(empty.spec, player=seat.name)))
            for seat in context.seats
        }

        view = build_hud_view(context, profile=profile(names=("vpip",)), readouts=readouts)

        assert view.state == HUD_NO_SAMPLE
        assert not view.visible
        # The seats still know what they could not be told: only the canvas is quiet.
        assert all(seat.block.drawn for seat in view.seats)


# ---------------------------------------------------------------------------------------------------
# Placement: the blocks keep clear of what they describe.
# ---------------------------------------------------------------------------------------------------


def seat_slot(index: int, count: int, *, width: float = 1440, height: float = 900) -> SeatSlot:
    """A seat around an ellipse, as the replayer's layout puts them."""
    from math import cos, pi, sin

    angle = pi / 2 + 2 * pi * index / count
    center_x = width / 2 + cos(angle) * width * 0.3
    center_y = height / 2 + sin(angle) * height * 0.3
    panel = HudRect(center_x - 92, center_y + 24, 184, 50)
    cards = HudRect(center_x - 70, center_y - 90, 140, 90)
    return SeatSlot(
        player=f"P{index + 1}",
        panel=panel,
        cards=cards,
        below_table_centre=center_y > height / 2,
        right_of_table_centre=center_x > width / 2,
    )


def obstacles_of(width: float = 1440, height: float = 900) -> tuple[HudRect, ...]:
    """The felt, the board and the pot, as ``layout_obstacles`` reports them."""
    return (
        HudRect(width * 0.14, height * 0.28, width * 0.72, height * 0.44),
        HudRect(width / 2 - 180, height * 0.44, 360, 90),
        HudRect(width / 2 - 80, height * 0.56, 160, 28),
    )


class TestThePlacement:
    """Responsive, collision-aware, and honest about what fits nowhere."""

    def test_a_six_max_table_places_every_block_clear_of_everything(self) -> None:
        slots = [seat_slot(index, 6) for index in range(6)]
        sizes = {slot.player: BlockSize(120, 74, 22) for slot in slots}
        canvas = HudRect(0, 0, 1440, 900)
        obstacles = obstacles_of()

        placement = place_blocks(slots, sizes, canvas=canvas, obstacles=obstacles, reserved_top=92)

        assert len(placement.blocks) == 6
        assert not placement.in_inspector
        for block in placement.blocks:
            assert block.rect.x >= 6 and block.rect.right <= canvas.width - 6
            assert block.rect.y >= 92 and block.rect.bottom <= canvas.height - 6
            for obstacle in obstacles:
                assert not block.rect.intersects(obstacle.inflated(1))
            for slot in slots:
                for taken in slot.obstacles:
                    assert not block.rect.intersects(taken.inflated(1))

    def test_blocks_never_overlap_each_other(self) -> None:
        slots = [seat_slot(index, 6) for index in range(6)]
        sizes = {slot.player: BlockSize(120, 74, 22) for slot in slots}

        placement = place_blocks(slots, sizes, canvas=HudRect(0, 0, 1440, 900), obstacles=obstacles_of(), reserved_top=92)

        rects = [block.rect for block in placement.blocks]
        for index, rect in enumerate(rects):
            for other in rects[index + 1 :]:
                assert not rect.intersects(other)

    def test_a_crowded_nine_max_table_degrades_instead_of_covering_the_cards(self) -> None:
        slots = [seat_slot(index, 9, width=1280, height=720) for index in range(9)]
        sizes = {slot.player: BlockSize(150, 90, 24) for slot in slots}

        placement = place_blocks(
            slots, sizes, canvas=HudRect(0, 0, 1280, 720), obstacles=obstacles_of(1280, 720), reserved_top=92
        )

        # Either the panel is in the inspector whole, or every block it kept is
        # clear of the seats; a mosaic of half-covered blocks is not an option.
        if placement.inspector_only:
            assert not placement.blocks
            assert len(placement.in_inspector) == 9
        for block in placement.blocks:
            for slot in slots:
                for taken in slot.obstacles:
                    assert not block.rect.intersects(taken.inflated(1))

    def test_a_frame_with_no_room_is_reported_rather_than_drawn_elsewhere(self) -> None:
        slots = [seat_slot(index, 6) for index in range(6)]
        sizes = {slot.player: BlockSize(400, 300, 40) for slot in slots}

        placement = place_blocks(
            slots, sizes, canvas=HudRect(0, 0, 400, 300), obstacles=obstacles_of(), reserved_top=92
        )

        assert placement.inspector_only
        assert len(placement.in_inspector) == 6
        assert placement.compact_count == 0

    def test_the_compact_form_is_used_before_a_seat_gives_up(self) -> None:
        slots = [seat_slot(0, 3, width=900, height=620)]
        sizes = {slots[0].player: BlockSize(200, 200, 20)}

        placement = place_blocks(
            slots, sizes, canvas=HudRect(0, 0, 900, 620), obstacles=obstacles_of(900, 620), reserved_top=92
        )

        assert len(placement.blocks) == 1
        assert placement.blocks[0].compact
        assert placement.blocks[0].rect.height == 20

    def test_a_block_sits_beside_its_own_seat_and_never_on_it(self) -> None:
        for count, width, height in ((6, 1440, 900), (9, 1280, 720)):
            slots = [seat_slot(index, count, width=width, height=height) for index in range(count)]
            sizes = {slot.player: BlockSize(96, 82, 17) for slot in slots}

            placement = place_blocks(
                slots,
                sizes,
                canvas=HudRect(0, 0, width, height),
                obstacles=obstacles_of(width, height),
                reserved_top=92,
            )

            assert placement.blocks, "no block was placed at all"
            for block in placement.blocks:
                slot = next(entry for entry in slots if entry.player == block.player)
                assert not block.rect.intersects(slot.panel)
                assert not block.rect.intersects(slot.cards)

    def test_the_placement_is_the_same_every_time(self) -> None:
        slots = [seat_slot(index, 6) for index in range(6)]
        sizes = {slot.player: BlockSize(120, 74, 22) for slot in slots}

        first = place_blocks(slots, sizes, canvas=HudRect(0, 0, 1440, 900), obstacles=obstacles_of(), reserved_top=92)
        again = place_blocks(slots, sizes, canvas=HudRect(0, 0, 1440, 900), obstacles=obstacles_of(), reserved_top=92)

        assert [block.rect for block in first.blocks] == [block.rect for block in again.blocks]


class TestTheStickyPlacement:
    """A block keeps its place while it still fits there (#986)."""

    @staticmethod
    def _place(slots, sizes, *, previous=None, extra=()):
        return place_blocks(
            slots,
            sizes,
            canvas=HudRect(0, 0, 1440, 900),
            obstacles=(*obstacles_of(), *extra),
            reserved_top=92,
            previous=previous,
        )

    def test_an_unchanged_block_stays_where_it_was_even_off_its_first_choice(self) -> None:
        slots = [seat_slot(index, 6) for index in range(6)]
        sizes = {slot.player: BlockSize(120, 74, 22) for slot in slots}
        fresh = self._place(slots, sizes)
        moved = fresh.blocks[0]
        # Pretend the block had to go elsewhere last frame: the far side of its seat.
        slot = slots[0]
        far = HudRect(
            slot.panel.right + 6 if slot.right_of_table_centre else slot.panel.x - 6 - 120,
            slot.panel.center_y - 37,
            120,
            74,
        )
        previous = Placement(blocks=(replace(moved, rect=far, anchor=3), *fresh.blocks[1:]))

        again = self._place(slots, sizes, previous=previous)

        kept = again.block_for(moved.player)
        assert kept is not None and kept.anchor == 3
        assert kept.rect == far
        for block in fresh.blocks[1:]:
            assert again.block_for(block.player) == block

    def test_a_block_moves_only_when_its_place_is_covered(self) -> None:
        slots = [seat_slot(index, 6) for index in range(6)]
        sizes = {slot.player: BlockSize(120, 74, 22) for slot in slots}
        before = self._place(slots, sizes)
        target = before.blocks[0]
        pill = HudRect(target.rect.center_x - 20, target.rect.center_y - 8, 40, 16)

        after = self._place(slots, sizes, previous=before, extra=(pill,))

        moved = after.block_for(target.player)
        assert moved is None or moved.rect != target.rect
        assert moved is None or not moved.rect.intersects(pill)
        for block in before.blocks[1:]:
            again = after.block_for(block.player)
            if again is not None and not block.rect.inflated(3).intersects(pill.inflated(3)):
                assert again.rect == block.rect, f"{block.player} moved though nothing covered it"

    def test_a_remembered_place_is_not_taken_by_a_seat_placed_earlier(self) -> None:
        # Two seats facing each other across a narrow gap: both want the room between them.
        early = SeatSlot(player="A", panel=HudRect(100, 400, 184, 50), cards=HudRect(120, 310, 140, 90))
        late = SeatSlot(
            player="B",
            panel=HudRect(520, 400, 184, 50),
            cards=HudRect(540, 310, 140, 90),
            right_of_table_centre=True,
        )
        sizes = {"A": BlockSize(150, 74, 22), "B": BlockSize(150, 74, 22)}
        canvas = HudRect(0, 0, 1000, 800)
        fresh = place_blocks([early, late], sizes, canvas=canvas)
        assert fresh.block_for("A").anchor == 0 and fresh.block_for("B").anchor != 0, "the seats do not compete"

        # Last frame only B was drawn, so it took the room between them.
        alone = place_blocks([early, late], {"B": sizes["B"]}, canvas=canvas)
        remembered = alone.block_for("B")
        assert remembered is not None and remembered.anchor == 0

        again = place_blocks([early, late], sizes, canvas=canvas, previous=alone)

        assert again.block_for("B") == remembered
        moved = again.block_for("A")
        assert moved is not None and moved.anchor != 0
        assert not moved.rect.intersects(remembered.rect)

    def test_a_grown_block_keeps_its_side_of_the_seat(self) -> None:
        slots = [seat_slot(index, 6) for index in range(6)]
        sizes = {slot.player: BlockSize(120, 60, 22) for slot in slots}
        before = self._place(slots, sizes)
        grown = {**sizes, before.blocks[0].player: BlockSize(130, 74, 22)}

        after = self._place(slots, grown, previous=before)

        block = after.block_for(before.blocks[0].player)
        assert block is not None
        assert block.anchor == before.blocks[0].anchor


# ---------------------------------------------------------------------------------------------------
# Across a hand: the panel follows the street, and forgets the hand before.
# ---------------------------------------------------------------------------------------------------


class TestAcrossTheHand:
    """Stepping through a hand moves the spot, never the numbers to another seat."""

    def test_the_actor_and_the_panel_title_move_with_the_street(self, six_max_contexts: ReplayContexts) -> None:
        frames = [entry for entry in pre_action(six_max_contexts) if entry.hud is not None]
        assert frames, "the fixture hand has no pre-action frame to check"
        profiles = profile(names=("vpip",))
        actors = []
        streets = []
        for context in frames:
            readouts = {
                seat.name: SeatReadout(core=stats_for(seat.name, {"vpip": reading("vpip", 2400, 100)}))
                for seat in context.seats
            }
            view = build_hud_view(context, profile=profiles, readouts=readouts)
            actor = view.seat(context.actor) if context.actor else None
            assert actor is not None
            actors.append(context.actor)
            streets.append(context.street)

        assert len(set(actors)) > 1, "one actor for the whole hand: the frames were all the same"
        assert any(street != streets[0] for street in streets[1:])

    def test_a_hand_never_shows_a_player_of_the_hand_before(
        self, six_max_contexts: ReplayContexts, three_way: Any
    ) -> None:
        first = pre_action(six_max_contexts)[0]
        second_contexts = contexts_of(three_way)
        second = pre_action(second_contexts)[0]
        names = {seat.name for seat in second.seats}

        view = build_hud_view(second, profile=profile(names=("vpip",)), readouts={})

        assert {seat.player for seat in view.seats} == names
        assert view.frame_index == second.frame_index
        assert {seat.name for seat in first.seats} != names, "the two fixtures have the same table"


class TestTheStreetRules:
    """Only a rule on table facts can name the street's panel (#986)."""

    def test_a_rule_on_table_fields_names_the_street(self) -> None:
        from fpdb_3_legacy.hud_situation import PanelRule
        from fpdb_3_legacy.replay_hud_model import is_table_rule

        assert is_table_rule(PanelRule(panel="fourbet_pot", when={"pot_type": "four_bet_plus"}))
        assert is_table_rule(PanelRule(panel="core"))

    def test_a_rule_on_the_seats_own_situation_does_not(self) -> None:
        from fpdb_3_legacy.hud_situation import PanelRule
        from fpdb_3_legacy.replay_hud_model import is_table_rule

        assert not is_table_rule(
            PanelRule(panel="srp_face_cbet_oop", when={"street": "flop", "is_preflop_aggressor": False})
        )
        assert not is_table_rule(PanelRule(panel="probe", when={"street": "turn", "to_call": [None, 0]}))
