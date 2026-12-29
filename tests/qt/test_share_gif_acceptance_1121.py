"""End-to-end GIF playback and export failure checks for #1121."""

from __future__ import annotations

import os
import subprocess
import sys
from dataclasses import replace

import numpy as np
import pytest
from PIL import GifImagePlugin, Image
from PySide6.QtGui import QMovie

from fpdb_3_legacy import replay_gif as rg
from fpdb_3_legacy.replay_render import RenderOptions, render_frame_image
from tests.helpers import analytics_golden as golden
from tests.qt.test_replay_gif import HOLDEM, SMALL, parse, read_gif

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]


@pytest.fixture(scope="module")
def gif_config(tmp_path_factory):
    return golden.build_config(tmp_path_factory.mktemp("share-gif-1121"))


def test_decoded_frames_match_the_requested_render_order_and_qmovie_timing(gif_config, tmp_path, qtbot):
    hand = parse(gif_config, HOLDEM)
    options = replace(SMALL, first_frame=2, last_frame=6, frame_ms=120, final_hold_ms=480, header_info="Public")
    result = rg.export_gif(hand, options, directory=tmp_path)
    count, size, durations, pixels = read_gif(result.path)
    assert (count, size, durations) == (5, (320, 240), [120, 120, 120, 120, 600])

    render_options = RenderOptions(logical_width=320, logical_height=240, skin_from_env=False, header_info="Public")
    background, _ = rg._resolve_colors(render_options)
    expected = []
    for index in range(2, 7):
        image = render_frame_image(hand, index, render_options).image
        expected.append(np.asarray(rg._frame_to_rgb(image, background, Image), dtype=np.int16))
    for index, frame in enumerate(pixels):
        decoded = np.frombuffer(frame, dtype=np.uint8).reshape((240, 320, 3)).astype(np.int16)
        distances = [np.abs(decoded - reference).mean() for reference in expected]
        # GIF palette quantization changes pixels. The nearest original must
        # still be the matching frame, rather than a reversed/repeated frame.
        assert int(np.argmin(distances)) == index
        assert distances[index] < 2

    movie = QMovie(str(result.path))
    assert movie.isValid() and movie.frameCount() == count
    for index, duration in enumerate(durations):
        assert movie.jumpToFrame(index)
        assert movie.currentImage().size().width() == size[0]
        # Qt can subtract frame decoding time from the reported delay.
        assert 0 < movie.nextFrameDelay() <= duration
    movie.stop()
    assert movie.jumpToFrame(0)
    seen = [0]

    def record(index):
        if seen[-1] != index:
            seen.append(index)

    movie.frameChanged.connect(record)
    movie.start()
    qtbot.waitUntil(lambda: len(seen) >= count + 1, timeout=5000)
    movie.stop()
    assert seen[: count + 1] == [0, 1, 2, 3, 4, 0]


@pytest.mark.parametrize("failure", ["cancel_callback", "encoder_error", "temporary_file_error"])
def test_failed_write_preserves_existing_file_and_removes_temporary_files(tmp_path, monkeypatch, failure):
    target = tmp_path / "existing.gif"
    target.write_bytes(b"previous contents")
    frames = [Image.new("RGB", (32, 24), color) for color in ("red", "blue")]

    def fail(*args, **kwargs):
        if failure == "cancel_callback":
            raise RuntimeError("callback failed")
        if failure == "encoder_error":
            raise ValueError("encoder failed")
        raise OSError("no space")

    if failure == "encoder_error":
        monkeypatch.setattr(GifImagePlugin, "getdata", fail)
    elif failure == "temporary_file_error":
        monkeypatch.setattr(rg.tempfile, "mkstemp", fail)
    expected = RuntimeError if failure == "cancel_callback" else rg.GifExportError
    with pytest.raises(expected):
        rg._write_gif(
            iter(zip(frames, [100, 100], strict=True)),
            tmp_path,
            target.name,
            fail if failure == "cancel_callback" else None,
        )
    assert target.read_bytes() == b"previous contents"
    assert list(tmp_path.iterdir()) == [target]


def test_filename_cannot_escape_the_selected_directory(gif_config, tmp_path):
    hand = parse(gif_config, HOLDEM)
    directory = tmp_path / "selected"
    directory.mkdir()
    with pytest.raises(rg.GifExportError):
        rg.export_gif(hand, replace(SMALL, last_frame=0), directory=directory, filename="../outside.gif")
    assert not list(directory.iterdir())
    assert not (tmp_path / "outside.gif").exists()


