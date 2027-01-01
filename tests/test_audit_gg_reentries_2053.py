"""Read-only historical previews use synthetic evidence and databases only."""

import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from tests.test_gg_reentries_2053 import import_summary, summary_text
from tools.audit_gg_reentries_2053 import audit
from tools.audit_ipoker_results_1661 import fingerprint, open_snapshot


def evidence(**changes):
    return {"tournament": "900000034", "player": "Hero", "paid_entries": 3, "buyin": 1000,
            "fee": 100, "currency": "USD", "prize": 3000, "prize_currency": "USD",
            "rank": 2, "standard_entries_only": True, **changes}


@pytest.fixture
def snapshot(tmp_path):
    config, _ = import_summary(tmp_path, summary_text(2))
    from fpdb_3_legacy.Database import Database

    db = Database(config)
    try:
        path = Path(db.get_cursor().execute("PRAGMA database_list").fetchone()[2])
    finally:
        db.close_connection()
    return path


def test_real_import_and_legacy_single_entry_preview(snapshot):
    # Simulate the old projection in a synthetic database before taking the snapshot.
    with closing(sqlite3.connect(snapshot)) as connection:
        connection.execute("DELETE FROM TourneysPlayers WHERE entryId > 1")
        connection.commit()
    before = fingerprint(snapshot)
    with closing(open_snapshot(snapshot)) as connection:
        report = audit(connection, [evidence(), evidence()])
        with pytest.raises(sqlite3.OperationalError):
            connection.execute("DELETE FROM TourneysPlayers")
    assert fingerprint(snapshot) == before
    assert report["counts"] == {"different": 1, "unchanged": 0, "unresolved": 0}
    finding, = report["findings"]
    assert finding["evidence_records"] == 2
    assert finding["differences"]["paid_entries"] == {"stored": 1, "expected": 3}
    assert finding["profit_delta_minor"] == -2200
    assert report["profit_delta_minor_by_currency"] == {"USD": -2200}
    assert "Hero" not in json.dumps(report)


def test_matching_unknown_conflicting_and_missing(snapshot):
    with closing(open_snapshot(snapshot)) as connection:
        assert audit(connection, [evidence()])["counts"]["unchanged"] == 1
        finding, = audit(connection, [evidence(prize=None)])["findings"]
        assert finding["outcome"] == "unresolved"
        assert finding["profit_delta_minor"] is None
        finding, = audit(connection, [evidence(), evidence(paid_entries=2)])["findings"]
        assert finding["reason"] == "conflicting_evidence"
        finding, = audit(connection, [evidence(tournament="123")])["findings"]
        assert finding["reason"] == "missing_match"
        finding, = audit(connection, [evidence(prize_currency="C$")])["findings"]
        assert finding["profit_delta_minor"] is None
        finding, = audit(connection, [evidence(standard_entries_only=False)])["findings"]
        assert finding["profit_delta_minor"] is None


def test_equivalent_tournament_ids_are_one_observation(snapshot):
    with closing(open_snapshot(snapshot)) as connection:
        report = audit(connection, [evidence(), evidence(tournament="0900000034"), evidence(tournament=900000034)])
    assert len(report["findings"]) == 1
    assert report["findings"][0]["outcome"] == "unchanged"
    assert report["findings"][0]["evidence_records"] == 3


@pytest.mark.parametrize("changes", [{"paid_entries": 0}, {"fee": True}, {"standard_entries_only": 1},
                                     {"tournament": "-1"}, {"rank": -1}])
def test_invalid_evidence_is_rejected(snapshot, changes):
    with closing(open_snapshot(snapshot)) as connection, pytest.raises(ValueError):
        audit(connection, [evidence(**changes)])


def test_ambiguous_gap_and_ko_do_not_produce_financial_delta(snapshot):
    with closing(sqlite3.connect(snapshot)) as connection:
        connection.execute("UPDATE TourneyTypes SET knockout=1")
        connection.commit()
    with closing(open_snapshot(snapshot)) as connection:
        finding, = audit(connection, [evidence()])["findings"]
        assert finding["profit_delta_minor"] is None
    with closing(sqlite3.connect(snapshot)) as connection:
        connection.execute("DELETE FROM TourneysPlayers WHERE entryId=2")
        connection.commit()
    with closing(open_snapshot(snapshot)) as connection:
        finding, = audit(connection, [evidence()])["findings"]
        assert finding["reason"] == "ambiguous_match"


def test_cli_and_sidecar_rejection(snapshot, tmp_path):
    source = tmp_path / "evidence.json"
    source.write_text(json.dumps([evidence()]), encoding="utf-8")
    # The current interpreter runs a fixed module with separate path arguments.
    report = json.loads(subprocess.run(  # nosec B603  # nosemgrep
        [sys.executable, "-m", "tools.audit_gg_reentries_2053", "--snapshot", str(snapshot), "--evidence", str(source)],
        check=True, capture_output=True, text=True,
    ).stdout)
    assert report["counts"]["unchanged"] == 1
    Path(str(snapshot) + "-wal").touch()
    with pytest.raises(ValueError, match="sidecars"):
        open_snapshot(snapshot)
