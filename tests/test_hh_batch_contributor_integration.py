"""Exercise the existing batch service with synthetic mixed-game transcripts."""

from copy import copy
from datetime import timedelta

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_batch.contracts import BatchOptions
from fpdb_3_legacy.hh_batch.engine import build_preview
from fpdb_3_legacy.hh_batch.policy_pokerstars import PokerStarsPolicy
from fpdb_3_legacy.hh_copy_validation import compare_pokerstars_copies
from fpdb_3_legacy.parser_registry import get_parser_class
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


def test_split_showdown_copy_preserves_native_awards_and_blocks_free_text(tmp_path):
    prefix = OMAHA_HILO_HAND.split("*** FLOP ***", 1)[0]
    showdown = (
        "*** FLOP *** [3c 4d 9s]\nCharlie: bets 40\nDavid: calls 40\n"
        "*** TURN *** [3c 4d 9s] [Ts]\nCharlie: checks\nDavid: checks\n"
        "*** RIVER *** [3c 4d 9s Ts] [Kd]\nCharlie: checks\nDavid: checks\n"
        "*** SHOW DOWN ***\nCharlie: shows [Ah 2h Kc Qs] (HI: pair of Kings; LO: 9,4,3,2,A)\n"
        "David: shows [Ad 5d 6c 7c] (HI: high card King; LO: 7,6,5,4,3)\n"
        "Charlie collected 80 from pot\nDavid collected 80 from pot\n"
        "*** SUMMARY ***\nTotal pot 160 | Rake 0\nBoard [3c 4d 9s Ts Kd]\n"
        "Seat 1: Alice folded before Flop (didn't bet)\n"
        "Seat 2: Bob (button) folded before Flop (didn't bet)\n"
        "Seat 3: Charlie (small blind) showed [Ah 2h Kc Qs] and won (80) with HI: pair of Kings; LO: 9,4,3,2,A\n"
        "Seat 4: David (big blind) showed [Ad 5d 6c 7c] and won (80) with HI: high card King; LO: 7,6,5,4,3\n"
        "Seat 5: Emma folded before Flop (didn't bet)\n"
    )
    source = tmp_path / "private.txt"
    source.write_text(prefix + showdown, encoding="utf-8")
    preview = build_preview([source], BatchOptions(), tmp_path / "stage")
    assert preview.report.ready, preview.report
    output = (tmp_path / "stage" / "out" / preview.report.files[0].output_name).read_text(encoding="utf-8")
    assert "Charlie" not in output and "David" not in output
    assert "LO: 7,6,5,4,3" in output
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), source)
    (original,) = parsed.hands
    assert compare_pokerstars_copies([original], [original]).matches
    changed = copy(original)
    changed.handText = original.handText.replace("Charlie collected 80", "Charlie collected 79").replace(
        "David collected 80", "David collected 81"
    )
    assert not compare_pokerstars_copies([original], [changed]).matches
    changed.handText = original.handText.replace("LO: 7,6,5,4,3", "LO: 8,6,5,4,3")
    assert not compare_pokerstars_copies([original], [changed]).matches
    for bad in (showdown.replace("pair of Kings", "private SECRET"), showdown.replace("won (80)", "won (79)", 1)):
        source.write_text(prefix + bad, encoding="utf-8")
        rejected = build_preview([source], BatchOptions(), tmp_path / "rejected")
        assert not rejected.report.ready
        assert not list((tmp_path / "rejected" / "out").iterdir())
