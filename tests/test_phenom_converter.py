"""Synthetic, independently authored Phenom format and import contracts."""

from __future__ import annotations

import shutil
from decimal import Decimal
from io import StringIO
from pathlib import Path

import defusedxml.minidom
import pytest

from fpdb_3_legacy.config_migrations import upgrade_document
from fpdb_3_legacy.Configuration import CONFIG_VERSION, Config
from fpdb_3_legacy.draw_exchange import DrawExchangeExportWarning
from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.HandHistoryConverter import FpdbHandPartial, FpdbParseError
from fpdb_3_legacy.IdentifySite import IdentifySite
from fpdb_3_legacy.PhenomToFpdb import Phenom
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.PokerStarsToFpdb import PokerStars
from fpdb_3_legacy.research_draw_advantage import run_draw_advantage_research

ROOT = Path(__file__).resolve().parents[1]

# All names, cards, stakes and identifiers in this example are synthetic.
HISTORY = """Phenom Poker Hand #0000000000ab: 2-7 Triple Draw Limit ($0.50/$1.00 USD) - 2026/05/10 12:00:00 ET
Table 'Example' 6-max Seat #2 is the button
Seat 2: Aster ($20.00 in chips)
Seat 5: Beryl ($20.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [2c 4d 7h 5s Jh]
Aster: raises $1.00 to $2.00
Beryl: calls $1.00
*** FIRST DRAW ***
Beryl: discards 2 cards
Aster: stands pat
Beryl: draws 2 cards
Beryl: checks
Aster: bets $1.00
Beryl: calls $1.00
*** SECOND DRAW ***
Beryl: discards 1 card
Aster: discards 2 cards [5s Jh]
Beryl: draws 1 card
Aster: draws [3c 8d]
Beryl: checks
Aster: bets $2.00
Beryl: calls $2.00
*** THIRD DRAW ***
Beryl: stands pat
Aster: discards 1 card [8d]
Aster: draws [6d]
Beryl: checks
Aster: bets $2.00
Beryl: folds
Aster collected $9.90 from pot
*** SUMMARY ***
Total pot $12.00 | Rake $0.10
"""


def make_legacy_config(tmp_path):
    path = tmp_path / "HUD_config.xml"
    shutil.copyfile(ROOT / "HUD_config.xml.example", path)
    config = Config(file=str(path))
    params = config.get_db_parameters()
    params.update(
        {
            "db-host": "localhost",
            "db-server": "sqlite",
            "db-port": 5432,
            "db-name": str(tmp_path / "test.sqlite3"),
            "db-user": "test",
            "db-password": "test",
            "db-backend": 4,
            "db-databaseName": str(tmp_path / "test.sqlite3"),
            "db-path": "",
        }
    )
    config.get_db_parameters = lambda: params
    return config


@pytest.fixture
def legacy_config(tmp_path):
    return make_legacy_config(tmp_path)


def test_identification_and_native_action_contract(tmp_path, legacy_config):
    source = tmp_path / "synthetic.txt"
    source.write_text(HISTORY, encoding="utf-8")
    identifier = IdentifySite(legacy_config)
    identifier.processFile(str(source))
    assert identifier.get_fobj(str(source)).site.filter_name == "Phenom"

    converter = Phenom(config=legacy_config, in_path=str(source), autostart=True)
    (hand,) = converter.getProcessedHands()
    assert hand.handid == "171"
    assert f"{int(hand.handid):012x}" == "0000000000ab"
    assert hand.gametype["category"] == "27_3draw"
    assert hand.gametype["type"] == "ring"
    assert hand.totalpot == 10
    assert hand.totalcollected == Decimal("9.90")
    assert hand.rake == Decimal("0.10")
    hand.stats.getStats(hand)
    actions = hand.stats.getHandsActions()
    contexts = decision_contexts(hand, hand.stats.getHandsPlayers(), actions)
    hero = [(c.draw_number, c.cards_drawn) for c in contexts if c.player_id == "Aster"]
    assert hero == [(None, None), (1, 0), (2, 2), (3, 1)]
    assert [a[1] for a in hand.actions["DRAWONE"]].count("discards") == 1
    output = StringIO()
    hand._write_draw_exchange(output, "DRAWTWO", "Aster")
    assert output.getvalue() == "Dealt to Aster [2c 4d 7h] [3c 8d]\n"


def test_header_hook_and_uncompiled_player_patterns(tmp_path, legacy_config):
    converter = Phenom(config=legacy_config, in_path=str(tmp_path / "unused.txt"), autostart=False)
    assert converter.parseHeader(HISTORY, "") == converter.determineGameType(HISTORY)
    with pytest.raises(FpdbHandPartial, match="player patterns have not been compiled"):
        converter.readAction(None, "DEAL")


