"""Exercise structured split-showdown copies through the batch service."""

from copy import copy

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_batch.contracts import BatchOptions
from fpdb_3_legacy.hh_batch.engine import build_preview
from fpdb_3_legacy.hh_copy_validation import compare_pokerstars_copies
from fpdb_3_legacy.hh_stars_showdown import safe_split_show_action, split_summary_amount
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers.hh_synthetic import OMAHA_HILO_HAND


def test_native_deuces_showdown_description():
    description = "HI: a full house, Sixes full of Deuces"
    assert safe_split_show_action(f"shows [6h 5s 6c 2s 2h 9s 6d] ({description})")
    assert split_summary_amount(f" showed [6h 5s 6c 2s 2h 9s 6d] and won (920) with {description}") == (True, "920")
    assert not safe_split_show_action("shows [6h 5s] (HI: private Deuces)")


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
