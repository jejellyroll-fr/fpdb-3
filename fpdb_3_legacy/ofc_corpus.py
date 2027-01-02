"""Minimize native OFC summaries for offline regression fixtures.

Only explicitly enumerated fields survive. Identifiers are replaced within
the supplied batch, and free text, paths, timestamps and table names are dropped.
"""

from decimal import Decimal, InvalidOperation

from fpdb_3_legacy.ofc_cards import CARD_DOMAIN, canonical_card


def _safe_amount(value):
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("Invalid OFC amount") from exc
    if not amount.is_finite():
        raise ValueError("Invalid OFC amount")
    return str(amount)


def _count(value):
    if (not isinstance(value, int) or isinstance(value, bool)) or value < 0:
        raise ValueError("Invalid OFC count")
    return value


def _aliases(summaries):
    names = set()
    for item in summaries:
        for field in ("result", "total"):
            names.update(((item.get(field) or {}).get("scores") or {}).keys())
        for field in ("fantasy_land", "payouts"):
            names.update(x["player"] for x in item.get(field) or [] if x.get("player"))
    return {name: f"Player {i + 1}" for i, name in enumerate(sorted(names))}


def redact_native_summaries(summaries: list[dict]) -> list[dict]:
    """Return a stable, linked projection without raw identifiers or free text."""
    aliases = _aliases(summaries)
    tables = {key: i + 1 for i, key in enumerate(sorted({str(x.get("table_id")) for x in summaries}))}
    hands = {key: i + 1 for i, key in enumerate(sorted({str(x["hand_id"]) for x in summaries}))}

    def score_block(block):
        if not block:
            return None
        out = {"scores": {aliases[name]: _safe_amount(score) for name, score in (block.get("scores") or {}).items()}}
        if isinstance(block.get("hand_number"), int):
            out["hand_number"] = block["hand_number"]
        return out

    redacted = []
    for item in summaries:
        rows = []
        for row in item.get("showdown_rows") or []:
            cards = [canonical_card(card) for card in row.get("cards") or []]
            if not all(card in CARD_DOMAIN for card in cards):
                raise ValueError("Invalid OFC card")
            role = row.get("row")
            if role not in (None, "top", "middle", "bottom"):
                raise ValueError("Invalid OFC row")
            rows.append({"cards": list(cards), "card_count": len(cards), "row": role})
        variant = item.get("variant")
        redacted.append(
            {
                "hand_id": hands[str(item["hand_id"])],
                "table_id": tables[str(item.get("table_id"))],
                "variant": variant
                if variant in ("pineapple", "classic", "unresolved", "ofc", "ofcp_27")
                else "unresolved",
                "result": score_block(item.get("result")),
                "total": score_block(item.get("total")),
                "fantasy_land": [
                    {
                        "player": aliases[x["player"]],
                        "button_moved": x.get("button_moved") if isinstance(x.get("button_moved"), bool) else None,
                    }
                    for x in item.get("fantasy_land") or []
                    if x.get("player") in aliases
                ],
                "payouts": [
                    {"player": aliases[x["player"]], "amount_displayed": _safe_amount(x.get("amount_displayed"))}
                    for x in item.get("payouts") or []
                    if x.get("player") in aliases
                ],
                "game_start": (
                    {"planned_hands": _count(item["game_start"]["planned_hands"])} if item.get("game_start") else None
                ),
                "game_complete": (
                    {"hands_played": _count(item["game_complete"]["hands_played"])}
                    if item.get("game_complete")
                    else None
                ),
                "showdown_rows": rows,
            }
        )
    return redacted
