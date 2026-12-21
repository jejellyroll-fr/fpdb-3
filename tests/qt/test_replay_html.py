"""End-to-end offline HTML replay renders (#1120).

These tests pin the acceptance criteria against real hands: every decision
frame up to the selected one becomes a page with a real PNG and an allowlisted
caption, nothing past the selected decision reaches the document, synthetic
private identifiers leave the export byte-identical, the hero-card option and
the resolved hero are honored like the text export, the size ceiling refuses
with its alternatives, a frame that waits for no action refuses, the save is
atomic, and the export time and size are measured on a short and a long hand.
"""

# pylint: disable=protected-access,redefined-outer-name  # pytest fixtures and preparation hooks

from __future__ import annotations

import base64
import re
from pathlib import Path
from typing import Any

import pytest

from fpdb_3_legacy.replay_context import ReplayContexts
from fpdb_3_legacy.replay_html import HtmlOptions, HtmlRefused, render_spot_html
from fpdb_3_legacy.replay_render import RenderCancelled
from tests.helpers import analytics_golden as golden
from tests.qt.test_replay_png import HOLDEM, TOURNEY, cutoff_at, parse, rename_in_place, replay_model

pytestmark = [
    pytest.mark.qt,
    pytest.mark.usefixtures("qapp"),
]  # qapp via pytest-qt; declared here so no test carries an unused parameter

SMALL = HtmlOptions(logical_width=320, logical_height=200)


@pytest.fixture(scope="module")
def config(tmp_path_factory: Any) -> Any:
    return golden.build_config(tmp_path_factory.mktemp("replay-html"))


