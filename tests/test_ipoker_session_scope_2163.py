"""Synthetic iPoker sessions must retain their own game metadata."""

from decimal import Decimal

import pytest

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.HandHistoryConverter import FpdbParseError
from fpdb_3_legacy.iPoker.base import iPoker
from tests import test_study_provenance_2164
from tests.test_ipoker_source_identity_2163 import history


def sessions():
    first = history()
    second = (history().replace('sessioncode="555"', 'sessioncode="666"')
              .replace('gamecode="123456789"', 'gamecode="123456790"')
              .replace("0.05/0.10", "0.10/0.20")
              .replace('sum="0.05"', 'sum="0.10"')
              .replace('sum="0.10"/>\n<cards', 'sum="0.20"/>\n<cards')
              .replace('win="0.10"', 'win="0.20"'))
    return first, second


def test_each_hand_uses_its_own_session_header(legacy_config):
    first, second = sessions()
    parser = iPoker(legacy_config, in_path="synthetic.xml", autostart=False)
    parser.whole_file = first + second
    game = "<game " + second.split("<game ", 1)[1].split("</game>", 1)[0] + "</game>"
    hand = parser.processHand(game)
    assert Decimal(hand.gametype["bb"]) == Decimal("0.20")
    assert parser.whole_file == first + second


def game_of(session):
    return "<game " + session.split("<game ", 1)[1].split("</game>", 1)[0] + "</game>"


def test_repeated_codes_use_game_content_or_refuse_ambiguity(legacy_config):
    first, second = sessions()
    second = second.replace('gamecode="123456790"', 'gamecode="123456789"')
    parser = iPoker(legacy_config, in_path="synthetic.xml", autostart=False)
    parser.whole_file = first + second
    assert Decimal(parser.processHand(game_of(first)).gametype["bb"]) == Decimal("0.10")
    assert Decimal(parser.processHand(game_of(second)).gametype["bb"]) == Decimal("0.20")
    identical_game = second.replace(game_of(second), game_of(first))
    parser.whole_file = first + identical_game
    with pytest.raises(FpdbParseError, match="Ambiguous iPoker session"):
        parser.processHand(game_of(first))
    assert parser.whole_file == first + identical_game


def test_repeated_codes_match_normalized_nonbreaking_spaces(legacy_config):
    first, second = sessions()
    second = second.replace('gamecode="123456790"', 'gamecode="123456789"')
    second = second.replace("Beryl", "Beryl\xa0Name")
    parser = iPoker(legacy_config, in_path="synthetic.xml", autostart=False)
    parser.whole_file = first + second
    assert parser._session_for_hand(game_of(second).replace("\xa0", " ")) == second


def test_failed_hand_replays_with_its_own_session_header(legacy_config):
    first, second = sessions()
    parser = iPoker(legacy_config, in_path="synthetic.xml", autostart=False)
    parser.whole_file = first + second
    game = game_of(second)
    header = parser.failed_hand_shared_header(game)
    assert 'sessioncode="666"' in header
    replay = iPoker(legacy_config, in_path="replay.xml", autostart=False)
    replay.whole_file = header + game
    assert Decimal(replay.processHand(game).gametype["bb"]) == Decimal("0.20")
    parser.whole_file = first + second.replace(game, game_of(first)).replace('gamecode="123456790"', 'gamecode="123456789"')
    assert parser.failed_hand_shared_header(game_of(first)) == ""


def test_a_repeated_game_code_in_one_session_is_indexed_once(legacy_config):
    first, second = sessions()
    first = first.replace("</session>", game_of(first) + "</session>")
    parser = iPoker(legacy_config, in_path="synthetic.xml", autostart=False)
    parser.whole_file = first + second
    assert parser._session_for_hand(game_of(first)) == first


def test_import_persists_each_session_stakes(tmp_path, legacy_config, study_db):
    from fpdb_3_legacy.Importer import Importer

    first, second = sessions()
    path = tmp_path / "sessions.xml"
    path.write_text(first + second)
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = study_db
    try:
        assert importer.addImportFile(str(path), source_declaration=SourceDeclaration("PMU Poker", SourceKind.NATIVE))
        assert importer.runImport()[:3] == (2, 0, 0)
        cursor = study_db.get_cursor()
        cursor.execute("SELECT h.siteHandNo,g.smallBlind,g.bigBlind FROM Hands h "
                       "JOIN Gametypes g ON g.id=h.gametypeId ORDER BY h.siteHandNo")
        assert list(cursor.fetchall()) == [(123456789, 5, 10), (123456790, 10, 20)]
        cursor.close()
    finally:
        importer.database = None
        importer.close()


study_db = test_study_provenance_2164.study_db
