"""Conservative attribution of OFC rows from explicit source evidence."""

from collections import Counter

from fpdb_3_legacy.ofc_cards import CARD_DOMAIN, canonical_card

ROW_SIZES = {"top": 3, "middle": 5, "bottom": 5}


def attribute_ofc_rows(rows: list[dict]) -> dict:
    """Keep ambiguous rows separate. A caller must supply a proven source link.

    Card strength and payload order never establish ownership or a row role.
    Rows with conflicting cards or destination slots are withheld together.
    """
    errors = []
    cards_seen = Counter(canonical_card(card) for row in rows for card in row.get("cards", []))
    destinations = Counter(
        (row.get("player"), row.get("row"))
        for row in rows
        if row.get("player") and row.get("row") in ROW_SIZES and row.get("source")
    )
    assigned = {}
    unassigned = []
    for row in rows:
        cards = [canonical_card(card) for card in row.get("cards", [])]
        role = row.get("row")
        player = row.get("player")
        valid = True
        if len(cards) not in (3, 5) or any(card not in CARD_DOMAIN for card in cards):
            errors.append("Invalid OFC card domain or row size")
            valid = False
        if role is not None and (role not in ROW_SIZES or len(cards) != ROW_SIZES[role]):
            errors.append("Invalid OFC row role or capacity")
            valid = False
        if any(cards_seen[card] > 1 for card in cards):
            errors.append("Duplicate card in simultaneous OFC rows")
            valid = False
        if player and role in ROW_SIZES and row.get("source") and destinations[player, role] > 1:
            errors.append("Conflicting OFC rows for player and role")
            valid = False
        if valid and player and role in ROW_SIZES and row.get("source"):
            assigned.setdefault(player, {})[role] = cards
        else:
            unassigned.append({**row, "cards": cards})
    return {"assigned": assigned, "unassigned": unassigned, "errors": errors}
