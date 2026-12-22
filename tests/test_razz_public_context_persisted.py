from decimal import Decimal
from pathlib import Path

from fpdb_3_legacy import Card, Hand
from fpdb_3_legacy.fixed_limit_eligibility import fixed_limit_timeline
from fpdb_3_legacy.player_situations import decision_contexts
from fpdb_3_legacy.razz_public_context import razz_public_board_at_decision

FIXTURE = Path(__file__).parent / "fixtures" / "hands" / "pokerstars" / "stud" / "razz.txt"


def _context(hand, action_no, cursor, hand_id):
    cursor.execute(
        "SELECT A.actionNo, A.street, A.actionType, P.name, A.numDiscarded "
        "FROM HandsActions A JOIN Players P ON P.id = A.playerId "
        "WHERE A.handId = ? ORDER BY A.actionNo",
        (hand_id,),
    )
    actions = {
        int(action_no): {
            "actionNo": int(action_no),
            "street": int(street),
            "actionType": action_type,
            "player": player,
            "numDiscarded": num_discarded,
        }
        for action_no, street, action_type, player, num_discarded in cursor.fetchall()
    }
    players = {seat[1]: {} for seat in hand.players}
    small_bet = Decimal(str(hand.gametype["sb"]))
    big_bet = Decimal(str(hand.gametype["bb"]))
    bet_sizes = {0: small_bet, 1: small_bet, 2: big_bet, 3: big_bet, 4: big_bet}
    starting_stacks = {seat[1]: Decimal(str(seat[2])) for seat in hand.players}
    legal = fixed_limit_timeline(hand.actions, hand.actionStreets, starting_stacks, bet_sizes, max_full_bets=4)
    contexts = decision_contexts(hand, players, actions, legal)
    matching = [context for context in contexts if context.action_no == action_no]
    assert matching, [(context.action_no, context.player_id, context.street) for context in contexts]
    return matching[0]


def test_hand_factory_roundtrip_keeps_razz_public_cards_prefix_safe(importer, fresh_db, legacy_config):
    importer.addImportFile(str(FIXTURE), "PokerStars")
    assert importer.runImport()[0] == 1
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()

    hand = Hand.hand_factory(hand_id, legacy_config, fresh_db)
    assert hand is not None
    assert hand.join_holecards("Player1", asList=True) == ["2h", "3d", "7s", "4c", "6s", "9h", "Qs"]
    third = _context(hand, 4, cursor, hand_id)
    fourth = _context(hand, 6, cursor, hand_id)

    assert third.exposed_upcards == (("Player1", "THIRD", ("7s",)), ("Player2", "THIRD", ("8d",)))
    assert fourth.exposed_upcards == (
        ("Player1", "THIRD", ("7s",)),
        ("Player2", "THIRD", ("8d",)),
        ("Player1", "FOURTH", ("4c",)),
        ("Player2", "FOURTH", ("Kd",)),
    )
    third_board = razz_public_board_at_decision(third)
    fourth_board = razz_public_board_at_decision(fourth)
    assert third_board is not None and third_board.ranks("Player1") == (7,)
    assert third_board.ranks("Player2") == (8,)
    assert fourth_board is not None and fourth_board.ranks("Player1") == (7, 4)
    assert fourth_board.ranks("Player2") == (8, 13)
    assert all("Qs" not in cards for _, _, cards in fourth.exposed_upcards)

    player2_id = cursor.execute("SELECT id FROM Players WHERE name = ?", ("Player2",)).fetchone()[0]
    cursor.execute("UPDATE HandsPlayers SET card4 = 0 WHERE handId = ? AND playerId = ?", (hand_id, player2_id))
    fresh_db.commit()
    incomplete = Hand.hand_factory(hand_id, legacy_config, fresh_db)
    assert incomplete is not None
    incomplete_fourth = _context(incomplete, 6, cursor, hand_id)
    incomplete_board = razz_public_board_at_decision(incomplete_fourth)
    assert incomplete_board is not None
    assert incomplete_board.ranks("Player2") is None
    assert incomplete_board.unknown_players == ("Player2",)
    assert incomplete_board.low_count_behind("Player1") is None

    cursor.execute(
        "SELECT card1, card2, card3, card4, card5, card6, card7 FROM HandsPlayers WHERE handId = ? AND playerId = ?",
        (hand_id, player2_id),
    )
    persisted = cursor.fetchone()
    decoded = [Card.valueSuitFromCard(card) for card in persisted]
    assert decoded[:3] == ["Ah", "5c", "8d"]
    assert decoded[3] == ""
