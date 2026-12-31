"""Paired synthetic history imports on separate disposable databases.

The left input models a site-format export from PT4. It is not a native
PT4 database or a proof of PT4 statistical definitions.
"""

import csv

import pytest

from tools import pt4_audit_pipeline
from tools.pt4_audit_pipeline import import_disposable
from tools.pt4_differential_audit import MetricSpec, compare_player_hand_rows
from tools.pt4_fresh_export import export_fresh_fpdb

# Independently written representations of the same fictional hand.
PT4_EXPORT = """PokerStars Hand #99000000211: Hold'em No Limit ($0.05/$0.10 USD) - 2020/01/02 12:00:00 ET
Table 'Synthetic Pair' 2-max Seat #1 is the button
Seat 1: Alpha ($10 in chips)
Seat 2: Beta ($10 in chips)
Alpha: posts small blind $0.05
Beta: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Alpha [7c 2d]
Alpha: raises $0.20 to $0.30
Beta: folds
Uncalled bet ($0.20) returned to Alpha
Alpha collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0
Seat 1: Alpha collected ($0.20)
Seat 2: Beta folded before Flop
"""

ARCHIVE = """PokerStars Game #99000000211: Hold'em No Limit ($0.05/$0.10 USD) - 2020/01/02 12:00:00 ET
Table 'Synthetic Pair' 2-max Seat #1 is the button
Seat 1: Alpha ($10 in chips)
Seat 2: Beta ($10 in chips)
Alpha: posts small blind $0.05
Beta: posts big blind $0.10
*** HOLE CARDS ***
Dealt to Alpha [7c 2d]
Alpha: raises $0.20 to $0.30
Beta: folds
Uncalled bet ($0.20) returned to Alpha
Alpha collected $0.20 from pot
*** SUMMARY ***
Total pot $0.20 | Rake $0
Seat 1: Alpha collected ($0.20)
Seat 2: Beta folded before Flop
"""


def _export_rows(database, output, hands):
    export_fresh_fpdb(database, output, expected_hands=hands)
    with (output / "fpdb-handsplayers-private.csv").open(newline="", encoding="utf-8") as stream:
        return [
            {**row, "hand_anon": f"{row['site_name']}:{row['siteHandNo']}", "player_anon": row["player_name"]}
            for row in csv.DictReader(stream)
        ]


def test_paired_synthetic_imports_preserve_overlap_and_exclusions(tmp_path):
    exported, archived = tmp_path / "export", tmp_path / "archive"
    exported.mkdir()
    archived.mkdir()
    (exported / "one.txt").write_text(PT4_EXPORT, encoding="utf-8")
    (exported / "duplicate.txt").write_text(PT4_EXPORT, encoding="utf-8")
    (exported / "export-only.txt").write_text(PT4_EXPORT.replace("99000000211", "99000000212"), encoding="utf-8")
    (exported / "rejected.txt").write_text("This is not a hand history.\n", encoding="utf-8")
    (archived / "one.txt").write_text(ARCHIVE, encoding="utf-8")
    (archived / "archive-only.txt").write_text(ARCHIVE.replace("99000000211", "99000000213"), encoding="utf-8")

    left = import_disposable(exported, tmp_path / "export-db", "auto", "original", 1)
    right = import_disposable(archived, tmp_path / "archive-db", "auto", "original", 1)
    assert left["persisted_hands"] == right["persisted_hands"] == 2
    assert left["persisted_handsplayers"] == right["persisted_handsplayers"] == 4
    assert left["import_return"]["duplicates"] == 1
    assert left["rejected_file_count"] == 1
    assert right["rejected_file_count"] == 0
    assert left["foreign_key_violations"] == right["foreign_key_violations"] == 0

    left_rows = _export_rows(tmp_path / "export-db" / "fpdb.sqlite3", tmp_path / "left-counters", 2)
    right_rows = _export_rows(tmp_path / "archive-db" / "fpdb.sqlite3", tmp_path / "right-counters", 2)
    metrics = {
        "vpip": MetricSpec("vpip_done", "vpip_done", "vpip_opp", "vpip_opp", "EQUIVALENT_WITH_FILTERS"),
        "pfr": MetricSpec("pfr_done", "pfr_done", "pfr_opp", "pfr_opp", "EQUIVALENT_WITH_FILTERS"),
    }
    comparisons, findings = compare_player_hand_rows(left_rows, right_rows, metrics)
    assert len(comparisons) == 4  # two players, two metrics on the shared hand
    assert all(
        row.event_status == "VERIFIED_MATCH" and row.opportunity_status == "VERIFIED_MATCH" for row in comparisons
    )
    assert len(findings) == 4  # two players on each source-only hand
    assert {finding.source_side for finding in findings} == {"pt4", "fpdb"}
    assert all(finding.verdict == "CORPUS_MISMATCH" for finding in findings)

    shared = {row["player_anon"]: row for row in left_rows if row["hand_anon"] == "PokerStars.COM:99000000211"}
    assert {
        player: tuple(row[key] for key in ("vpip_done", "vpip_opp", "pfr_done", "pfr_opp"))
        for player, row in shared.items()
    } == {"Alpha": ("1", "1", "1", "1"), "Beta": ("0", "1", "0", "1")}

    # Swapping two events preserves the total but must fail per-player matching.
    changed = [dict(row) for row in right_rows]
    for row in changed:
        if row["hand_anon"] == "PokerStars.COM:99000000211":
            row["pfr_done"] = "0" if row["player_anon"] == "Alpha" else "1"
    swapped, _ = compare_player_hand_rows(left_rows, changed, metrics)
    assert sum(row.discrepancy_class == "EVENT_COUNTER_MISMATCH" for row in swapped) == 2


