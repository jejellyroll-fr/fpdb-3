"""Integration of field policy, worker annotations and local Qt preview."""

import json
from datetime import timedelta

import pytest

from fpdb_3_legacy.hh_batch import worker
from fpdb_3_legacy.hh_batch.contracts import (
    BatchError,
    BatchOptions,
    IdentityPlan,
    IdRegistry,
    Profile,
    TransformContext,
)
from fpdb_3_legacy.hh_batch.engine import build_preview
from fpdb_3_legacy.hh_batch.policies import Category
from fpdb_3_legacy.hh_batch.policy_pokerstars import PokerStarsPolicy
from tests.helpers.hh_synthetic import PLAYERS, STUD_HI_HAND, archived


def test_written_spans_and_removed_lines_follow_real_policy(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text(
        archived(STUD_HI_HAND).replace("*** 3rd STREET ***", 'Alice said, "private 🙂"\n*** 3rd STREET ***'),
        encoding="utf-8",
    )
    preview = build_preview([source], BatchOptions(time_shift=timedelta(days=-120)), tmp_path / "stage")
    assert preview.report.ready
    file = preview.report.files[0]
    text = (preview.staging_dir / "out" / file.output_name).read_text(encoding="utf-8")
    encoded = text.encode("utf-16-le")
    spans = preview.spans[file.ordinal]
    marked = [(span.category, encoded[span.start * 2:span.end * 2].decode("utf-16-le")) for span in spans]
    assert (Category.NAMES, "Hero") in marked
    assert (Category.HAND_IDS, "700000000000") in marked
    assert any(category is Category.TIME for category, _ in marked)
    assert preview.removed_lines[file.ordinal] == ((Category.CHAT, 1),)
    assert "private 🙂" not in text
    wire = json.loads(json.dumps(worker.preview_to_json(preview)))
    assert worker.preview_from_json(wire, preview.staging_dir) == preview
    assert "spans" not in worker._report_to_json(preview.report)


def test_policy_marks_unicode_output_positions():
    text = archived(STUD_HI_HAND).replace("Alice", "🙂Éve")
    policy = PokerStarsPolicy()
    facts = policy.scan(text, 0)
    assert not facts.findings
    aliases = {name: f"Player{i:04d}" for i, name in enumerate(("🙂Éve", *PLAYERS[1:]), 1)}
    output = policy.transform(text, TransformContext(IdentityPlan(aliases), IdRegistry(), timedelta(days=-7)), 0)
    assert output.text
    encoded = output.text.encode("utf-16-le")
    names = [encoded[s.start * 2:s.end * 2].decode("utf-16-le") for s in output.spans if s.category is Category.NAMES]
    assert "Player0001" in names
    assert all(name in aliases.values() for name in names)


def test_worker_rejects_restored_unknown_mask_choices():
    options = worker.options_to_json(BatchOptions())
    options["choices"] = {"names": False}
    with pytest.raises(BatchError, match="privacy.unsupported_options"):
        worker.options_from_json(options)


def test_ambiguous_shift_blocks_batch_export(tmp_path):
    source = tmp_path / "source.txt"
    source.write_text(
        archived(STUD_HI_HAND).replace("2024/01/15 12:00:00", "2024/11/03 02:30:00"), encoding="utf-8"
    )
    preview = build_preview([source], BatchOptions(time_shift=timedelta(hours=-1)), tmp_path / "stage")
    assert not preview.report.ready
    assert any(f.code == "privacy.ambiguous_time" for file in preview.report.files for f in file.findings)


@pytest.mark.parametrize("options", [
    BatchOptions(time_shift=timedelta(0)),
    BatchOptions(time_shift=timedelta(microseconds=1)),
    BatchOptions(profile=Profile.DEVELOPER_FIXTURE, room="PokerStars", time_shift=timedelta(days=-1)),
])
def test_service_rejects_unapplied_or_invalid_shift(tmp_path, options):
    preview = build_preview([], options, tmp_path / "stage")
    assert not preview.report.ready
    assert any(f.code == "privacy.unsupported_options" for f in preview.report.findings)


@pytest.mark.qt
def test_desktop_highlights_utf16_and_shift_controls(qtbot):
    from fpdb_3_legacy.hh_batch.contracts import BatchReport, PreviewResult
    from fpdb_3_legacy.hh_batch.policies import PreviewSpan
    from fpdb_3_legacy.hh_batch_dialog import HandHistoryBatchDialog

    dialog = HandHistoryBatchDialog()
    qtbot.addWidget(dialog)
    dialog._preview = PreviewResult(
        report=BatchReport(Profile.CONTRIBUTOR), spans={3: (PreviewSpan(Category.NAMES, 3, 7),)},
    )
    dialog.masked.setPlainText("🙂\nHero")
    dialog._highlight_page(3, "🙂\nHero")
    assert dialog.masked.extraSelections()[0].cursor.selectedText() == "Hero"
    dialog.highlight.setChecked(False)
    assert not dialog.masked.extraSelections()
    dialog.custom_shift.setChecked(True)
    assert dialog.shift_weeks.isEnabled()
    dialog.profile.setCurrentIndex(1)
    assert not dialog.shift_weeks.isEnabled()
