"""Animated GIF export of a replay frame sequence (#1121).

``replay_gif.export_gif`` renders a bounded frame sequence offscreen through
the #1115 renderer and encodes it into one looping GIF via the optional Pillow
encoder. These tests pin the acceptance criteria: a valid, legible GIF at the
requested resolution for a cash and a stud hand; byte-identical output for
equal inputs; explicit per-frame timing with a final-frame hold; playback order
following the frame range; the memory bounds, progress callback, cancellation
with no partial file, atomic save, the missing-encoder refusal, and renders
serialized through the module lock.

The sanitized-anonymous-hand composition (#1113/#1111) and the share-dialog
wiring (#1118) are the documented dependency boundary and are not exercised
here -- these tests render a raw parsed hand, which the encoder accepts like
any renderable hand.
"""

# pylint: disable=protected-access,redefined-outer-name  # pytest fixtures and preparation hooks

from __future__ import annotations

import sys
import threading
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from fpdb_3_legacy import replay_gif as rg
from fpdb_3_legacy.replay_gif import (
    GifCancelled,
    GifEncoderUnavailable,
    GifExportError,
    GifOptions,
    export_gif,
)
from fpdb_3_legacy.replay_render import (
    RenderOptions,
    RenderResult,
    build_replay_model,
    format_hand_info,
    render_frame_image,
)
from tests.helpers import analytics_golden as golden

pytestmark = [
    pytest.mark.qt,
    pytest.mark.usefixtures("qapp"),
]  # qapp via pytest-qt; declared here so no test carries an unused parameter

ROOT = Path(__file__).resolve().parents[2]  # the repo root (this file lives in tests/qt/)
STARS = ROOT / "regression-test-files" / "cash" / "Stars"

HOLDEM = STARS / "Flop" / "NLHE-9max-USD-0.25-0.50-200801.4.way.split.unequal.rake.txt"
STUD8 = STARS / "Stud" / "7-StudHL-USD-0.04-0.08-200911.txt"

SMALL = GifOptions(logical_width=320, logical_height=240, frame_ms=100, final_hold_ms=300)


@pytest.fixture(scope="module")
def config(tmp_path_factory: Any) -> Any:
    return golden.build_config(tmp_path_factory.mktemp("replay-gif"))


def parse(config: Any, path: Path, index: int = 0) -> Any:
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    return PokerStars(config=config, in_path=str(path), autostart=True).getProcessedHands()[index]


def frame_count(hand: Any) -> int:
    return len(build_replay_model(hand, info=format_hand_info(hand)).states)


def read_gif(path: Path) -> tuple[int, tuple[int, int], list[int], list[bytes]]:
    """Return (n_frames, size, durations, per-frame RGB bytes) of a GIF."""
    with Image.open(path) as image:
        count = image.n_frames
        size = image.size
        durations: list[int] = []
        pixels: list[bytes] = []
        for index in range(count):
            image.seek(index)
            durations.append(int(image.info.get("duration", 0)))
            pixels.append(image.convert("RGB").tobytes())
    return count, size, durations, pixels


def distinct_colours(path: Path) -> int:
    """The number of distinct RGB colours in the GIF's first frame."""
    with Image.open(path) as image:
        colours = image.convert("RGB").getcolors(maxcolors=1_000_000)
    return len(colours) if colours else 0


# -- a valid, legible GIF at the requested resolution -------------------------------------------------


