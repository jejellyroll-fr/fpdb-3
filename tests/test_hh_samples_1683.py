"""Built-in learning samples use the same validated contributor pipeline."""

from copy import deepcopy

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_batch.contracts import BatchOptions
from fpdb_3_legacy.hh_batch.engine import build_preview
from fpdb_3_legacy.hh_copy_validation import compare_pokerstars_copies
from fpdb_3_legacy.hh_samples import AMBIGUOUS, EIGHT_GAME, HORSE
from fpdb_3_legacy.parser_registry import get_parser_class


def test_samples_use_real_identity_and_integrity_checks(tmp_path):
    for index, (text, ready) in enumerate(((HORSE, True), (EIGHT_GAME, True), (AMBIGUOUS, False))):
        source = tmp_path / f"sample-{index}.txt"
        source.write_text(text, encoding="utf-8")
        preview = build_preview([source], BatchOptions(), tmp_path / f"stage-{index}")
        assert preview.report.ready is ready
        if ready:
            assert preview.hero == "Charlie"
            assert len(set(preview.mapping["names"].values())) == 3
            assert preview.mapping["names"]["Charlie"] == "Hero"
        if index == 1:
            assert preview.report.files[0].games == ("27_3draw", "holdem")
        if not ready:
            assert "identity.ambiguous_hero" in {finding.code for finding in preview.report.findings}
        assert source.read_text(encoding="utf-8") == text


def test_native_draw_ledger_detects_missing_pat_and_changed_order(tmp_path):
    source = tmp_path / "draw.txt"
    source.write_text(EIGHT_GAME, encoding="utf-8")
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), source)
    original = parsed.hands[0]
    assert original.gametype["category"] == "27_3draw"
    for old, new in (("Alice: stands pat\n", ""), ("Bob: discards 2 cards", "Bob: discards 1 card")):
        changed = deepcopy(original)
        assert old in changed.handText
        changed.handText = changed.handText.replace(old, new, 1)
        comparison = compare_pokerstars_copies([original], [changed])
        assert "native_draws" in {item.field for item in comparison.differences}
