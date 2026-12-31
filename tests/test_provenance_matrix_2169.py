"""Independent synthetic expectations for room identity and eligibility."""

import itertools
from dataclasses import dataclass

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason, load_hand_provenance
from tests.test_stars_room_boundaries_2163 import history


@dataclass(frozen=True)
class Case:
    header: str
    declaration: SourceDeclaration | None
    owner: str
    reason: SourceReason
    eligible: bool
    currency: str = "USD"
    symbol: str = "$"


# These expectations are fixed independently of the parser's detection results.
CASES = (
    Case(
        "PokerStars",
        SourceDeclaration("PokerStars.COM", SourceKind.NATIVE),
        "PokerStars.COM",
        SourceReason.DECLARED,
        True,
    ),
    Case(
        "PokerStars",
        SourceDeclaration("PokerStars.FR", SourceKind.NATIVE),
        "PokerStars.FR",
        SourceReason.DECLARED,
        True,
        "EUR",
        "€",
    ),
    Case("PokerStars", None, "PokerStars.COM", SourceReason.COMPATIBILITY, False, "INR", "₹"),
    Case("PokerBros", None, "PokerBros", SourceReason.EXPLICIT, False),
    Case("PokerMaster", None, "PokerMaster", SourceReason.EXPLICIT, False),
)


def sample(case, number):
    return history(case.header, number).replace("$", case.symbol).replace("USD", case.currency)


def test_parser_order_and_currency_do_not_change_explicit_room(legacy_config):
    from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
    from fpdb_3_legacy.PokerStarsToFpdb import PokerStars

    inputs = [
        (history("PokerBros", 1001).replace("$", "€").replace("USD", "EUR"), "PokerBros"),
        (history("PokerMaster", 1002).replace("$", "₹").replace("USD", "INR"), "PokerMaster"),
        (history("PokerStars", 1003), "PokerStars.FR"),
    ]
    for order in itertools.permutations(inputs):
        parser = PokerStars(legacy_config, in_path="PokerStars.FR/synthetic.txt", autostart=False)
        for text, expected in order:
            assert parser.processHand(text).sitename == expected
            with pytest.raises(FpdbParseError):
                parser.processHand(history("MPLPoker", 1004))


@pytest.mark.parametrize("case", CASES, ids=["stars-com", "stars-fr-eur", "stars-inr-unknown", "bros", "master"])
def test_stored_identity_and_live_eligibility(case, tmp_path, importer, fresh_db, monkeypatch):
    import importlib

    module = importlib.import_module("fpdb_3_legacy.Importer")
    sent = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    monkeypatch.setattr(module, "ZMQSender", Sender)
    importer.callHud = True
    path = tmp_path / "synthetic.txt"
    path.write_text(sample(case, 1001), encoding="utf-8")
    assert importer.addImportFile(str(path), source_declaration=case.declaration)
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute(
            "SELECT h.id, s.name, h.sourceResolved FROM Hands h "
            "JOIN Gametypes g ON g.id=h.gametypeId JOIN Sites s ON s.id=g.siteId"
        )
        rows = cursor.fetchall()
        assert len(rows) == 1
        hand_id, owner, resolved = rows[0]
        assert owner == case.owner and bool(resolved) == case.eligible
        assert load_hand_provenance(fresh_db, hand_id).reason == case.reason
        assert sent == ([hand_id] if case.eligible else [])
        cursor.execute("SELECT COUNT(*) FROM HandsPlayers WHERE handId=?", (hand_id,))
        assert cursor.fetchone() == (2,)
        cursor.execute(
            "SELECT COUNT(*) FROM HandsPlayers hp JOIN Players p ON p.id=hp.playerId "
            "JOIN Hands h ON h.id=hp.handId JOIN Gametypes g ON g.id=h.gametypeId "
            "WHERE p.siteId<>g.siteId"
        )
        assert cursor.fetchone() == (0,)
        cursor.execute("SELECT COALESCE(SUM(n), 0) FROM HudCache")
        assert cursor.fetchone()[0] == (2 if case.eligible else 0)
    finally:
        cursor.close()


@pytest.mark.parametrize("room", ["MPLPoker", "SupremaPoker", "888Poker", "Hive Poker"])
def test_unsupported_headers_never_create_business_rows(room, tmp_path, importer, fresh_db):
    from tests.test_atomic_hand_admission_2166 import counts

    before = counts(fresh_db)
    path = tmp_path / "synthetic.txt"
    text = history(room, 1001)
    if room == "MPLPoker":
        text = text.replace("Hold'em No Limit", "5 Card Omaha Pot Limit")
    if room == "SupremaPoker":
        text = text.replace(
            "Hold'em No Limit ($0.05/$0.10 USD) -",
            "Tournament #987654321, $5.50+$0.50 USD Hold'em No Limit - Level I (10/20) -",
        )
    path.write_text(text, encoding="utf-8")
    if room == "MPLPoker":
        from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
        from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
        with pytest.raises(FpdbParseError, match="Unsupported explicit"):
            PokerStars(importer.config, in_path="synthetic.txt", autostart=False).processHand(text)
    if importer.addImportFile(str(path)):
        assert importer.runImport()[0] == 0
    assert counts(fresh_db) == before


@pytest.mark.parametrize("producer", ["PokerNow", "Chico"])
def test_converted_declaration_is_never_treated_as_native(producer, tmp_path, importer, fresh_db):
    from tests.test_atomic_hand_admission_2166 import counts

    before = counts(fresh_db)
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", 1001), encoding="utf-8")
    declaration = SourceDeclaration(producer, SourceKind.CONVERTED, producer=producer)
    assert importer.addImportFile(str(path), source_declaration=declaration)
    assert importer.runImport()[0] == 0
    assert importer.provenance_counts == {"conversion_requires_storage": 1}
    assert counts(fresh_db) == before