def test_default_replayer_import_does_not_load_the_gif_encoder():
    result = subprocess.run(  # noqa: S603 - fixed Python executable and source
        [sys.executable, "-c", "import sys; import fpdb_3_legacy.GuiReplayer; assert 'PIL' not in sys.modules"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    assert result.returncode == 0, result.stderr


def test_share_dialog_exports_only_the_selected_exercise_prefix(gif_config, tmp_path, qtbot, monkeypatch):
    from fpdb_3_legacy.hand_share_dialog import HandShareDialog
    from fpdb_3_legacy.replay_render import build_replay_model
    from tests.qt.test_replay_png import rename_in_place

    real_options = rg.GifOptions
    real_render = rg.render_frame_image
    observed = []

    def small_options(**kwargs):
        return real_options(logical_width=320, logical_height=240, frame_ms=120, final_hold_ms=480, **kwargs)

    def capture(hand, index, options, **kwargs):
        observed.append((hand, index, options.hero_cards_visible, kwargs.get("open_streets"), options.header_info))
        return real_render(hand, index, options, **kwargs)

    monkeypatch.setattr(rg, "GifOptions", small_options)
    monkeypatch.setattr(rg, "render_frame_image", capture)
    paths = []
    for renamed in (False, True):
        hand = parse(gif_config, HOLDEM)
        sentinels = rename_in_place(hand) if renamed else set()
        dialog = HandShareDialog(hand)
        qtbot.addWidget(dialog)
        context = next(c for c in dialog._contexts.all() if c.next_action and c.next_action.street == "FLOP")
        dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(context.frame_index))
        dialog.hero_cards_check.setChecked(False)
        target = tmp_path / ("renamed.gif" if renamed else "original.gif")
        monkeypatch.setattr(
            "fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName", lambda *args, target=target: (str(target), "")
        )
        observed.clear()
        dialog.save_gif()
        assert target.is_file()
        assert observed
        safe_hand = observed[0][0]
        model = build_replay_model(safe_hand, info="", open_streets=("FLOP",))
        assert [index for _, index, _, _, _ in observed] == list(range(len(model.states) - 1))
        assert all(not visible and streets == ("FLOP",) for _, _, visible, streets, _ in observed)
        assert all(header == dialog._png.header.split(" · ", 1)[0] for *_, header in observed[:-1])
        assert observed[-1][-1] == dialog._png.header
        assert model.states[observed[-1][1]].street == "FLOP"
        assert safe_hand.handid == 0
        data = target.read_bytes()
        assert all(s.encode() not in data for s in sentinels)
        paths.append(target)
        dialog.close()
    assert paths[0].read_bytes() == paths[1].read_bytes()


def test_dialog_cancellation_and_missing_encoder_leave_no_output(gif_config, tmp_path, qtbot, monkeypatch):
    from PySide6.QtWidgets import QProgressDialog

    from fpdb_3_legacy.hand_share_dialog import HandShareDialog

    dialog = HandShareDialog(parse(gif_config, HOLDEM))
    qtbot.addWidget(dialog)
    context = next(c for c in dialog._contexts.all() if c.next_action and c.next_action.street == "FLOP")
    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(context.frame_index))
    target = tmp_path / "existing.gif"
    target.write_bytes(b"previous contents")
    warnings = []
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName", lambda *args: (str(target), ""))
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QMessageBox.warning", lambda *args: warnings.append(args[-1]))
    real_options = rg.GifOptions
    monkeypatch.setattr(
        rg, "GifOptions", lambda **kwargs: real_options(logical_width=320, logical_height=240, **kwargs)
    )

    class CancelProgress(QProgressDialog):
        def setValue(self, value):  # pylint: disable=invalid-name
            super().setValue(value)
            if value >= 2:
                self.cancel()

    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QProgressDialog", CancelProgress)
    dialog.save_gif()
    assert "cancelled" in dialog.decision_status.text().lower()
    assert target.read_bytes() == b"previous contents" and list(tmp_path.iterdir()) == [target]
    assert not warnings

    monkeypatch.setitem(sys.modules, "PIL", None)
    dialog.save_gif()
    assert len(warnings) == 1 and "Pillow" in warnings[0]
    assert target.read_bytes() == b"previous contents" and list(tmp_path.iterdir()) == [target]


