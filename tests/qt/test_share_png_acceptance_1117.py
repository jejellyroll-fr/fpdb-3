"""End-to-end PNG sharing checks for Stud Hi/Lo, PLO and tournament hands (#1117)."""

from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics, QImage, QPixmap

from fpdb_3_legacy import replay_png
from fpdb_3_legacy.hand_share_dialog import HandShareDialog
from fpdb_3_legacy.replay_render import RenderCancelled
from tests.helpers import analytics_golden as golden
from tests.qt.test_replay_png import (
    PLO,
    SMALL,
    STUD8,
    TOURNEY,
    _pixels,
    _png_chunk_types,
    cutoff_at,
    load_spot,
    parse,
    rename_in_place,
    replay_model,
)

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]


@pytest.fixture(scope="module")
def png_config(tmp_path_factory):
    return golden.build_config(tmp_path_factory.mktemp("share-png-1117"))


@pytest.mark.parametrize(
    ("path", "street"),
    [(STUD8, "FIFTH"), (PLO, "FLOP"), (TOURNEY, "PREFLOP")],
    ids=["stud8", "plo", "tournament"],
)
def test_saved_png_ignores_private_identifiers_and_opponent_down_cards(png_config, tmp_path, path, street):
    hand, _model, cutoff = load_spot(png_config, path, street)
    renamed = parse(png_config, path, derive_stats=False)
    sentinels = rename_in_place(renamed)
    renamed.stats.getStats(renamed)
    # Opponents' down cards may be known to the full history, but never to the public decision.
    # This includes inserting down cards for Stud opponents whose history recorded only up cards.
    for rows in renamed.holecards.values():
        for name, cards in rows.items():
            if name != renamed.hero:
                cards[1] = ["Ad", "Ac"] if renamed.gametype["base"] == "stud" else ["2c", "3c", "4c", "5c", "6c"]

    original = replay_png.render_spot_png(hand, cutoff, SMALL)
    renamed_cutoff = cutoff_at(renamed, replay_model(renamed), street)
    private = replay_png.render_spot_png(renamed, renamed_cutoff, SMALL)
    target = private.save(tmp_path)
    data = target.read_bytes()
    assert data == original.png_bytes()
    assert target.name == original.filename == private.filename
    assert all(s not in target.name and s not in private.header and s.encode() not in data for s in sentinels)
    assert set(_png_chunk_types(data)) <= {"IHDR", "pHYs", "IDAT", "IEND"}
    decoded = QImage(str(target))
    assert not decoded.isNull()
    assert _pixels(decoded) == _pixels(private.image)


@pytest.mark.parametrize(
    ("path", "street"), [(STUD8, "FIFTH"), (PLO, "FLOP"), (TOURNEY, "PREFLOP")], ids=["stud8", "plo", "tournament"]
)
def test_dialog_saves_the_previewed_decision_without_mutating_the_hand(
    qtbot, png_config, tmp_path, monkeypatch, path, street
):
    hand, _model, cutoff = load_spot(png_config, path, street)
    before = copy.deepcopy((hand.players, hand.actions, hand.holecards, hand.handText))
    dialog = HandShareDialog(hand)
    qtbot.addWidget(dialog)
    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(cutoff.frame_index))
    if dialog.amounts_combo.model().item(1).isEnabled():
        dialog.amounts_combo.setCurrentIndex(dialog.amounts_combo.findData("bb"))
    assert dialog._png is not None
    expected_png = replay_png.render_spot_png(hand, cutoff)
    assert dialog._png.png_bytes() == expected_png.png_bytes()
    preview = dialog.image_label.pixmap()
    assert not preview.isNull()
    expected = QPixmap.fromImage(dialog._png.image).scaled(
        preview.size(), Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
    )
    assert _pixels(preview.toImage()) == _pixels(expected.toImage())

    target = tmp_path / "chosen.png"
    suggested = []

    def choose(_parent, _title, filename, _filter):
        suggested.append(filename)
        return str(target), ""

    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName", choose)
    dialog.save_png()
    assert suggested == [dialog._png.filename]
    assert target.read_bytes() == dialog._png.png_bytes()
    assert _pixels(QImage(str(target))) == _pixels(dialog._png.image)
    assert (hand.players, hand.actions, hand.holecards, hand.handText) == before


