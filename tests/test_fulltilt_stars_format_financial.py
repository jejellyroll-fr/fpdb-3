"""Full Tilt-labelled legacy hands retain their room in Stars-format imports."""

import importlib
import itertools

import pytest

from fpdb_3_legacy.Exceptions import FpdbParseError
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.hand_provenance import (
    SourceDeclaration,
    SourceKind,
    SourceReason,
    load_hand_provenance,
    resolve_provenance,
)
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from tests.test_stars_room_boundaries_2163 import history


def test_fulltilt_header_keeps_canonical_identity_without_claiming_native_proof(legacy_config):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
    hand = parser.processHand(history("Full Tilt", 31001))
    assert (hand.sitename, hand.siteId) == ("Full Tilt Poker", legacy_config.get_site_id("Full Tilt Poker"))
    assert hand.source_provenance.room == "Full Tilt Poker"
    assert hand.source_provenance.kind == SourceKind.UNKNOWN
    assert hand.source_provenance.reason == SourceReason.EXPLICIT
    assert hand.source_provenance.id_namespace is None
    assert not hand.source_provenance.resolved
    assert parser.provenance_counts[SourceReason.EXPLICIT.value] == 1


def test_fulltilt_and_other_rooms_do_not_share_identity(legacy_config):
    samples = [history("PokerStars", 31001), history("Full Tilt", 31002), history("PokerBros", 31003)]

    def identity(hand):
        return hand.sitename, hand.siteId, hand.source_provenance

    expected = [
        identity(PokerStars(legacy_config, in_path="synthetic.txt", autostart=False).processHand(sample))
        for sample in samples
    ]
    for order in itertools.permutations(range(3)):
        parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False)
        for index in order:
            assert identity(parser.processHand(samples[index])) == expected[index]
            with pytest.raises(FpdbParseError, match="Unsupported explicit"):
                parser.processHand(history("MPLPoker", 31004))


@pytest.mark.parametrize(
    "declaration,message",
    [
        (SourceDeclaration("PokerStars", SourceKind.NATIVE), "Conflicting"),
        (SourceDeclaration("Full Tilt Poker", SourceKind.CONVERTED), "requires lossless provenance storage"),
    ],
)
def test_fulltilt_declarations_do_not_bypass_provenance_checks(legacy_config, declaration, message):
    parser = PokerStars(legacy_config, in_path="synthetic.txt", autostart=False, source_declaration=declaration)
    with pytest.raises(FpdbParseError, match=message):
        parser.processHand(history("Full Tilt", 31001))


def test_fulltilt_import_and_duplicate_ownership(tmp_path, importer, fresh_db):
    source = "\n".join([history("Full Tilt", 31001), history("PokerStars", 31002)])
    for index, count in enumerate((2, 0)):
        path = tmp_path / f"fulltilt-{index}.txt"
        path.write_text(source, encoding="utf-8")
        assert importer.addImportFile(str(path))
        assert importer.runImport()[0] == count
        assert importer.provenance_counts[SourceReason.EXPLICIT.value] >= index + 1
    cursor = fresh_db.get_cursor()
    cursor.execute(
        "SELECT h.siteHandNo, s.name FROM Hands h JOIN Gametypes g ON g.id = h.gametypeId "
        "JOIN Sites s ON s.id = g.siteId ORDER BY h.siteHandNo"
    )
    rows = cursor.fetchall()
    assert rows[0] == (31001, "Full Tilt Poker")
    assert rows[1][0] == 31002
    assert rows[1][1] != "Full Tilt Poker"
    cursor.execute(
        "SELECT COUNT(*) FROM HandsPlayers hp JOIN Hands h ON h.id = hp.handId "
        "JOIN Gametypes g ON g.id = h.gametypeId JOIN Players p ON p.id = hp.playerId "
        "WHERE p.siteId <> g.siteId"
    )
    assert cursor.fetchone() == (0,)


def test_fulltilt_provisional_is_persisted_without_statistics(tmp_path, importer, fresh_db, legacy_config, monkeypatch):
    module = importlib.import_module("fpdb_3_legacy.Importer")
    sent = []

    class Sender:
        def send_hand_id(self, hand_id, *args):
            sent.append(hand_id)

    monkeypatch.setattr(module, "ZMQSender", Sender)
    importer.callHud = True
    original = PokerStars.processHand

    def parse(self, text):
        hand = original(self, text)
        hand.callHud = True
        hand.cacheSessions = True
        if "#31012" in text:
            hand.source_provenance = resolve_provenance(
                text_format="PokerStars",
                header_room="Full Tilt Poker",
                declaration=SourceDeclaration("Full Tilt Poker", SourceKind.NATIVE),
            )
        return hand

    monkeypatch.setattr(PokerStars, "processHand", parse)
    path = tmp_path / "fulltilt-provenance.txt"
    path.write_text("\n".join([history("Full Tilt", 31011), history("Full Tilt", 31012)]), encoding="utf-8")
    assert importer.addImportFile(str(path))
    assert importer.runImport()[0] == 2
    cursor = fresh_db.get_cursor()
    try:
        cursor.execute("SELECT id, sourceResolved FROM Hands ORDER BY siteHandNo")
        rows = cursor.fetchall()
        assert [bool(row[1]) for row in rows] == [False, True]
        assert sent == [rows[1][0]]
        for hand_id, resolved in rows:
            decision = load_hand_provenance(fresh_db, hand_id)
            assert decision.room == "Full Tilt Poker"
            assert decision.resolved == bool(resolved)
            assert hand_factory(hand_id, legacy_config, fresh_db).source_provenance == decision
        for query in ("SELECT SUM(n) FROM HudCache", "SELECT SUM(n) FROM CardsCache"):
            cursor.execute(query)
            assert cursor.fetchone()[0] == 2
        fresh_db.rebuild_hand_caches()
        cursor.execute("SELECT SUM(n) FROM HudCache")
        assert cursor.fetchone()[0] == 2
    finally:
        cursor.close()