def test_showdown_preserves_final_draw_exchange(tmp_path, legacy_config):
    source = HISTORY.replace("Aster collected", "*** SHOW DOWN ***\nAster: shows [2c 4d 7h 3c 6d]\nAster collected")
    path = tmp_path / "shown.txt"
    path.write_text(source)
    (hand,) = Phenom(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert "Aster" in hand.shown
    output = StringIO()
    hand._write_draw_exchange(output, "DRAWTHREE", "Aster")
    assert output.getvalue() == "Dealt to Aster [2c 3c 4d 7h] [6d]\n"

    bad = source.replace("shows [2c 4d 7h 3c 6d]", "shows [2c 4d 7h 3c 9d]")
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=False)
    with pytest.raises(FpdbHandPartial, match="shown cards conflict"):
        converter.processHand(bad)


@pytest.mark.parametrize(
    ("last_draw", "shown", "accepted"),
    [
        ("Aster: stands pat", "2c 4d 7h 3c 9d", False),
        ("Aster: stands pat", "2c 4d 7h 3c 8d", True),
        ("Aster: discards 1 card\nAster: draws 1 card", "2c 4d 7h 3c 9d", True),
        ("Aster: discards 1 card [8d]\nAster: draws 1 card", "2c 4d 7h 3c 9d", True),
        ("Aster: discards 1 card [8d]\nAster: draws 1 card", "2c 4d 7h 5c 9d", False),
        ("Aster: discards 1 card [8d]\nAster: draws 1 card", "2c 4d 7h 3c 8d", True),
        ("Aster: discards 1 card\nAster: draws [8d]", "2c 4d 7h 3c 8d", True),
    ],
)
def test_showdown_respects_pat_and_hidden_draws(tmp_path, legacy_config, last_draw, shown, accepted):
    source = HISTORY.replace("Aster: discards 1 card [8d]\nAster: draws [6d]", last_draw)
    source = source.replace("Aster collected", f"*** SHOW DOWN ***\nAster: shows [{shown}]\nAster collected")
    path = tmp_path / "shown-state.txt"
    path.write_text(source)
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=False)
    if accepted:
        hand = converter.processHand(source)
        assert "Aster" in hand.shown
    else:
        with pytest.raises(FpdbHandPartial, match="shown cards conflict"):
            converter.processHand(source)


@pytest.mark.parametrize(
    ("last_draw", "shown"),
    [
        ("Aster: discards 1 card\nAster: draws [6d]", "2c 4d 7h 9s 6d"),
        ("Aster: discards 1 card\nAster: draws 1 card", "2c 4d 7h 9s 9d"),
        ("Aster: stands pat", "2c 4d 7h 3c nonsense"),
    ],
)
def test_showdown_rejects_impossible_or_invalid_cards(tmp_path, legacy_config, last_draw, shown):
    source = HISTORY.replace("Aster: discards 1 card [8d]\nAster: draws [6d]", last_draw)
    source = source.replace("Aster collected", f"*** SHOW DOWN ***\nAster: shows [{shown}]\nAster collected")
    path = tmp_path / "impossible-shown.txt"
    path.write_text(source)
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=False)
    with pytest.raises(FpdbHandPartial, match="shown cards conflict"):
        converter.processHand(source)


@pytest.mark.parametrize("replacement", ["Aster: draws 1 card", "Aster: draws [6d]"])
def test_discard_must_belong_to_known_holding(tmp_path, legacy_config, replacement):
    source = HISTORY.replace(
        "Aster: discards 1 card [8d]\nAster: draws [6d]", f"Aster: discards 1 card [As]\n{replacement}"
    )
    path = tmp_path / "invalid-discard.txt"
    path.write_text(source)
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=False)
    with pytest.raises(FpdbHandPartial, match="discarded cards were not in the previous hand"):
        converter.processHand(source)


def test_reconciliation_error_identifies_hand_and_amounts(tmp_path, legacy_config):
    source = HISTORY.replace("Total pot $12.00", "Total pot $13.00")
    converter = Phenom(config=legacy_config, in_path=str(tmp_path / "unused.txt"), autostart=False)
    with pytest.raises(FpdbHandPartial, match=r"0000000000ab.*summary=13.00.*committed=10.00"):
        converter.processHand(source)