def test_every_decision_frame_up_to_the_selected_one_becomes_a_page(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")
    document = render_spot_html(hand, cutoff.frame_index, SMALL, model=model)

    contexts = ReplayContexts(hand, model.states, model.steps)
    expected = sum(
        1 for context in contexts.all() if context.next_action is not None and context.frame_index <= cutoff.frame_index
    )
    assert document.page_count == expected
    assert document.html.count('<section class="frame"') == expected
    assert document.html.count("data:image/png;base64,") == expected
    for payload in re.findall(r"data:image/png;base64,([A-Za-z0-9+/=]+)", document.html):
        assert base64.b64decode(payload).startswith(b"\x89PNG")  # every embedded image is a real PNG
    assert document.filename == "replay-nl-holdem.html"  # neutral: public game facts only
    assert document.byte_count == len(document.html.encode("utf-8"))
    assert document.image_bytes > 0  # the decoded image memory the export held
    assert document.elapsed_ms > 0


def test_default_export_embeds_the_full_resolution_share_png(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")
    document = render_spot_html(hand, cutoff.frame_index, model=model)

    payload = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", document.html)
    assert payload is not None
    png = base64.b64decode(payload.group(1))
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert int.from_bytes(png[16:20], "big") == 1280
    assert int.from_bytes(png[20:24], "big") == 800
    assert document.byte_count <= HtmlOptions().max_bytes


def test_default_full_hand_export_fits_the_size_ceiling(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = ReplayContexts(hand, model.states, model.steps)
    last_decision = next(context.frame_index for context in reversed(contexts.all()) if context.next_action is not None)

    document = render_spot_html(hand, last_decision, model=model)

    assert document.page_count >= 5
    assert document.byte_count <= HtmlOptions().max_bytes


def test_nothing_past_the_selected_decision_reaches_the_document(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")  # the hand continues to turn and river
    document = render_spot_html(hand, cutoff.frame_index, SMALL, model=model)
    assert "Turn" not in document.html
    assert "River" not in document.html
    assert "shows" not in document.html
    assert "wins" not in document.html  # no ending data rides along


def test_private_sentinels_leave_the_export_byte_identical(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")
    original = render_spot_html(hand, cutoff.frame_index, SMALL, model=model)

    clone = parse(config, HOLDEM, derive_stats=False)  # fresh parse: rename before stats are derived
    sentinels = rename_in_place(clone)
    clone.stats.getStats(clone)
    clone_model = replay_model(clone)
    clone_cutoff = cutoff_at(clone, clone_model, "FLOP")
    renamed = render_spot_html(clone, clone_cutoff.frame_index, SMALL, model=clone_model)

    assert cutoff.seat == clone_cutoff.seat  # same decision, different private names
    assert renamed.html == original.html  # no private field reaches the document
    assert renamed.filename == original.filename
    assert not [s for s in sentinels if s in renamed.html]


def test_the_hero_card_option_hides_the_hole_cards_like_the_text_export(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")
    shown = render_spot_html(hand, cutoff.frame_index, SMALL, model=model)
    hidden = render_spot_html(
        hand, cutoff.frame_index, HtmlOptions(logical_width=320, logical_height=200, hero_cards=False), model=model
    )
    assert "Hero [" in shown.html
    assert "Hero [" not in hidden.html
    assert "Hero:" in hidden.html  # the seat label does not depend on the card option


def test_the_resolved_hero_is_honored_without_mutating_the_hand(config: Any) -> None:
    hand = parse(config, HOLDEM)
    hero_name = str(hand.hero)  # the hero the Replayer would resolve from the configuration
    hand.hero = ""  # a legacy hand records no hero
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")
    document = render_spot_html(hand, cutoff.frame_index, SMALL, hero=hero_name, model=model)
    assert "Hero:" in document.html
    assert "Hero [" in document.html  # their hole cards ride along with the option on
    assert hand.hero == ""  # the original hand is only read, never mutated


def test_the_size_ceiling_refuses_with_the_alternatives(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")
    with pytest.raises(HtmlRefused) as caught:
        render_spot_html(
            hand, cutoff.frame_index, HtmlOptions(logical_width=320, logical_height=200, max_bytes=1000), model=model
        )
    message = str(caught.value)
    assert "smaller resolution" in message and "single PNG" in message
    assert "1000" in message


def test_a_frame_that_waits_for_no_action_refuses(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    contexts = ReplayContexts(hand, model.states, model.steps)
    idle = next(context.frame_index for context in contexts.all() if context.next_action is None)
    with pytest.raises(HtmlRefused, match="waits for no action"):
        render_spot_html(hand, idle, SMALL, model=model)
    with pytest.raises(HtmlRefused, match="does not exist"):
        render_spot_html(hand, len(model.states) + 10, SMALL, model=model)


def test_the_export_is_cancelled_between_frames(config: Any) -> None:
    hand = parse(config, HOLDEM)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "FLOP")
    with pytest.raises(RenderCancelled, match="cancelled"):
        render_spot_html(hand, cutoff.frame_index, SMALL, model=model, cancel=lambda: True)


def test_save_to_writes_the_single_file_atomically(config: Any, tmp_path: Path) -> None:
    hand = parse(config, TOURNEY)
    model = replay_model(hand)
    cutoff = cutoff_at(hand, model, "PREFLOP")
    document = render_spot_html(hand, cutoff.frame_index, SMALL, model=model)
    target = document.save_to(tmp_path / document.filename)
    assert target.read_text(encoding="utf-8") == document.html
    assert target.read_bytes().startswith(b"<!DOCTYPE html>")
    assert not list(tmp_path.glob("*.part"))


def test_export_time_size_and_memory_are_measured_on_short_and_long_hands(config: Any) -> None:
    """The issue asks for measured file size, export time and memory on short and long hands."""
    measurements = []
    for path, street, label in ((TOURNEY, "PREFLOP", "short"), (HOLDEM, "RIVER", "long")):
        hand = parse(config, path)
        model = replay_model(hand)
        cutoff = cutoff_at(hand, model, street)
        document = render_spot_html(hand, cutoff.frame_index, SMALL, model=model)
        measurements.append(
            (label, document.page_count, document.byte_count, document.image_bytes, document.elapsed_ms)
        )
        assert document.byte_count <= SMALL.max_bytes
        assert document.image_bytes > 0  # the decoded image memory the export held
        assert document.elapsed_ms < 120_000  # a generous bound; the numbers are reported in the PR
    for label, pages, byte_count, image_bytes, elapsed_ms in measurements:
        print(f"{label}: {pages} pages, {byte_count} bytes, {image_bytes} image bytes, {elapsed_ms:.0f} ms")
    short, long = measurements
    assert long[1] > short[1]  # the long hand exports more pages
    assert long[2] > short[2]  # and more bytes
    assert long[3] > short[3]  # and more decoded image memory
