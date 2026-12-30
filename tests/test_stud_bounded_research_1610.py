"""Compare existing Stud first-in rates using bounded and individual reads."""

import json
import os
import platform
import re
import time
import tracemalloc
from decimal import Decimal
from pathlib import Path

import pytest

from fpdb_3_legacy.fixed_limit_eligibility import FixedLimitRules
from fpdb_3_legacy.research_hand_batch import BatchHandLoader
from fpdb_3_legacy.research_stud_first_in import (
    stud_first_in_for_hand,
    summarize_stud_first_in_from_ids,
)

FIXTURES = Path(__file__).parent / "fixtures" / "hands" / "pokerstars"
SOURCES = (
    "stud/7stud.txt", "stud/razz.txt", "draw/triple_draw.txt",
    "review/plo_3bet_6max.txt", "review/nl_3bet_6max.txt",
)


def _rules(hand):
    size, bring_in = (
        (Decimal("1"), Decimal(".25"))
        if hand.gametype["category"] == "studhi" else (Decimal(".04"), Decimal(".02"))
    )
    return {0: FixedLimitRules(size, 4, stud_bring_in=bring_in, rule_provenance="fixture control")}


def _populate(importer, db, tmp_path, sources=SOURCES, count=130):
    sources = [(FIXTURES / path).read_text(encoding="utf-8").strip() for path in sources]
    hands = []
    for index in range(count):
        source = sources[index % len(sources)]
        hands.append(re.sub(r"(?<=#)\d+", str(98_200_000_000 + index), source, count=1))
    path = tmp_path / "interleaved.txt"
    path.write_text("\n\n".join(hands) + "\n", encoding="utf-8")
    importer.addImportFile(str(path), "PokerStars")
    assert importer.runImport()[0] == len(hands)
    cursor = db.get_cursor()
    cursor.execute("SELECT id FROM Hands ORDER BY id")
    return tuple(int(row[0]) for row in cursor.fetchall())


@pytest.mark.parametrize("variant", ["studhi", "razz"])
def test_stud_summary_matches_individual_across_lots(importer, fresh_db, tmp_path, variant):
    ids = _populate(importer, fresh_db, tmp_path)
    ids = (*ids[2:], *ids[:2])
    result = summarize_stud_first_in_from_ids(fresh_db, ids, variant=variant, rules_for_hand=_rules)
    baseline = summarize_stud_first_in_from_ids(
        fresh_db, ids, variant=variant, rules_for_hand=_rules, use_batch=False
    )
    assert result.rates == baseline.rates and variant in result.rates
    assert result.diagnostics["matched_hands"] == baseline.diagnostics["matched_hands"] == 26
    assert result.diagnostics["batch_enabled"]
    assert result.diagnostics["batch_queries"]["get_gameinfo_from_hid"] == 2
    assert result.diagnostics["batch_queries"]["handActions"] == 2
    assert result.diagnostics["fallbacks"] == [
        {"operation": "family", "reason": "unsupported_variant", "count": 104}
    ]


def test_stud_public_context_matches_individual_and_does_not_use_later_cards(importer, fresh_db, tmp_path):
    from fpdb_3_legacy.Hand import hand_factory

    ids = _populate(importer, fresh_db, tmp_path)
    loader = BatchHandLoader(
        fresh_db, ids, batch_size=3, allowed_variants=frozenset({"razz"}), required_limit_type="fl"
    )
    for hand_id in ids[1::5]:
        actual = loader(hand_id)
        expected = hand_factory(hand_id, fresh_db.config, fresh_db)
        assert actual.actions == expected.actions
        assert actual.handid == expected.handid
        ledger = stud_first_in_for_hand(actual, rules_by_street=_rules(actual))
        assert ledger == stud_first_in_for_hand(expected, rules_by_street=_rules(expected))
        actual.holecards.setdefault("RIVER", {})["Player1"] = (["As"], [])
        assert ledger == stud_first_in_for_hand(actual, rules_by_street=_rules(actual))
    assert loader.read_counts["handActions"] > 1


def test_small_and_unsupported_stud_requests(importer, fresh_db, tmp_path):
    ids = _populate(importer, fresh_db, tmp_path, count=5)
    result = summarize_stud_first_in_from_ids(fresh_db, ids[:3], variant="studhi")
    assert not result.diagnostics["batch_enabled"]
    assert result.diagnostics["matched_hands"] == 1
    with pytest.raises(ValueError, match="Stud High and Razz"):
        summarize_stud_first_in_from_ids(fresh_db, ids, variant="studhilo")


def test_stud_request_restart_observes_source_edits(importer, fresh_db, tmp_path):
    ids = _populate(importer, fresh_db, tmp_path, sources=(SOURCES[1],), count=2)

    def ledger():
        loader = BatchHandLoader(fresh_db, ids, allowed_variants=frozenset({"razz"}))
        hand = loader(ids[0])
        return stud_first_in_for_hand(hand, rules_by_street=_rules(hand))

    before = ledger()
    cursor = fresh_db.get_cursor()
    cursor.execute("UPDATE HandsPlayers SET card3 = 0 WHERE handId = ?", (ids[0],))
    fresh_db.connection.commit()
    after = ledger()
    assert before != after


def test_unsupported_limit_uses_individual_fallback(importer, fresh_db, tmp_path):
    ids = _populate(importer, fresh_db, tmp_path, sources=(SOURCES[0],), count=2)
    loader = BatchHandLoader(
        fresh_db, ids, allowed_variants=frozenset({"studhi"}), required_limit_type="nl"
    )
    assert loader(ids[0]) is not None
    assert loader.fallback_counts == {("family", "unsupported_limit"): 1}


def check_stud_server(db, importer, tmp_path):
    """Run after the disposable server's SQL parity checks."""
    ids = _populate(importer, db, tmp_path, sources=SOURCES[:2], count=40)
    for variant in ("studhi", "razz"):
        batch = summarize_stud_first_in_from_ids(db, ids, variant=variant, rules_for_hand=_rules)
        individual = summarize_stud_first_in_from_ids(
            db, ids, variant=variant, rules_for_hand=_rules, use_batch=False
        )
        assert batch.rates == individual.rates
        assert batch.diagnostics["matched_hands"] == 20
        assert batch.diagnostics["batch_queries"]["handActions"] == 1


@pytest.mark.skipif(not os.environ.get("FPDB_STUD_BATCH_BENCHMARK"), reason="opt-in timing run")
@pytest.mark.parametrize(("variant", "fixture"), [("studhi", SOURCES[0]), ("razz", SOURCES[1])])
def test_stud_batch_benchmark(importer, fresh_db, tmp_path, variant, fixture):
    ids = _populate(importer, fresh_db, tmp_path, (fixture,))
    results = {}
    rates = None
    for mode in ("individual", "batch"):
        tracemalloc.start()
        start = time.perf_counter()
        result = summarize_stud_first_in_from_ids(
            fresh_db, ids, variant=variant, rules_for_hand=_rules, use_batch=mode == "batch"
        )
        elapsed = time.perf_counter() - start
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        if rates is None:
            rates = result.rates
        else:
            assert result.rates == rates
        results[mode] = {
            "seconds": round(elapsed, 3), "python_peak_bytes": peak,
            "batch_queries": result.diagnostics["batch_queries"],
            "fallbacks": result.diagnostics["fallbacks"],
        }
    print("STUD_BATCH_BENCHMARK " + json.dumps({
        "variant": variant, "hands": len(ids), "backend": "sqlite",
        "python": platform.python_version(), "os": platform.platform(),
        "tracemalloc": True, "results": results,
    }, sort_keys=True))