@pytest.mark.parametrize(
    "source",
    [
        HISTORY.replace("0000000000ab", "000000000ab"),
        HISTORY.replace("2-7 Triple Draw", "2-7 Single Draw"),
        HISTORY.replace("2-7 Triple Draw", "A-5 Triple Draw"),
        HISTORY.replace("*** SUMMARY ***", "*** INCOMPLETE ***"),
        HISTORY.replace("Beryl: discards 2 cards", "Beryl: discards 6 cards"),
        HISTORY.replace("Beryl: draws 2 cards", "Beryl: draws 2 cards\nBeryl: draws 2 cards"),
        HISTORY.replace("Beryl: draws 2 cards", "Beryl: draws 3 cards"),
        HISTORY.replace("Aster: raises $1.00 to $2.00", "Aster: raises $1.00"),
        HISTORY.replace("raises $1.00 to $2.00", "raises $999.00 to $2.00"),
        HISTORY.replace("draws [6d]", "draws [3c]"),
        HISTORY.replace("Dealt to Aster [2c 4d 7h 5s Jh]", "Dealt to Aster [2c 4d 7h 5s 5s]"),
        HISTORY.replace("Beryl: posts big blind $1.00", "Beryl: posts big blind $0.75"),
        HISTORY.replace("Beryl: checks", "Unknown: checks", 1),
    ],
)
def test_unsupported_or_contradictory_history_is_rejected(tmp_path, legacy_config, source):
    path = tmp_path / "invalid.txt"
    path.write_text(source, encoding="utf-8")
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        converter = Phenom(config=legacy_config, in_path=str(path), autostart=False)
        converter.processHand(source)


def test_tournament_uuid_is_not_silently_truncated(tmp_path, legacy_config):
    source = HISTORY.replace(
        "2-7 Triple Draw Limit ($0.50/$1.00 USD)",
        "Tournament #12345678-1234-1234-1234-123456789abc, A-5 Triple Draw Limit - Level 2 (100/200)",
    )
    converter = Phenom(config=legacy_config, in_path=str(tmp_path / "unused.txt"), autostart=False)
    with pytest.raises(FpdbParseError, match="UUID"):
        converter.processHand(source)


def test_sqlite_import_duplicate_rebuild_and_replay(importer, fresh_db, legacy_config, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HISTORY, encoding="utf-8")
    importer.addImportFile(str(source), "Phenom")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    ((db_id, site_id),) = cursor.fetchall()
    assert site_id == 171
    restored = hand_factory(db_id, legacy_config, fresh_db)
    assert restored.handid == 171
    assert f"{int(restored.handid):012x}" == "0000000000ab"

    def report():
        return run_draw_advantage_research(
            fresh_db, {}, load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db)
        )

    before = report()
    assert before.coverage["loaded_hands"] == 1
    assert before.decision_ledger
    assert all(row["database_hand_id"] == db_id for row in before.decision_ledger)
    duplicate = tmp_path / "synthetic-duplicate.txt"
    shutil.copyfile(source, duplicate)
    importer.addImportFile(str(duplicate), "Phenom")
    assert importer.runImport()[0] == 0
    cursor.execute("SELECT COUNT(*) FROM Hands")
    assert cursor.fetchone() == (1,)
    fresh_db.rebuild_cache(None, None, "HudCache")
    after = report()
    assert after.decision_ledger == before.decision_ledger
    assert after.draw_matrix == before.draw_matrix
    assert after.rates == before.rates


