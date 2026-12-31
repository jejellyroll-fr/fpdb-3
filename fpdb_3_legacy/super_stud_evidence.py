"""Observed Super Stud deals, selections and shows, kept apart from live cards.

HandsPlayers has twenty card slots. Super Stud uses at most five live cards.
For this category only, slots 8–12 store the initial deal, 13–15 the explicit
selection and 16–20 the explicit five-card show. A negative value denotes
an observed unknown slot and zero denotes an absent slot.
"""

from fpdb_3_legacy import Card

STREETS = ("FOURTH", "FIFTH", "SIXTH", "SEVENTH")


def store_super_stud(hand, name, stats):
    deals = hand.superStudDeals.get(name)
    selections = hand.superStudSelections.get(name)
    shows = hand.superStudShows.get(name)
    for i, card in enumerate(hand.join_holecards(name, asList=True), 1):
        stats[f"card{i}"] = Card.encodeCard(card) or -1
    for start, cards in ((8, deals), (13, selections), (16, shows)):
        for offset, card in enumerate(cards or ()):
            stats[f"card{start + offset}"] = Card.encodeCard(card) or -1


def restore_super_stud(hand, name, cards):
    def decode(start, end):
        return [Card.valueSuitFromCard(card) if card and card > 0 else "0x" for card in cards[start - 1 : end]]

    if any(cards[7:12]):
        hand.superStudDeals[name] = decode(8, 12)
    if any(cards[12:15]):
        selection = decode(13, 15)
        hand.superStudSelections[name] = selection
    else:
        selection = ["0x"] * 3
    if any(cards[:3]) or name in hand.superStudDeals or name in hand.superStudSelections:
        hand.addHoleCards("THIRD", name, closed=selection[:2], open=selection[2:])
    if any(cards[15:20]):
        hand.superStudShows[name] = decode(16, 20)
        hand.shown.add(name)
    for index, street in enumerate(STREETS, 4):
        if cards[index - 1]:
            card = decode(index, index)
            hand.addHoleCards(street, name, **({"closed": card} if street == "SEVENTH" else {"open": card}))
