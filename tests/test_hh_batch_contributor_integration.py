"""Exercise the existing batch service with synthetic mixed-game transcripts."""

from dataclasses import replace
from datetime import timedelta

from fpdb_3_legacy.hh_batch.contracts import BatchOptions
from fpdb_3_legacy.hh_batch.engine import build_preview
from fpdb_3_legacy.hh_batch.policy_pokerstars import PokerStarsPolicy
from tests.helpers.hh_synthetic import (
    HOLDEM_HAND,
    OMAHA_HILO_HAND,
    PLAYERS,
    STUD_HI_HAND,
    TOURNAMENT_ID,
    TRANSCRIPT_TITLE,
    archived,
)


def test_mixed_games_and_dst_shift_validate_together(tmp_path):
    razz = STUD_HI_HAND.replace("880000000001", "880000000004").replace("7 Card Stud Limit", "Razz Limit")
    stud_low = STUD_HI_HAND.replace("880000000001", "880000000005").replace("7 Card Stud Limit", "7 Card Stud Hi/Lo Limit")
    source = tmp_path / "private-source.txt"
    source.write_text(archived("\n\n\n".join((razz, STUD_HI_HAND, HOLDEM_HAND, OMAHA_HILO_HAND, stud_low))), encoding="utf-8")
    result = build_preview([source], BatchOptions(time_shift=timedelta(days=-120)), tmp_path / "stage")
    assert result.report.ready, (result.report.findings, result.report.files)
    file = result.report.files[0]
    assert file.games == ("holdem", "omahahilo", "razz", "studhi", "studhilo")
    assert file.hands == 5
    output = (tmp_path / "stage" / "out" / file.output_name).read_text(encoding="utf-8")
    assert all(name not in output for name in PLAYERS)
    assert "9900000001" not in output
    assert "88000000000" not in output
    assert source.read_text(encoding="utf-8") != output


def test_unknown_metadata_prevents_release(tmp_path):
    source = tmp_path / "private-source.txt"
    source.write_text(STUD_HI_HAND.replace("*** SUMMARY ***", "Requested by PRIVATE_MARKER\n*** SUMMARY ***"), encoding="utf-8")
    result = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert not result.report.ready
    assert "PRIVATE_MARKER" not in repr(result.report)
    assert not list((tmp_path / "stage" / "out").iterdir())


def test_changed_staged_rake_prevents_release(tmp_path, monkeypatch):
    transform = PokerStarsPolicy.transform

    def damaged(self, text, context, ordinal):
        result = transform(self, text, context, ordinal)
        assert result.text and "Total pot 60 | Rake 0" in result.text
        return replace(result, text=result.text.replace("Total pot 60 | Rake 0", "Total pot 60 | Rake 1"))

    monkeypatch.setattr(PokerStarsPolicy, "transform", damaged)
    source = tmp_path / "private.txt"
    source.write_text(HOLDEM_HAND, encoding="utf-8")
    result = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert not result.report.ready
    assert not list((tmp_path / "stage" / "out").iterdir())
    assert "integrity.copy_mismatch" in repr(result.report)


def test_removed_native_all_in_prevents_release(tmp_path, monkeypatch):
    transform = PokerStarsPolicy.transform

    def damaged(self, text, context, ordinal):
        result = transform(self, text, context, ordinal)
        assert result.text and " and is all-in" in result.text
        return replace(result, text=result.text.replace(" and is all-in", ""))

    monkeypatch.setattr(PokerStarsPolicy, "transform", damaged)
    source = tmp_path / "private.txt"
    history = HOLDEM_HAND.replace("Seat 3: Charlie (1500 in chips)", "Seat 3: Charlie (60 in chips)")
    source.write_text(history.replace("Charlie: bets 30", "Charlie: bets 30 and is all-in"), encoding="utf-8")
    result = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert not result.report.ready
    assert not list((tmp_path / "stage" / "out").iterdir())
    assert "native_actions" in repr(result.report)


def test_transcript_titles_must_link_to_the_next_tournament(tmp_path):
    other = "9900000002"
    second = HOLDEM_HAND.replace(TOURNAMENT_ID, other)
    valid = TRANSCRIPT_TITLE + "\n" + STUD_HI_HAND + "\n" + TRANSCRIPT_TITLE.replace(TOURNAMENT_ID, other) + "\n" + second
    assert not PokerStarsPolicy().scan(valid, 0).findings
    source = tmp_path / "private.txt"
    source.write_text(valid, encoding="utf-8")
    preview = build_preview([source], BatchOptions(), tmp_path / "valid-stage")
    assert preview.report.ready
    for text in (
        valid.replace(TRANSCRIPT_TITLE, TRANSCRIPT_TITLE.replace(TOURNAMENT_ID, other), 1),
        valid + "\n" + TRANSCRIPT_TITLE,
        TRANSCRIPT_TITLE + "\n" + valid,
    ):
        source = tmp_path / "private.txt"
        source.write_text(text, encoding="utf-8")
        result = build_preview([source], BatchOptions(), tmp_path / "stage")
        assert not result.report.ready
        assert not list((tmp_path / "stage" / "out").iterdir())
        assert TOURNAMENT_ID not in repr(result.report)


def test_transcript_numbers_are_local_ordinals(tmp_path):
    raw_number = "987654321987654"
    text = archived("\n\n\n".join((STUD_HI_HAND, HOLDEM_HAND)))
    text = text.replace("# 1 **************", f"# {raw_number} **************")
    text = text.replace("# 2 **************", f"# {raw_number} **************")
    source = tmp_path / "private.txt"
    source.write_text(text, encoding="utf-8")
    result = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert result.report.ready, (result.report.findings, result.report.files)
    output = (tmp_path / "stage" / "out" / result.report.files[0].output_name).read_text(encoding="utf-8")
    assert raw_number not in output
    assert "*********** # 1 **************" in output
    assert "*********** # 2 **************" in output


def test_duplicate_and_orphan_transcript_numbers_block_release(tmp_path):
    marker = "*********** # 987654321987654 **************"
    for text in (marker + "\n" + marker + "\n" + STUD_HI_HAND, STUD_HI_HAND + "\n" + marker):
        source = tmp_path / "private.txt"
        source.write_text(text, encoding="utf-8")
        result = build_preview([source], BatchOptions(), tmp_path / "stage")
        assert not result.report.ready
        assert not list((tmp_path / "stage" / "out").iterdir())