def test_multi_hand_split_and_unique_ids(tmp_path, legacy_config):
    path = tmp_path / "multi.txt"
    path.write_text(HISTORY + "\n" + HISTORY.replace("0000000000ab", "0000000000ac"), encoding="utf-8")
    hands = Phenom(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    assert [hand.handid for hand in hands] == ["171", "172"]


def test_extra_live_big_blind_requires_evidence(tmp_path, legacy_config):
    source = (
        HISTORY.replace("Aster: posts small blind", "Seat 3: Cedar ($20.00 in chips)\nAster: posts small blind")
        .replace("Beryl: posts big blind $1.00", "Beryl: posts big blind $1.00\nCedar: posts big blind $1.00")
        .replace("Aster: raises $1.00 to $2.00", "Cedar: checks\nAster: raises $1.00 to $2.00")
        .replace("Beryl: calls $1.00", "Beryl: calls $1.00\nCedar: folds", 1)
        .replace("$9.90 from pot", "$10.90 from pot")
        .replace("Total pot $12.00", "Total pot $13.00")
    )
    converter = Phenom(config=legacy_config, in_path=str(tmp_path / "unused.txt"), autostart=False)
    hand = converter.processHand(source)
    assert hand.totalpot == Decimal("11.00")
    assert hand.bets["DEAL"]["Cedar"] == [Decimal("1.00")]
    for bad in (
        source.replace("Cedar: checks\n", ""),
        source.replace("Cedar: checks\n", "").replace("Cedar: folds", "Cedar: checks"),
        source.replace("Cedar: posts big blind $1.00", "Cedar: posts big blind $0.50"),
        source.replace("Cedar: posts big blind $1.00", "Beryl: posts big blind $1.00"),
    ):
        with pytest.raises(FpdbHandPartial):
            converter.processHand(bad)


def test_existing_config_and_database_get_site_registration(fresh_db):
    template = defusedxml.minidom.parse(str(ROOT / "HUD_config.xml.example"))
    old = defusedxml.minidom.parse(str(ROOT / "HUD_config.xml.example"))
    old.getElementsByTagName("general")[0].setAttribute("version", "106")
    for section_name, tag, attr in (("supported_sites", "site", "site_name"), ("hhcs", "hhc", "site")):
        section = old.getElementsByTagName(section_name)[0]
        for node in list(section.getElementsByTagName(tag)):
            if node.getAttribute(attr) == "Phenom":
                section.removeChild(node)
    upgraded = upgrade_document(old, template, CONFIG_VERSION)
    converters = [node for node in upgraded.getElementsByTagName("hhc") if node.getAttribute("site") == "Phenom"]
    assert len(converters) == 1
    assert converters[0].getAttribute("converter") == "PhenomToFpdb"
    cursor = fresh_db.get_cursor()
    cursor.execute("DELETE FROM Sites WHERE id = ?", (154,))
    fresh_db.commit()
    fresh_db.ensure_sites_rows()
    cursor.execute("SELECT name, code FROM Sites WHERE id = ?", (154,))
    assert cursor.fetchall() == [("Phenom", "PH")]


@pytest.mark.parametrize(
    "source",
    [
        HISTORY.replace("9.90 from pot", "8.90 from pot"),
        HISTORY.replace("Total pot $12.00", "Total pot $999.00"),
        HISTORY.replace(" | Rake $0.10", ""),
    ],
    ids=["payout", "total", "missing-rake"],
)
def test_inconsistent_or_missing_money_evidence_is_rejected(tmp_path, legacy_config, source):
    path = tmp_path / "invalid-money.txt"
    path.write_text(source)
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=False)
    with pytest.raises((FpdbHandPartial, FpdbParseError)):
        converter.processHand(source)


@pytest.mark.parametrize(
    "source",
    [
        HISTORY.replace("$0.50/$1.00", "$. /$1.00"),
        HISTORY.replace("2026/05/10", "2026/99/10"),
        HISTORY.replace("Total pot $12.00", "Total pot $1..2"),
        HISTORY.replace("Beryl: calls $1.00", "Beryl: calls $1..00", 1),
        HISTORY.replace("*** THIRD DRAW ***", "*** THIRD DRAW ***\nDealt to Aster [2c 4d 7h 5s Jh]"),
        HISTORY.replace("Beryl: draws 2 cards", "Beryl: draws [Zc Xd]"),
        HISTORY.replace("Aster: discards 2 cards [5s Jh]", "Aster: discards 2 cards [Zc Xd]"),
    ],
    ids=["stake", "date", "pot", "action", "late-deal", "draw-cards", "discard-cards"],
)
def test_bad_record_does_not_stop_later_hands(tmp_path, legacy_config, source):
    path = tmp_path / "mixed.txt"
    path.write_text(HISTORY + "\n" + source + "\n" + HISTORY.replace("0000000000ab", "0000000000ac"))
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=True)
    assert [hand.handid for hand in converter.getProcessedHands()] == ["171", "172"]
    assert converter.numErrors + converter.numPartial == 1


def test_invalid_header_does_not_absorb_adjacent_hands(tmp_path, legacy_config):
    path = tmp_path / "bad-id.txt"
    bad = HISTORY.replace("0000000000ab", "0000000000a")
    path.write_text(HISTORY + "\n" + bad + "\n" + HISTORY.replace("0000000000ab", "0000000000ac"))
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=True)
    assert [hand.handid for hand in converter.getProcessedHands()] == ["171", "172"]
    assert converter.numErrors + converter.numPartial == 1


