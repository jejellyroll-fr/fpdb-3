"""Decision facts must remain local when a mixed session switches game families."""

from copy import deepcopy
from dataclasses import replace

from test_27_razz_public_cards_1498 import SOURCE as STUD_SOURCE
from test_phenom_converter import HISTORY

from fpdb_3_legacy.Hand import hand_factory
from fpdb_3_legacy.KingsClubToFpdb import KingsClub
from fpdb_3_legacy.PhenomToFpdb import Phenom
from fpdb_3_legacy.player_situations import decision_contexts, enumerate_situations
from fpdb_3_legacy.raise_eligibility import hand_decision_timeline


def _snapshot(hand):
    hand.stats.getStats(hand)
    timeline = hand_decision_timeline(hand)
    return decision_contexts(hand, legal_decisions=timeline.decisions)


def test_independent_stud_and_draw_prefixes(legacy_config, tmp_path):
    (stud,) = KingsClub(config=legacy_config, in_path=str(STUD_SOURCE), autostart=True).getProcessedHands()
    path = tmp_path / "draw.txt"
    path.write_text(HISTORY, encoding="utf-8")
    (draw,) = Phenom(config=legacy_config, in_path=str(path), autostart=True).getProcessedHands()
    stud_alone, draw_alone = _snapshot(deepcopy(stud)), _snapshot(deepcopy(draw))
    assert stud_alone and draw_alone
    assert all(c.variant == "27_razz" and c.draw_number is None for c in stud_alone)
    assert any(c.exposed_upcards for c in stud_alone)
    assert all(c.variant == "27_3draw" and c.exposed_upcards is None for c in draw_alone)
    assert all(not c.draw_observations for c in draw_alone if c.draw_number is None)
    assert any(c.draw_number == 3 and c.previous_cards_drawn is not None for c in draw_alone)

    # Repeated projections of independently parsed hands remain stable.
    assert _snapshot(stud) == stud_alone
    assert _snapshot(draw) == draw_alone
    assert _snapshot(stud) == stud_alone
    assert _snapshot(draw) == draw_alone


def test_mixed_import_and_reload_preserve_stud_draw_stud_boundaries(importer, fresh_db, legacy_config, tmp_path):
    stud = STUD_SOURCE.read_text(encoding="utf-8")
    first, draw, last = (tmp_path / name for name in ("1-stud.txt", "2-draw.txt", "3-stud.txt"))
    first.write_text(stud, encoding="utf-8")
    draw.write_text(HISTORY, encoding="utf-8")
    last.write_text(stud.replace("#40091899:", "#40091900:", 1), encoding="utf-8")
    for path, site in ((first, "KingsClub"), (draw, "Phenom"), (last, "KingsClub")):
        importer.addImportFile(str(path), site)
    assert importer.runImport()[0] == 3
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id, siteHandNo FROM Hands")
    ids = {str(number): hand_id for hand_id, number in cursor.fetchall()}
    assert set(ids) == {"40091899", "171", "40091900"}

    def reload(number):
        hand = hand_factory(ids[number], legacy_config, fresh_db)
        return tuple(replace(context, hand_id=0) for context in _snapshot(hand))

    first_contexts, draw_contexts, last_contexts = map(reload, ("40091899", "171", "40091900"))
    assert first_contexts and draw_contexts and last_contexts
    assert first_contexts == last_contexts
    assert all(c.variant == "27_razz" and c.draw_number is None for c in first_contexts)
    assert all(c.variant == "27_3draw" and c.exposed_upcards is None for c in draw_contexts)
    assert any(c.draw_number is not None for c in draw_contexts)


def test_ambiguous_names_and_seats_do_not_join_decisions(legacy_config):
    (hand,) = KingsClub(config=legacy_config, in_path=str(STUD_SOURCE), autostart=True).getProcessedHands()
    assert _snapshot(hand)
    original = list(hand.players)
    seat, name, stack, *_ = original[0]
    for duplicate in ((99, name, stack), (seat, "another actor", stack)):
        hand.players = [*original, duplicate]
        assert enumerate_situations(hand) == ()
        assert decision_contexts(hand) == ()
    hand.players = original
    assert decision_contexts(hand)
