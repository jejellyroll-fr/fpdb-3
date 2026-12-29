"""Bounded hand navigation over a single validated batch snapshot."""

import json
from datetime import timedelta

import pytest

from fpdb_3_legacy.hh_batch import engine, worker
from fpdb_3_legacy.hh_batch.contracts import BatchOptions
from tests.helpers.hh_synthetic import HOLDEM_HAND, STUD_HI_HAND, archived


def test_index_handles_utf8_and_does_not_include_next_transcript_heading():
    data = (
        "Transcript for Tournament #123\n"
        "PokerStars Hand #100: example\nÉ🙂\n"
        "***** # 2 *****\n"
        "PokerStars Game #101: example\nsecond\n"
    ).encode()
    ranges = engine._hand_ranges(data, 2)
    assert len(ranges) == 2
    assert data[slice(*ranges[0])].decode() == "PokerStars Hand #100: example\nÉ🙂\n"
    assert data[slice(*ranges[1])].decode() == "PokerStars Game #101: example\nsecond\n"
    assert not engine._hand_ranges(data, 3)


def test_large_index_and_worker_roundtrip(tmp_path):
    data = b"".join(f"PokerStars Hand #{n}: example\nbody\n".encode() for n in range(10000))
    ranges = engine._hand_ranges(data, 10000)
    assert len(ranges) == 10000
    assert data[slice(*ranges[-1])].startswith(b"PokerStars Hand #9999:")

    source = tmp_path / "source.txt"
    source.write_text(archived(STUD_HI_HAND + "\n\n" + HOLDEM_HAND), encoding="utf-8")
    preview = engine.build_preview([source], BatchOptions(time_shift=timedelta(days=-7)), tmp_path / "stage")
    assert preview.report.ready
    restored = worker.preview_from_json(json.loads(json.dumps(worker.preview_to_json(preview))), preview.staging_dir)
    assert restored.hands == preview.hands
    assert len(restored.hands) == 2
    output = (preview.staging_dir / "out" / preview.report.files[0].output_name).read_bytes()
    for entry in restored.hands:
        assert output[entry.start:entry.end].startswith(b"PokerStars Hand #")
    assert restored.hands[0].end <= restored.hands[1].start


@pytest.mark.qt
def test_desktop_selects_one_hand_without_starting_worker(qtbot, tmp_path, monkeypatch):
    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

    source = tmp_path / "source.txt"
    source.write_text(archived(STUD_HI_HAND + "\n\n" + HOLDEM_HAND), encoding="utf-8")
    preview = engine.build_preview([source], BatchOptions(time_shift=timedelta(days=-7)), tmp_path / "stage")
    assert preview.report.ready
    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog._preview = preview

    def unexpected_worker(*_args, **_kwargs):
        pytest.fail("Selecting a staged hand must not launch a worker")

    monkeypatch.setattr(dialog, "_start_preview", unexpected_worker)
    dialog._display_report(preview)
    dialog.hand.setValue(2)
    assert dialog.hand.isEnabled()
    assert dialog.masked.toPlainText().count("PokerStars Hand #") == 1
    assert not dialog.reveal.isEnabled()
    assert dialog.masked.extraSelections()
    assert all(selection.cursor.selectedText() for selection in dialog.masked.extraSelections())
    dialog.hand.setValue(1)
    assert dialog.masked.toPlainText().count("PokerStars Hand #") == 1
    dialog._invalidate()
    assert dialog._preview is None
    assert not dialog.hand.isEnabled()
    assert not dialog.approve.isChecked()


def test_selected_page_stops_at_hand_boundary_and_changed_source_blocks_save(tmp_path):
    from fpdb_3_legacy.hh_batch import staging
    from fpdb_3_legacy.hh_batch.contracts import BatchError
    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

    (tmp_path / "inputs").mkdir()
    source = tmp_path / "inputs" / "source.txt"
    source.write_text(archived(STUD_HI_HAND + "\n\n" + HOLDEM_HAND), encoding="utf-8")
    preview = engine.build_preview([source], BatchOptions(), tmp_path / "stage")
    assert preview.report.ready
    entry = preview.hands[0]
    output = preview.staging_dir / "out" / preview.report.files[0].output_name
    text, next_offset = HandHistoryBatchDialog._read_page(output, entry.start, stop=entry.end)
    assert text.count("PokerStars Hand #") == 1
    assert next_offset is None
    source.write_text("changed", encoding="utf-8")
    with pytest.raises(BatchError) as error:
        staging.commit(preview, tmp_path / "published")
    assert error.value.code == "save.source_changed"
    assert not (tmp_path / "published").exists()