def test_export_produces_a_valid_legible_gif(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    result = export_gif(hand, replace(SMALL, last_frame=3), directory=tmp_path)
    count, size, _durations, pixels = read_gif(result.path)
    assert result.path == tmp_path / "replay.gif"
    assert count == 4
    assert size == (320, 240)
    assert result.frame_count == 4
    assert (result.width, result.height) == (320, 240)
    assert result.total_bytes == result.path.stat().st_size > 0
    assert distinct_colours(result.path) > 50  # legible: a real scene, not a blank frame
    assert pixels[0] != pixels[-1]  # the sequence advances through distinct states


def test_default_range_stops_before_the_synthetic_end_state(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    model = build_replay_model(hand, info=format_hand_info(hand))
    decision_frames = len(model.states) - 1

    result = export_gif(hand, replace(SMALL, max_frames=decision_frames), directory=tmp_path)

    assert result.frame_count == decision_frames


def test_hero_visibility_and_open_streets_reach_every_render(config: Any, tmp_path: Path, monkeypatch: Any) -> None:
    hand = parse(config, HOLDEM)
    real_render = rg.render_frame_image
    observed: list[tuple[str | None, bool, tuple[str, ...]]] = []

    def checking_render(render_hand: Any, index: int, options: RenderOptions, **kwargs: Any) -> RenderResult:
        observed.append((options.hero_name, options.hero_cards_visible, kwargs.get("open_streets", ())))
        return real_render(render_hand, index, options, **kwargs)

    monkeypatch.setattr(rg, "render_frame_image", checking_render)
    options = replace(
        SMALL,
        last_frame=1,
        hero_name="Hero",
        hero_cards_visible=False,
        open_streets=("Flop",),
    )

    export_gif(hand, options, directory=tmp_path)

    assert observed == [("Hero", False, ("Flop",)), ("Hero", False, ("Flop",))]


def test_a_stud_hand_exports(config: Any, tmp_path: Path) -> None:
    hand = parse(config, STUD8)
    result = export_gif(hand, replace(SMALL, last_frame=2), directory=tmp_path, filename="stud.gif")
    count, size, _durations, _pixels = read_gif(result.path)
    assert count == 3
    assert size == (320, 240)


def test_equal_inputs_produce_byte_identical_gif(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    options = replace(SMALL, last_frame=3)
    first = export_gif(hand, options, directory=tmp_path, filename="a.gif")
    second = export_gif(hand, options, directory=tmp_path, filename="b.gif")
    assert first.path.read_bytes() == second.path.read_bytes()


def test_frame_timing_and_final_frame_hold(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    options = GifOptions(logical_width=320, logical_height=240, frame_ms=120, final_hold_ms=480, last_frame=2)
    result = export_gif(hand, options, directory=tmp_path)
    _count, _size, durations, _pixels = read_gif(result.path)
    assert durations == [120, 120, 600]  # the final frame carries the extra hold


def test_playback_order_follows_the_frame_range(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    total = frame_count(hand)
    result = export_gif(hand, replace(SMALL, first_frame=2, last_frame=4), directory=tmp_path)
    count, _size, _durations, pixels = read_gif(result.path)
    assert count == 3
    assert result.frame_count == 3
    assert len(set(pixels)) > 1  # distinct states advance across the window
    assert 2 + 3 <= total  # the window sits inside the hand


# -- memory bounds, progress, cancellation, atomic save -------------------------------------------------


def test_frame_count_bound_refuses_an_oversized_sequence(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    with pytest.raises(GifExportError):
        export_gif(hand, replace(SMALL, last_frame=10, max_frames=4), directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_total_pixel_bound_refuses_an_oversized_sequence(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    with pytest.raises(GifExportError):
        export_gif(hand, replace(SMALL, last_frame=3, max_total_pixels=1000), directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_progress_callback_reports_each_frame(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    calls: list[tuple[int, int]] = []
    export_gif(
        hand,
        replace(SMALL, last_frame=2),
        directory=tmp_path,
        progress=lambda done, total: calls.append((done, total)),
    )
    assert calls == [(1, 3), (2, 3), (3, 3)]


def test_cancellation_leaves_no_partial_file(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    with pytest.raises(GifCancelled):
        export_gif(hand, SMALL, directory=tmp_path, cancel=lambda: True)
    assert not list(tmp_path.iterdir())  # no .part file and no output left behind


def test_write_failure_is_reported_and_cleans_up(config: Any, tmp_path: Path, monkeypatch: Any) -> None:
    hand = parse(config, HOLDEM)

    def failing_replace(src: Any, dst: Any) -> None:
        raise OSError("simulated write failure")

    monkeypatch.setattr(rg.os, "replace", failing_replace)
    with pytest.raises(GifExportError):
        export_gif(hand, replace(SMALL, last_frame=1), directory=tmp_path)
    assert not list(tmp_path.iterdir())  # the temporary file was removed


def test_save_is_atomic_and_leaves_no_partial_file(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    result = export_gif(hand, replace(SMALL, last_frame=1), directory=tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [result.filename]  # no .part file left
    again = export_gif(hand, replace(SMALL, last_frame=1), directory=tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == [again.filename]  # overwrite is one atomic replace


# -- refusals -------------------------------------------------------------------------------------------


def test_missing_encoder_is_refused(config: Any, tmp_path: Path, monkeypatch: Any) -> None:
    hand = parse(config, HOLDEM)
    monkeypatch.setitem(sys.modules, "PIL", None)
    with pytest.raises(GifEncoderUnavailable):
        export_gif(hand, SMALL, directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_invalid_ranges_are_refused(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    total = frame_count(hand)
    for options in (
        replace(SMALL, first_frame=-1),
        replace(SMALL, last_frame=total),
        replace(SMALL, first_frame=5, last_frame=2),
    ):
        with pytest.raises(GifExportError):
            export_gif(hand, options, directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_a_missing_target_directory_is_refused(config: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    with pytest.raises(GifExportError):
        export_gif(hand, SMALL, directory=tmp_path / "missing" / "dir")


# -- the render lock ------------------------------------------------------------------------------------


def test_the_render_lock_is_held_across_the_whole_export(config: Any, monkeypatch: Any, tmp_path: Path) -> None:
    hand = parse(config, HOLDEM)
    assert isinstance(rg._RENDER_LOCK, type(threading.Lock()))
    held: list[bool] = []
    real_render = rg.render_frame_image

    def checking_render(*args: Any, **kwargs: Any) -> RenderResult:
        held.append(rg._RENDER_LOCK.locked())
        return real_render(*args, **kwargs)

    monkeypatch.setattr(rg, "render_frame_image", checking_render)
    export_gif(hand, replace(SMALL, last_frame=2), directory=tmp_path)
    assert len(held) == 3
    assert all(held)  # every frame render saw the lock held across the whole export


# -- the pixel budget uses the renderer's clamped dimensions ---------------------------------------------


def test_pixel_budget_counts_clamped_pixels_not_raw_dpr() -> None:
    """The Codex P2 example: 48 frames at 2000x2000 with dpr=0.1.

    The renderer clamps dpr to [0.5, 4.0], so each frame actually allocates
    1000x1000 = 1M pixels and 48 frames total 48M -- over the default 32M budget,
    which must refuse. Using the raw dpr=0.1 would count only 200x200 = 40K per
    frame (1.92M total) and wrongly pass, bypassing the safeguard.
    """
    options = GifOptions(first_frame=0, last_frame=47, logical_width=2000, logical_height=2000, dpr=0.1)
    with pytest.raises(GifExportError, match="memory bound"):
        rg._resolve_range(options, frame_count=100)


def test_dpr_lower_clamp_boundary_half() -> None:
    """dpr=0.5 is the lower clamp boundary: used as-is, and 32x1M == the 32M budget."""
    # at dpr=0.5 a 2000x2000 frame is exactly 1000x1000 = 1M pixels
    assert rg._render_pixel_size(GifOptions(logical_width=2000, logical_height=2000, dpr=0.5)) == (1000, 1000)
    # 32 frames == 32M (not over) passes; 33 frames == 33M (over) refuses
    assert (
        len(
            rg._resolve_range(
                GifOptions(first_frame=0, last_frame=31, logical_width=2000, logical_height=2000, dpr=0.5), 100
            )
        )
        == 32
    )
    with pytest.raises(GifExportError, match="memory bound"):
        rg._resolve_range(
            GifOptions(first_frame=0, last_frame=32, logical_width=2000, logical_height=2000, dpr=0.5), 100
        )
    # anything below 0.5 clamps UP to 0.5 (same allocation as the boundary)
    assert rg._render_pixel_size(GifOptions(logical_width=2000, logical_height=2000, dpr=0.1)) == (1000, 1000)


def test_dpr_upper_clamp_boundary_four() -> None:
    """dpr=4.0 is the upper clamp boundary; anything above clamps DOWN to 4.0."""
    # at dpr=4.0 a 1000x1000 frame is 4000x4000 = 16M pixels
    assert rg._render_pixel_size(GifOptions(logical_width=1000, logical_height=1000, dpr=4.0)) == (4000, 4000)
    # dpr above 4.0 clamps down to 4.0, so it allocates the SAME as the boundary
    assert rg._render_pixel_size(GifOptions(logical_width=1000, logical_height=1000, dpr=9.0)) == (4000, 4000)
    # 2 frames == 32M (not over) passes at the clamped size; raw dpr=9.0 would refuse
    assert (
        len(
            rg._resolve_range(
                GifOptions(first_frame=0, last_frame=1, logical_width=1000, logical_height=1000, dpr=9.0), 100
            )
        )
        == 2
    )
    # 3 frames == 48M (over) refuses
    with pytest.raises(GifExportError, match="memory bound"):
        rg._resolve_range(
            GifOptions(first_frame=0, last_frame=2, logical_width=1000, logical_height=1000, dpr=4.0), 100
        )


def test_mirror_matches_renderer(config: Any) -> None:
    """Anti-drift: the budget's pixel size equals what the renderer actually allocates."""
    hand = parse(config, HOLDEM)
    for dpr in (0.1, 0.5, 1.0, 4.0, 9.0):
        options = GifOptions(logical_width=320, logical_height=240, dpr=dpr)
        predicted_width, predicted_height = rg._render_pixel_size(options)
        result = render_frame_image(
            hand,
            0,
            RenderOptions(logical_width=320, logical_height=240, dpr=dpr, skin_from_env=False),
        )
        assert (result.image.width(), result.image.height()) == (predicted_width, predicted_height), dpr


def test_export_refuses_an_over_budget_sequence(config: Any, tmp_path: Path) -> None:
    """End-to-end via the public API: an over-budget sequence is refused before rendering."""
    hand = parse(config, HOLDEM)
    # 29 frames at 3000x3000 dpr=0.1: raw counts 2.61M (would pass), clamped counts
    # 29 * 1500*1500 = 65M (over the 32M default) -> refused before any frame renders.
    with pytest.raises(GifExportError, match="memory bound"):
        export_gif(hand, GifOptions(logical_width=3000, logical_height=3000, dpr=0.1), directory=tmp_path)
    assert not list(tmp_path.iterdir())
