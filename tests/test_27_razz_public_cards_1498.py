"""Public Stud facts for the native KingsClub 2-7 Razz control."""

import shutil
from copy import deepcopy
from pathlib import Path

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.player_situations import decision_contexts

SOURCE = Path(__file__).resolve().parents[1] / "regression-test-files/cash/KingsClub/Stud/2-7 Razz-USD-22-44-202101.txt"


def _contexts(hand):
    hand.stats.getStats(hand)
    return decision_contexts(hand)


def test_native_27_razz_exposes_only_cards_dealt_before_the_decision(legacy_config):
    (hand,) = KingsClub(config=legacy_config, in_path=str(SOURCE), autostart=True).getProcessedHands()
    assert hand.gametype["category"] == "27_razz"
    contexts = _contexts(hand)
    first = next(c for c in contexts if c.player_id == "Player0" and c.street == 0)
    assert first.exposed_upcards_complete is True
    assert set(first.exposed_upcards) == {
        ("Player0", "THIRD", ("4d",)), ("Player1", "THIRD", ("Td",)),
        ("Player2", "THIRD", ("6c",)), ("Player3", "THIRD", ("3d",)),
        ("Player4", "THIRD", ("Qc",)), ("Player5", "THIRD", ("2s",)), ("Hero", "THIRD", ("Ah",)),
    }
    fourth = next(c for c in contexts if c.street == 1)
    assert ("Player1", "THIRD", ("Td",)) in fourth.exposed_upcards
    assert ("Player0", "FOURTH", ("Jc",)) in fourth.exposed_upcards
    assert ("Player5", "FOURTH", ("8c",)) in fourth.exposed_upcards
    assert not any(street == "FOURTH" and player == "Player1" for player, street, _ in fourth.exposed_upcards)
    assert fourth.exposed_upcards_complete is True
    sixth = next(c for c in contexts if c.street == 3)
    assert ("Player0", "SIXTH", ("Kc",)) in sixth.exposed_upcards
    assert sixth.exposed_upcards_complete is True

    # Changing a later card and a private card cannot affect third-street facts.
    changed = deepcopy(hand.holecards)
    hand.holecards["FIFTH"]["Player0"][0] = ["2h"]
    hand.holecards["THIRD"]["Hero"][1] = ["3c", "4c"]
    again = next(c for c in decision_contexts(hand) if c.action_no == first.action_no)
    assert again.exposed_upcards == first.exposed_upcards
    hand.holecards["SIXTH"].pop("Player0")
    incomplete = next(c for c in decision_contexts(hand) if c.action_no == sixth.action_no)
    assert incomplete.exposed_upcards_complete is False
    hand.holecards = changed
    hand.streets["FOURTH"] = ""
    unproven = next(c for c in decision_contexts(hand) if c.action_no == fourth.action_no)
    assert unproven.exposed_upcards_complete is False
    assert not any(street == "FOURTH" for _, street, _ in unproven.exposed_upcards)


def test_native_27_razz_public_cards_survive_sql_reload(importer, fresh_db, legacy_config, tmp_path):
    (native,) = KingsClub(config=legacy_config, in_path=str(SOURCE), autostart=True).getProcessedHands()
    expected = {(c.player_id, c.street, c.action_no): (c.exposed_upcards, c.exposed_upcards_complete)
                for c in _contexts(native)}
    copy = tmp_path / SOURCE.name
    shutil.copyfile(SOURCE, copy)
    importer.addImportFile(str(copy), "KingsClub")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    ((hand_id, site_id),) = cursor.fetchall()
    assert int(site_id) == 40091899
    restored = hand_factory(hand_id, legacy_config, fresh_db)
    contexts = _contexts(restored)
    # SQL does not retain deal-line provenance. Reconstructed showdown cards
    # must remain unknown until that evidence is persisted.
    assert {(c.player_id, c.street, c.action_no) for c in contexts} == set(expected)
    assert all(c.exposed_upcards_complete is False for c in contexts)
    first = next(c for c in contexts if c.player_id == "Player0" and c.street == 0)
    assert not first.exposed_upcards