def test_truncated_history_is_not_complete_coverage(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    # A recognized header and actions without the hand summary are incomplete.
    (source / "truncated.txt").write_text(PT4_EXPORT.split("*** SUMMARY ***")[0], encoding="utf-8")
    result = import_disposable(source, tmp_path / "db", "auto", "original", 1)
    assert result["source_file_count"] == 1
    assert result["status"] == "incomplete-file-coverage"


def test_exact_duplicate_requires_content_verification(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    for name in ("first.txt", "duplicate.txt"):
        (source / name).write_text(PT4_EXPORT, encoding="utf-8")
    result = import_disposable(source, tmp_path / "db", "auto", "original", 1)
    assert result["import_return"] == {"stored": 1, "duplicates": 1, "partial": 0, "skipped": 0, "errors": 0}
    assert result["persisted_hands"] == 1
    assert result["foreign_key_violations"] == 0
    assert result["status"] == "duplicate-content-unverified"


@pytest.mark.parametrize(
    ("counts", "rejected", "persisted", "fk"),
    [
        ([1, 0, 1, 0, 0], 0, 1, 0),  # partial
        ([1, 0, 0, 1, 0], 0, 1, 0),  # skipped
        ([1, 0, 0, 0, 1], 0, 1, 0),  # error
        ([1, 0, 0, 0, 0], 1, 1, 0),  # rejected file
        ([1, 0, 0, 0, 0], 0, 2, 0),  # persisted count mismatch
        ([1, 0, 0, 0, 0], 0, 1, 1),  # foreign key violation
        ([0, 0, 0, 0, 0], 0, 0, 0),  # no persisted hands
    ],
)
def test_incomplete_import_accounting(tmp_path, monkeypatch, counts, rejected, persisted, fk):
    source = tmp_path / "source"
    source.mkdir()
    (source / "one.txt").write_text(PT4_EXPORT, encoding="utf-8")
    monkeypatch.setattr(pt4_audit_pipeline, "_run_import_files", lambda *_: (counts, rejected))
    monkeypatch.setattr(pt4_audit_pipeline, "_read_disposable_counts", lambda *_: (persisted, 0, 1, fk))
    result = import_disposable(source, tmp_path / "db", "auto", "original", 1)
    assert result["status"] == "incomplete-file-coverage"
    assert result["persisted_hands"] == persisted
    assert result["foreign_key_violations"] == fk
    assert list(result["import_return"].values()) == counts


def test_conflicting_duplicate_is_not_certified_in_either_order(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    alternate = PT4_EXPORT.replace("Alpha: raises $0.20 to $0.30", "Alpha: calls $0.05")
    (source / "first.txt").write_text(PT4_EXPORT, encoding="utf-8")
    (source / "second.txt").write_text(alternate, encoding="utf-8")
    for order in ("original", "reverse"):
        result = import_disposable(source, tmp_path / order, "auto", order, 1)
        assert result["import_return"]["duplicates"] == 0
        assert result["import_return"]["partial"] == 1
        assert result["status"] == "incomplete-file-coverage"


def test_mixed_summary_does_not_count_as_a_hand(tmp_path):
    from tests.test_pokertracker_export_format import SUMMARY

    source = tmp_path / "source"
    source.mkdir()
    (source / "hands.txt").write_text(PT4_EXPORT, encoding="utf-8")
    (source / "summary.txt").write_text(SUMMARY.format(site="GG Poker"), encoding="utf-8")
    result = import_disposable(source, tmp_path / "db", "auto", "original", 1)
    assert result["persisted_hands"] == 1
    assert result["imported_summary_count"] == 1
    assert not result["return_vs_persisted_mismatch"]
    assert result["status"] == "summary-content-unverified"