def test_visible_replacements_without_discard_identities_remain_partial(tmp_path, legacy_config):
    source = HISTORY.replace("Beryl: draws 2 cards", "Beryl: draws [Ac Kd]")
    path = tmp_path / "partial-cards.txt"
    path.write_text(source)
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=True)
    (hand,) = converter.getProcessedHands()
    cards = hand.join_holecards("Beryl", asList=True, street="DRAWONE")
    assert sorted(cards) == sorted(["0x", "0x", "0x", "Ac", "Kd"])


def test_partial_hero_exchange_is_reported_on_text_export(tmp_path, legacy_config):
    source = HISTORY.replace("Aster: discards 2 cards [5s Jh]", "Aster: discards 2 cards")
    path = tmp_path / "partial-hero.txt"
    path.write_text(source)
    (hand,) = Phenom(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    output = StringIO()
    with pytest.warns(DrawExchangeExportWarning, match="partial draw exchange"):
        hand._write_draw_exchange(output, "DRAWTWO", "Aster")
    assert output.getvalue() == ""
    assert hand.join_holecards("Aster", asList=True, street="DRAWTWO").count("0x") == 3


def test_phenom_draw_export_reparses_without_losing_opening_or_exchanges(tmp_path, legacy_config):
    source = tmp_path / "source.txt"
    source.write_text(HISTORY)
    (original,) = Phenom(config=legacy_config, in_path=str(source), autostart=True).getProcessedHands()
    output = StringIO()
    original.writeHand(output)
    exported = tmp_path / "export.txt"
    exported.write_text(output.getvalue())
    parser = PokerStars(config=legacy_config, in_path=str(exported), autostart=True)
    (reparsed,) = parser.getProcessedHands()
    assert parser.numErrors == parser.numPartial == 0
    for street in ("DEAL", "DRAWTWO", "DRAWTHREE"):
        assert sorted(reparsed.join_holecards("Aster", True, street)) == sorted(
            original.join_holecards("Aster", True, street)
        )
    def draws(hand, street):
        return [(a[0], a[1], a[2] if a[1] == "discards" else None)
                for a in hand.actions[street] if a[1] in ("discards", "stands pat")]

    for street in ("DRAWONE", "DRAWTWO", "DRAWTHREE"):
        assert draws(reparsed, street) == draws(original, street)


def test_multiway_all_in_player_still_draws_and_split_payout_reconciles(tmp_path, legacy_config, importer, fresh_db):
    source = """Phenom Poker Hand #0000000000ad: 2-7 Triple Draw Limit ($0.50/$1.00 USD) - 2026/05/10 12:00:00 ET
Table \x27Example\x27 6-max Seat #2 is the button
Seat 2: Aster ($20.00 in chips)
Seat 5: Beryl ($20.00 in chips)
Seat 6: Cedar ($2.00 in chips)
Aster: posts small blind $0.50
Beryl: posts big blind $1.00
*** DEALING HANDS ***
Dealt to Aster [2c 4d 7h 5s Jh]
Cedar: raises $1.00 to $2.00 and is all-in
Aster: calls $1.50
Beryl: calls $1.00
*** FIRST DRAW ***
Beryl: stands pat
Cedar: discards 2 cards
Cedar: draws 2 cards
Aster: discards 1 card [Jh]
Aster: draws [8d]
Beryl: checks
Aster: checks
*** SECOND DRAW ***
Beryl: stands pat
Cedar: stands pat
Aster: stands pat
Beryl: checks
Aster: checks
*** THIRD DRAW ***
Beryl: stands pat
Cedar: stands pat
Aster: stands pat
Beryl: checks
Aster: checks
Aster collected $3.00 from pot
Cedar collected $3.00 from pot
*** SUMMARY ***
Total pot $6.00 | Rake $0.00
"""
    path = tmp_path / "multiway.txt"
    path.write_text(source)
    converter = Phenom(config=legacy_config, in_path=str(path), autostart=True)
    (hand,) = converter.getProcessedHands()
    assert hand.totalcollected == Decimal("6.00")
    assert hand.collectees == {"Aster": Decimal("3.00"), "Cedar": Decimal("3.00")}
    importer.addImportFile(str(path), "Phenom")
    assert importer.runImport()[0] == 1
    fresh_db.rebuild_cache(None, None, "HudCache")
    assert (
        run_draw_advantage_research(
            fresh_db, {}, load_hand=lambda selected: hand_factory(selected, legacy_config, fresh_db)
        ).coverage["loaded_hands"]
        == 1
    )
    assert [(a[0], a[1]) for a in hand.actions["DRAWONE"] if a[1] in ("discards", "stands pat")] == [
        ("Beryl", "stands pat"),
        ("Cedar", "discards"),
        ("Aster", "discards"),
    ]
