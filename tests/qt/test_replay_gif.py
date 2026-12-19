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
from fpdb_3_legacy.replay_render import RenderResult, build_replay_model, format_hand_info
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
