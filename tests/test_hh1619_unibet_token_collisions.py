"""Synthetic account-token collision controls for #1632."""

import json

import pytest

from fpdb_3_legacy.anonymize_hh import Anonymizer, Mapping, anonymize_text, run


def test_source_equal_to_first_generated_token_is_replaced():
    source = "0000000000000001"
    text = f"1: Synthetic[Unibet_{source}] finished\n"
    rewritten, leftovers = anonymize_text(text, "Unibet", ["Synthetic"], hero="Synthetic")
    assert source not in rewritten
    assert "Synthetic" not in rewritten
    assert "Unibet_" in rewritten
    assert leftovers == []


def test_batch_reservation_prevents_future_source_alias_overlap():
    mapping = Mapping()
    sources = ["deadbeefdeadbeef", "0000000000000001", "00000000"]
    mapping.reserve_tokens(sources)
    for source in sources:
        mapping.add_token(source, "{:016x}")
    assert len(set(mapping.tokens.values())) == 3
    assert all(
        source.casefold() not in alias.casefold() and alias.casefold() not in source.casefold()
        for source in sources for alias in mapping.tokens.values()
    )
    anonymizer = Anonymizer.__new__(Anonymizer)
    anonymizer.mapping = mapping
    original = " ".join(f"Unibet_{source}" for source in sources)
    rewritten = anonymizer.rewrite(original)
    assert anonymizer.leftovers(rewritten) == []
    assert anonymizer.leftovers(original) == sources


@pytest.mark.parametrize("tokens", [
    {"0000000000000001": "0000000000000001"},
    {"deadbeef": "00000000deadbeef"},
    {"deadbeef": "0000000000000001", "cafebabe": "0000000000000001"},
    {"deadbeef": "0000000000000001", "0000000000000001": "0000000000000002"},
])
def test_unsafe_saved_token_mappings_are_rejected(tmp_path, tokens):
    path = tmp_path / "map.json"
    path.write_text(json.dumps({"names": {}, "tokens": tokens}), encoding="utf-8")
    with pytest.raises(ValueError, match="token"):
        Mapping.load(path)


def test_later_source_conflicting_with_saved_alias_fails_closed():
    mapping = Mapping()
    mapping.add_token("deadbeefdeadbeef", "{:016x}")
    with pytest.raises(ValueError, match="overlaps"):
        mapping.add_token("0000000000000001", "{:016x}")
    assert mapping.tokens == {"deadbeefdeadbeef": "0000000000000001"}


def test_leftover_scan_never_exempts_source_token():
    anonymizer = Anonymizer.__new__(Anonymizer)
    anonymizer.mapping = Mapping(tokens={"0000000000000001": "0000000000000001"})
    assert anonymizer.leftovers("Unibet_0000000000000001") == ["0000000000000001"]


def test_late_account_token_marks_hero_before_plain_ranking(tmp_path):
    plain, tagged = tmp_path / "plain.txt", tmp_path / "tagged.txt"
    plain.write_text("1: Synthetic finished\n", encoding="utf-8")
    text = "1: Synthetic[Unibet_deadbeefdeadbeef] finished\n"
    tagged.write_text(text, encoding="utf-8")
    out = tmp_path / "out"

    run("Unibet", [plain, tagged], out, tmp_path / "mapping.json")

    assert (out / plain.name).read_text(encoding="utf-8") == "1: Hero finished\n"
    masked = (out / tagged.name).read_text(encoding="utf-8")
    assert masked.startswith("1: Hero[Unibet_")
    assert "deadbeefdeadbeef" not in masked
    assert anonymize_text(text, "Unibet", ["Synthetic"]) == (masked, [])