@pytest.mark.parametrize("failure", ["missing", "native", "plugin"])
def test_unavailable_encoder_is_explained_before_save_dialog(gif_config, qtbot, monkeypatch, failure):
    import builtins

    from fpdb_3_legacy.hand_share_dialog import HandShareDialog

    original_import = builtins.__import__

    def failing_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "PIL":
            if failure == "missing":
                raise ModuleNotFoundError("Pillow missing", name="PIL")
            if failure == "native" and "_imaging" in fromlist:
                raise OSError("native library could not be loaded")
            if failure == "plugin" and "GifImagePlugin" in fromlist:
                raise ImportError("GIF plugin could not be loaded")
        return original_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", failing_import)
    with pytest.raises(rg.GifEncoderUnavailable) as error:
        rg._load_pillow()
    assert error.value.kind == failure
    dialog = HandShareDialog(parse(gif_config, HOLDEM))
    qtbot.addWidget(dialog)
    context = next(c for c in dialog._contexts.all() if c.next_action and c.next_action.street == "FLOP")
    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(context.frame_index))
    assert not dialog.save_gif_button.isEnabled()
    assert dialog.save_png_button.isEnabled() and dialog.copy_decision_button.isEnabled()
    assert "Pillow" in dialog.decision_status.text()
    warnings = []
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QMessageBox.warning", lambda *args: warnings.append(args[-1]))
    monkeypatch.setattr(
        "fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName",
        lambda *args: pytest.fail("unavailable encoder must be checked before opening the save dialog"),
    )
    dialog.save_gif()
    assert warnings and "Pillow" in warnings[0]


def test_long_replay_can_be_sampled_without_retaining_all_rgb_frames(gif_config, tmp_path, monkeypatch):
    import weakref

    from fpdb_3_legacy.replay_render import build_replay_model

    hand = parse(gif_config, HOLDEM)
    total = len(build_replay_model(hand, info="Public").states) - 1
    assert total > 4
    indices = []
    live_counts = []
    refs = []
    real_render = rg.render_frame_image
    real_rgb = rg._frame_to_rgb

    def render(hand, index, options, **kwargs):
        indices.append(index)
        return real_render(hand, index, options, **kwargs)

    def convert(*args):
        frame = real_rgb(*args)
        refs.append(weakref.ref(frame))
        live_counts.append(sum(ref() is not None for ref in refs))
        return frame

    monkeypatch.setattr(rg, "render_frame_image", render)
    monkeypatch.setattr(rg, "_frame_to_rgb", convert)
    options = replace(SMALL, max_frames=4, sample_to_fit=True, header_info="Public")
    result = rg.export_gif(hand, options, directory=tmp_path)
    assert result.source_frame_count == total
    assert result.frame_count == 4
    assert len(indices) == 4 and indices == sorted(set(indices))
    assert indices[0] == 0 and indices[-1] == total - 1
    assert max(live_counts) <= 2  # RGB frames are encoded incrementally.
    count, _, durations, _ = read_gif(result.path)
    assert count == 4 and durations == [100, 100, 100, 400]


@pytest.mark.parametrize("timing", [0, -10, 125, 655360])
def test_unrepresentable_frame_durations_are_refused(gif_config, tmp_path, timing):
    hand = parse(gif_config, HOLDEM)
    with pytest.raises(rg.GifExportError):
        rg.export_gif(hand, replace(SMALL, last_frame=1, frame_ms=timing), directory=tmp_path)
    assert not list(tmp_path.iterdir())


def test_reentrant_export_guard_refuses_without_deadlock():
    script = """
from fpdb_3_legacy import replay_gif as rg
with rg._serial_render():
    try:
        with rg._serial_render():
            raise AssertionError("nested export was accepted")
    except rg.GifExportError as error:
        assert "already running" in str(error)
with rg._serial_render():
    pass
"""
    result = subprocess.run(  # noqa: S603 - fixed Python executable and source
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )
    assert result.returncode == 0, result.stderr


def test_long_dialog_export_reports_sampling_and_keeps_final_decision(gif_config, tmp_path, qtbot, monkeypatch):
    from fpdb_3_legacy.hand_share_dialog import HandShareDialog
    from fpdb_3_legacy.replay_render import build_replay_model

    dialog = HandShareDialog(parse(gif_config, HOLDEM))
    qtbot.addWidget(dialog)
    context = next(c for c in dialog._contexts.all() if c.next_action and c.next_action.street == "RIVER")
    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(context.frame_index))
    real_options = rg.GifOptions
    real_render = rg.render_frame_image
    frames = []

    def options(**kwargs):
        return real_options(logical_width=320, logical_height=240, max_frames=4, **kwargs)

    def render(hand, index, opts, **kwargs):
        frames.append((hand, index))
        return real_render(hand, index, opts, **kwargs)

    monkeypatch.setattr(rg, "GifOptions", options)
    monkeypatch.setattr(rg, "render_frame_image", render)
    target = tmp_path / "long.gif"
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName", lambda *args: (str(target), ""))
    dialog.save_gif()
    assert target.is_file() and len(frames) == 4
    model = build_replay_model(frames[0][0], info="", open_streets=("RIVER",))
    source_count = len(model.states) - 1
    assert source_count > 4
    assert frames[0][1] == 0 and frames[-1][1] == source_count - 1
    assert model.states[frames[-1][1]].street == "RIVER"
    assert f"4 of {source_count}" in dialog.decision_status.text()