@pytest.mark.parametrize("failure", ["cancel_dialog", "cancel_after_write", "replace_error", "sync_error"])
def test_failed_or_cancelled_save_preserves_existing_file(png_config, tmp_path, monkeypatch, failure):
    hand, _model, cutoff = load_spot(png_config, TOURNEY, "PREFLOP")
    target = tmp_path / "existing.png"
    target.write_bytes(b"existing file")
    if failure == "cancel_dialog":
        dialog = HandShareDialog(hand)
        monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName", lambda *args: ("", ""))
        dialog.save_png()
        dialog.close()
    else:
        png = replay_png.render_spot_png(hand, cutoff, SMALL)
        if failure == "cancel_after_write":
            with pytest.raises(RenderCancelled):
                png.save_to(target, cancel=lambda: True)
        else:

            def fail(*args):
                raise OSError("simulated disk failure")

            monkeypatch.setattr(replay_png.os, "replace" if failure == "replace_error" else "fsync", fail)
            with pytest.raises(replay_png.PngRefused, match="simulated disk failure"):
                png.save_to(target)
    assert target.read_bytes() == b"existing file"
    assert list(tmp_path.iterdir()) == [target]


def test_amount_selector_changes_the_saved_png_and_restores_it(qtbot, png_config, tmp_path, monkeypatch):
    hand, _model, cutoff = load_spot(png_config, PLO, "FLOP")
    dialog = HandShareDialog(hand)
    qtbot.addWidget(dialog)
    dialog.step_combo.setCurrentIndex(dialog.step_combo.findData(cutoff.frame_index))
    dialog.amounts_combo.setCurrentIndex(dialog.amounts_combo.findData("native"))
    native = dialog._png.png_bytes()
    dialog.amounts_combo.setCurrentIndex(dialog.amounts_combo.findData("bb"))
    blinds = dialog._png.png_bytes()
    assert native != blinds
    target = tmp_path / "spot.png"
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName", lambda *args: (str(target), ""))
    dialog.save_png()
    assert target.read_bytes() == blinds
    dialog.amounts_combo.setCurrentIndex(dialog.amounts_combo.findData("native"))
    assert dialog._png.png_bytes() == native


def test_dialog_reports_save_failure_without_replacing_existing_file(qtbot, png_config, tmp_path, monkeypatch):
    hand, _model, _cutoff = load_spot(png_config, TOURNEY, "PREFLOP")
    dialog = HandShareDialog(hand)
    qtbot.addWidget(dialog)
    target = tmp_path / "existing.png"
    target.write_bytes(b"existing file")
    warnings = []
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QFileDialog.getSaveFileName", lambda *args: (str(target), ""))
    monkeypatch.setattr("fpdb_3_legacy.hand_share_dialog.QMessageBox.warning", lambda *args: warnings.append(args[-1]))

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(replay_png.os, "replace", fail)
    dialog.save_png()
    assert len(warnings) == 1 and "disk full" in warnings[0]
    assert target.read_bytes() == b"existing file"
    assert list(tmp_path.iterdir()) == [target]


@pytest.mark.usefixtures("qapp")
@pytest.mark.parametrize("width", [480, 800, 1280])
@pytest.mark.parametrize(
    "title",
    [
        "FL 7 Card Stud Hi/Lo - $0.04/$0.08 · 5th street · Villain 1 to act",
        "PL 5 Card Omaha - $0.50/$1.00 · Flop · Villain 3 to act",
        "NL Hold'em tournament - 10/20 · Preflop · Hero to act",
    ],
)
def test_export_header_fits_the_canvas_without_losing_action_context(width, title):
    from fpdb_3_legacy.replay_render import _build_header

    lines = _build_header(None, SimpleNamespace(street="FLOP"), 2, 5, width, "#ffffff", None, info_override=title)
    for text, rect, font, _color in lines:
        assert QFontMetrics(font).horizontalAdvance(text) <= rect.width()
        assert rect.left() >= 0 and rect.right() <= width
    header = " ".join(line[0] for line in lines[:-1])
    assert header.replace(" · ", " ") == title.replace(" · ", " ")
    assert lines[-1][1].bottom() <= 90  # header stays above the table


def test_cancel_callback_exception_cleans_up_without_replacing_target(png_config, tmp_path):
    hand, _model, cutoff = load_spot(png_config, TOURNEY, "PREFLOP")
    png = replay_png.render_spot_png(hand, cutoff, SMALL)
    target = tmp_path / "existing.png"
    target.write_bytes(b"existing file")

    def broken_callback():
        raise RuntimeError("cancel callback failed")

    with pytest.raises(RuntimeError, match="cancel callback failed"):
        png.save_to(target, cancel=broken_callback)
    assert target.read_bytes() == b"existing file"
    assert list(tmp_path.iterdir()) == [target]
