"""Read-only tournament audit contracts, including ambiguous and zero amounts."""

import sqlite3
from contextlib import closing

import pytest

from tools.audit_ipoker_results_1661 import audit, financials, fingerprint, open_snapshot


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "snapshot.sqlite3"
    with closing(sqlite3.connect(path)) as db:
        db.executescript("""
            CREATE TABLE Sites(id INTEGER, name TEXT);
            CREATE TABLE Players(id INTEGER, siteId INTEGER, name TEXT);
            CREATE TABLE TourneyTypes(id INTEGER, siteId INTEGER, buyin INTEGER, fee INTEGER, currency TEXT);
            CREATE TABLE Tourneys(id INTEGER, tourneyTypeId INTEGER, siteTourneyNo INTEGER);
            CREATE TABLE TourneysPlayers(id INTEGER, tourneyId INTEGER, playerId INTEGER, entryId INTEGER,
                                         rank INTEGER, winnings INTEGER, winningsCurrency TEXT);
            INSERT INTO Sites VALUES (1,'iPoker'),(2,'Other');
            INSERT INTO Players VALUES (1,1,'Hero'),(2,2,'Hero');
            INSERT INTO TourneyTypes VALUES (1,1,550,0,'USD'),(2,2,500,50,'USD');
            INSERT INTO Tourneys VALUES (1,1,123),(2,1,124),(3,2,123);
            INSERT INTO TourneysPlayers VALUES (1,1,1,NULL,8,11392,'USD'),
                                             (2,2,1,NULL,1,0,'USD'),(3,3,2,NULL,8,0,'USD');
        """)
        db.commit()
    return path


def evidence():
    return {"site": "iPoker", "tournament": "123", "player": "Hero", "entry_id": None,
            "rank": 8, "buyin": 500, "fee": 50, "entry_currency": "USD",
            "prize": 11392, "prize_currency": "USD", "entry_count": 1, "extra_cost": 0,
            "other_awards": 0, "total_cost": 550, "total_awards": 11392,
            "roi_currency": "USD", "costs_complete": True, "awards_complete": True}


def test_read_only_fee_split_deduplication_and_shared_type(snapshot):
    before = fingerprint(snapshot)
    with closing(open_snapshot(snapshot)) as db:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            db.execute("DELETE FROM Tourneys")
        report = audit(db, [evidence(), evidence()])
    assert fingerprint(snapshot) == before
    assert report["counts"] == {"different": 1, "unchanged": 0, "unresolved": 0}
    finding = report["findings"][0]
    assert finding["evidence_records"] == 2 and finding["shared_tournaments"] == 2
    assert finding["differences"]["buyin"]["delta_minor"] == -50
    assert finding["differences"]["fee"]["delta_minor"] == 50
    assert report["comparable_profit_deltas"]["USD"]["profit_delta"] == 0
    assert report["comparable_profit_deltas"]["USD"]["entries"] == 1


def test_conflicting_missing_and_ambiguous_evidence(snapshot):
    with closing(sqlite3.connect(snapshot)) as db:
        db.execute("INSERT INTO TourneysPlayers VALUES (4,1,1,NULL,8,11392,'USD')")
        db.commit()
    with closing(open_snapshot(snapshot)) as db:
        assert audit(db, [evidence()])["findings"][0]["reason"] == "ambiguous_match"
        assert audit(db, [evidence(), {**evidence(), "prize": 0}])["findings"][0]["reason"] == "conflicting_evidence"
        assert audit(db, [{**evidence(), "entry_id": 2}])["findings"][0]["reason"] == "missing_match"


def test_unknown_is_not_zero_and_incomplete_roi_is_excluded(snapshot):
    with closing(open_snapshot(snapshot)) as db:
        item = {**evidence(), "prize": None, "costs_complete": False}
        finding = audit(db, [item])["findings"][0]
        assert finding["outcome"] == "different"  # the fee split is still proven
        assert "prize" in finding["unknown_fields"]
        assert finding["financials"]["excluded_reason"] == "incomplete_costs_or_awards"
        assert finding["financials"]["stored_roi"] is None
        zero = {**evidence(), "tournament": "124", "rank": 1, "buyin": 550, "fee": 0, "prize": 0}
        assert audit(db, [zero])["findings"][0]["outcome"] == "unchanged"


def test_roi_excludes_mixed_units_and_inconsistent_totals():
    stored = {"buyin": 500, "fee": 50, "prize": 11392, "entry_currency": "USD", "prize_currency": "USD"}
    assert financials({**evidence(), "roi_currency": "PTS"}, stored)["excluded_reason"] == "incompatible_currency"
    assert financials({**evidence(), "total_cost": 1}, stored)["excluded_reason"] == "inconsistent_components"
    assert financials({**evidence(), "total_cost": 0}, stored)["excluded_reason"] == "missing_or_nonpositive_cost"
    assert financials({**evidence(), "prize": None, "total_cost": 1}, stored)["excluded_reason"] == "inconsistent_components"
    assert financials({**evidence(), "buyin": None, "total_awards": 1}, stored)["excluded_reason"] == "inconsistent_components"


def test_numbered_and_unnumbered_evidence_share_one_entry(snapshot):
    with closing(sqlite3.connect(snapshot)) as db:
        db.execute("UPDATE TourneysPlayers SET entryId=1 WHERE id=1")
        db.commit()
    with closing(open_snapshot(snapshot)) as db:
        report = audit(db, [evidence(), {**evidence(), "entry_id": 1}])
        assert report["counts"]["different"] == 1
        assert report["comparable_profit_deltas"]["USD"]["entries"] == 1
        conflict = audit(db, [evidence(), {**evidence(), "entry_id": 1, "prize": 0}])
        assert conflict["findings"][0]["reason"] == "conflicting_evidence"


def test_snapshot_with_sidecars_is_refused(snapshot):
    snapshot.with_name(snapshot.name + "-wal").touch()
    with pytest.raises(ValueError, match="sidecars"):
        open_snapshot(snapshot)


def test_unnumbered_evidence_does_not_match_a_later_entry(snapshot):
    with closing(sqlite3.connect(snapshot)) as db:
        db.execute("UPDATE TourneysPlayers SET entryId=2 WHERE id=1")
        db.commit()
    with closing(open_snapshot(snapshot)) as db:
        assert audit(db, [evidence()])["findings"][0]["reason"] == "unverified_entry"
