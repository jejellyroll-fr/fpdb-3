"""GGPoker PLO4 sizing uses the published rule only for standard blind hands."""

from dataclasses import replace

import pytest

from fpdb_3_legacy.DerivedStats import DerivedStats
from fpdb_3_legacy.GGPokerToFpdb import GGPoker
from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind, SourceReason
from fpdb_3_legacy.Importer import Importer
from fpdb_3_legacy.raise_eligibility import resolve_pot_limit_policy
from tests.test_raise_stat_native_policy_1448 import HISTORY
from tests.test_study_provenance_2164 import study_db


def parse(config):
    source = HISTORY.replace("PokerStars Game #", "Poker Hand #OM")
    parser = GGPoker(
        config, in_path="synthetic.txt", autostart=False, sitename="GGPoker",
        source_declaration=SourceDeclaration("GGPoker", SourceKind.NATIVE),
    )
    parser.setFileType("", "utf8")
    parser.whole_file = source
    return parser.processHand(source)


def test_native_gg_standard_plo4_reaches_statistics(legacy_config):
    hand = parse(legacy_config)
    policy = resolve_pot_limit_policy(hand)
    assert policy is not None
    assert policy.rule_id == "ggpoker-cash-plo4-standard-blinds"
    assert policy.source == "https://legal.ggpoker.com/poker-games/omaha/"
    stats = DerivedStats()
    stats.getStats(hand)
    assert (stats.handsplayers["Hero"].get("street1_4BChance"),
            stats.handsplayers["Hero"].get("street1_4BDone")) == (True, True)


def test_gg_sizing_survives_import_and_reload(study_db, legacy_config, tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text(HISTORY.replace("PokerStars Game #", "Poker Hand #OM"), encoding="utf-8")
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(source), source_declaration=SourceDeclaration("GGPoker", SourceKind.NATIVE))
        assert importer.runImport()[:3] == (1, 0, 0)
        cursor = study_db.get_cursor()
        try:
            cursor.execute(
                "SELECT hp.street1_4BChance,hp.street1_4BDone FROM HandsPlayers hp "
                "JOIN Players p ON p.id=hp.playerId WHERE p.name='Hero'"
            )
            assert tuple(cursor.fetchone()) == (1, 1)
        finally:
            cursor.close()
    finally:
        importer.database = None
        importer.close()
    from fpdb_3_legacy.Database import Database

    reopened = Database(legacy_config)
    try:
        cursor = reopened.get_cursor()
        try:
            cursor.execute(
                "SELECT hp.street1_4BChance,hp.street1_4BDone FROM HandsPlayers hp "
                "JOIN Players p ON p.id=hp.playerId WHERE p.name='Hero'"
            )
            assert tuple(cursor.fetchone()) == (1, 1)
        finally:
            cursor.close()
    finally:
        reopened.disconnect()


@pytest.mark.parametrize("change", ["converted", "provisional", "ante", "special_game", "straddle"])
def test_gg_unverified_or_nonstandard_hands_do_not_use_policy(legacy_config, change):
    hand = parse(legacy_config)
    if change == "converted":
        hand.source_provenance = replace(hand.source_provenance, kind=SourceKind.CONVERTED)
    elif change == "provisional":
        hand.source_provenance = replace(hand.source_provenance, reason=SourceReason.COMPATIBILITY)
    elif change == "ante":
        hand.pot.common["A"] = 1
    elif change == "special_game":
        hand.gametype["fast"] = True
    else:
        hand.actions["BLINDSANTES"].append(("A", "straddle", 1))
    assert resolve_pot_limit_policy(hand) is None


__all__ = ['study_db']