def test_erased_header_and_filename_cannot_establish_origin(tmp_path, importer, fresh_db):
    folder = tmp_path / "PokerStars.FR"
    folder.mkdir()
    path = folder / "native-EUR.txt"
    path.write_text(history("PokerStars", 1001).replace("PokerStars Hand", "Hand"), encoding="utf-8")
    if importer.addImportFile(str(path)):
        importer.runImport()
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, sourceResolved FROM Hands")
        rows = cursor.fetchall()
        assert all(not resolved for _, resolved in rows)
        for hand_id, _ in rows:
            assert not load_hand_provenance(fresh_db, hand_id).resolved
        cursor.execute("SELECT COALESCE(SUM(n), 0) FROM HudCache")
        assert cursor.fetchone() == (0,)
    finally:
        cursor.close()


@pytest.mark.parametrize("number", ["001001", str(2**63), "550e8400-e29b-41d4-a716-446655440001"])
def test_unrepresentable_identifiers_are_never_truncated(number, tmp_path, importer, fresh_db):
    from tests.test_atomic_hand_admission_2166 import counts

    before = counts(fresh_db)
    path = tmp_path / "synthetic.txt"
    path.write_text(history("PokerStars", number), encoding="utf-8")
    if importer.addImportFile(str(path)):
        assert importer.runImport()[0] == 0
    assert counts(fresh_db) == before


def test_declared_mixed_file_permutations_and_retry(tmp_path, importer, fresh_db):
    from tests.test_atomic_hand_admission_2166 import counts

    declaration = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
    samples = [history("PokerStars", 1001), history("PokerBros", 1002), history("PokerStars", 1003)]
    for index, order in enumerate(itertools.permutations(samples)):
        path = tmp_path / f"batch-{index}.txt"
        path.write_text("\n".join(order), encoding="utf-8")
        assert importer.addImportFile(str(path), source_declaration=declaration)
        result = importer.runImport()
        assert result[0] == (2 if index == 0 else 0)
        if index:
            assert result[1] == 2
        assert importer.provenance_counts.get(SourceReason.CONFLICT.value, 0) >= 1
        cursor = fresh_db.get_cursor()
        try:
            cursor.execute("SELECT h.siteHandNo, s.name FROM Hands h JOIN Gametypes g ON g.id=h.gametypeId "
                           "JOIN Sites s ON s.id=g.siteId ORDER BY h.siteHandNo")
            assert cursor.fetchall() == [(1001, "PokerStars.FR"), (1003, "PokerStars.FR")]
        finally:
            cursor.close()
    before = counts(fresh_db)
    path = tmp_path / "undeclared.txt"
    path.write_text(history("PokerStars", 1004), encoding="utf-8")
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, siteHandNo, sourceResolved FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        assert [(number, bool(resolved)) for _, number, resolved in rows] == [(1001, True), (1003, True), (1004, False)]
        assert load_hand_provenance(fresh_db, rows[-1][0]).reason == SourceReason.COMPATIBILITY
    finally:
        cursor.close()
    assert before["Hands"] == 2


def test_restart_split_files_and_report_population(tmp_path, importer, fresh_db, legacy_config):
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer
    from fpdb_3_legacy.sql_queries_cash_profit import period_results_queries

    declaration = SourceDeclaration("PokerStars.FR", SourceKind.NATIVE)
    first = tmp_path / "first.txt"
    first.write_text(history("PokerStars", 1001), encoding="utf-8")
    assert importer.addImportFile(str(first), source_declaration=declaration)
    assert importer.runImport()[0] == 1

    restarted_db = Database(legacy_config)
    restarted = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    restarted.database.disconnect()
    restarted.database = restarted_db
    try:
        duplicate = tmp_path / "duplicate.txt"
        duplicate.write_text(history("PokerStars", 1001), encoding="utf-8")
        assert restarted.addImportFile(str(duplicate), source_declaration=declaration)
        assert restarted.runImport()[:2] == (0, 1)
        other = tmp_path / "other.txt"
        other.write_text(history("PokerStars", 1002), encoding="utf-8")
        assert restarted.addImportFile(str(other))
        assert restarted.runImport()[0] == 1
    finally:
        restarted.close()

    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, siteHandNo FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        assert [number for _, number in rows] == [1001, 1002]
        assert [load_hand_provenance(fresh_db, hand_id).resolved for hand_id, _ in rows] == [True, False]
        query = period_results_queries()["periodResultsHands"]
        for token, value in {
            "<player_test>": "(SELECT id FROM Players)",
            "<startdate_test>": "2000-01-01",
            "<enddate_test>": "2099-01-01",
            "<limit_test>": "",
            "<game_test>": "",
            "<currency_test>": "",
            "<seats_test>": "",
        }.items():
            query = query.replace(token, value)
        cursor.execute(query)
        assert {row[0] for row in cursor.fetchall()} == {rows[0][0]}
    finally:
        cursor.close()


def test_legacy_identifier_validator_rejects_lossy_values():
    from fpdb_3_legacy.hand_admission import legacy_hand_number

    assert legacy_hand_number("001001") is None
    assert legacy_hand_number(str(2**63)) is None
    assert legacy_hand_number("550e8400-e29b-41d4-a716-446655440001") is None
    assert legacy_hand_number("1001") == 1001
