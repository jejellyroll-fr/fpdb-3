"""Read-only adapters for saved OFC captures and native summaries.

The adapter never converts points to money or constructs a generic Hand.
"""

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any

from fpdb_3_legacy.http_capture_ofc import OFCHand, OFCPlayerState, build_ofc_hand
from fpdb_3_legacy.ofc_row_evidence import attribute_ofc_rows


def _number(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid OFC numeric value") from exc
    if not number.is_finite():
        raise ValueError("Invalid OFC numeric value")
    return number


def _variant(game: dict, explicit: Any = None, *, category_is_variant: bool = False) -> dict:
    category = game.get("category")
    label = str(game.get("label") or "").lower()
    declared = explicit or game.get("ofc_variant")
    evidence = []
    if category in ("ofcp", "ofcp_27"):
        evidence.append(("category", "pineapple"))
    if declared in ("pineapple", "ofcp", "ofcp_27"):
        evidence.append(("declared", "pineapple"))
    elif declared in ("classic", "ofc"):
        evidence.append(("declared", "classic"))
    if "pineapple" in label or "ofc/p" in label:
        evidence.append(("label", "pineapple"))
    if category_is_variant and category == "ofc" and not declared and not evidence:
        evidence.append(("category", "classic"))
    kinds = {kind for _, kind in evidence}
    conflict = len(kinds) > 1
    kind = next(iter(kinds)) if len(kinds) == 1 else None
    return {
        "family": "ofc",
        "variant": declared or category or "unresolved",
        "pineapple": (kind == "pineapple") if kind else None,
        "deuce_to_seven": category == "ofcp_27" or declared == "ofcp_27" or "2-7" in label,
        "rows": {"top": 3, "middle": 5, "bottom": 5},
        "hand_py_importable": False,
        "evidence": evidence,
        "conflict": conflict,
    }


def _adapt_http(data: dict, game: dict) -> OFCHand:  # noqa: C901, PLR0912
    # The legacy constructor expects numeric stacks. Restore unknowns after
    # building from a private copy rather than altering the capture.
    private = deepcopy(data)
    for player in private.get("players", []):
        if player.get("starting_stack") is None:
            player["starting_stack"] = 0
    hand = build_ofc_hand(private)
    total = data.get("ofc_total") or {}
    if isinstance(total, dict) and isinstance(total.get("scores"), dict):
        hand.result.setdefault("total_scores", deepcopy(total["scores"]))
    for player, source in zip(hand.players, data.get("players", []), strict=True):
        player.starting_stack = _number(source.get("starting_stack"))
        if player.name not in hand.result.get("points_settled", {}):
            player.points = None
        if not any(c.get("player") == player.name for c in hand.result.get("collections") or []):
            player.collected = None
    declared = data.get("ofc_variant")
    hand.variant = _variant(
        game, declared.get("variant") if isinstance(declared, dict) else None, category_is_variant=True
    )
    rows = data.get("ofc_showdown_rows") or []
    if rows:
        evidence = attribute_ofc_rows(rows)
        players = {player.name: player for player in hand.players}
        unassigned = list(hand.result.get("unassigned_rows") or [])
        unassigned.extend(evidence["unassigned"])
        for owner, board in evidence["assigned"].items():
            if owner not in players:
                player = OFCPlayerState(owner, None, None, points=None, collected=None)
                hand.players.append(player)
                players[owner] = player
            player = players[owner]
            for role, cards in board.items():
                existing = getattr(player, role)
                if not existing:
                    setattr(player, role, list(cards))
                elif existing != cards:
                    unassigned.append({"cards": list(cards), "row": role, "source": "conflicting evidence"})
        hand.result["unassigned_rows"] = unassigned
        hand.validation.setdefault("errors", []).extend(evidence["errors"])
        if evidence["errors"]:
            hand.validation["valid"] = False
    hero = data.get("hero")
    if isinstance(hero, str) and any(p.name == hero for p in hand.players):
        hand.result["hero"] = hero
    return hand


def _include_proven_owners(players, assigned):
    players = list(players)
    listed = {p.get("name") for p in players}
    for owner in assigned:
        if owner not in listed:
            players.append({"name": owner, "seat_idx": None, "starting_stack": None})
    return players


def _attach_events(hand, data):
    """Retain explicitly supplied canonical events and verify them against rows."""
    events = data.get("ofc_events")
    if not isinstance(events, list) or not events:
        return hand
    from fpdb_3_legacy.ofc_replay_projection import project_saved_ofc_events

    hand.result["ofc_events"] = deepcopy(events)
    for key in ("ofc_event_variant", "ofc_rule_profile"):
        if isinstance(data.get(key), str):
            hand.result[key] = data[key]
    hand.validation["verified_timeline"] = True
    if not project_saved_ofc_events(hand):
        hand.validation["verified_timeline"] = False
    return hand


def adapt_ofc_capture(data: dict[str, Any]) -> OFCHand:  # noqa: C901
    """Adapt an HTTP envelope, native envelope or the native summary format."""
    if not isinstance(data, dict) or data.get("hand_id") is None:
        raise ValueError("OFC capture requires a hand id")
    game = data.get("game")
    native = isinstance(game, dict) and (
        (data.get("metadata") or {}).get("adapter") == "swc_native"
        or "scores" in (data.get("ofc_result") or {})
        and "points_settled" not in (data.get("ofc_result") or {})
    )
    summary = (
        game is None
        and "variant" in data
        and all(key in data for key in ("result", "total", "showdown_rows", "fantasy_land", "payouts"))
    )
    if summary:
        variant = _variant({}, data["variant"])
        result = data.get("result") or {}
        total = data.get("total") or {}
        rows = data.get("showdown_rows") or []
        players = []
        site = "SealsWithClubs"
        timeline = []
        extras = {key: deepcopy(data.get(key)) for key in ("fantasy_land", "payouts", "game_start", "game_complete")}
    elif isinstance(game, dict) and game.get("base") == "ofc":
        if not native:
            return _attach_events(_adapt_http(data, game), data)
        variant = _variant(game)
        result = data.get("ofc_result") or {}
        total = data.get("ofc_total") or {}
        rows = data.get("ofc_showdown_rows") or []
        players = data.get("players") or []
        site = data.get("site")
        timeline = []  # Native commits alone do not prove placements.
        extras = {
            "fantasy_land": deepcopy(data.get("ofc_fantasy_land")),
            "payouts": deepcopy(data.get("ofc_payouts")),
            "game_start": deepcopy(data.get("ofc_game_start")),
            "game_complete": deepcopy(data.get("ofc_game_complete")),
        }
    else:
        raise ValueError("Not a recognized OFC capture")
    if site is None or not isinstance(result, dict) or not isinstance(total, dict):
        raise ValueError("Malformed OFC capture")
    scores = result.get("scores") or {}
    totals = total.get("scores") or {}
    if not isinstance(scores, dict) or not isinstance(totals, dict):
        raise ValueError("Malformed OFC scores")
    for value in (*scores.values(), *totals.values()):
        _number(value)
    evidence = attribute_ofc_rows(rows)
    players = _include_proven_owners(players, evidence["assigned"])
    states = []
    for player in players:
        name = player.get("name")
        if not name:
            raise ValueError("OFC player requires a name")
        board = evidence["assigned"].get(name, {})
        states.append(
            OFCPlayerState(
                name=name,
                seat_idx=player.get("seat_idx"),
                starting_stack=_number(player.get("starting_stack")),
                top=board.get("top", []),
                middle=board.get("middle", []),
                bottom=board.get("bottom", []),
                points=_number(scores.get(name)),
                collected=None,
            )
        )
    hand = OFCHand(
        site=site,
        hand_id=data["hand_id"],
        table_id=data.get("table_id"),
        timestamp=data.get("timestamp"),
        variant=variant,
        players=states,
        rounds=timeline,
        result={
            "points_settled": deepcopy(scores),
            "total_scores": deepcopy(totals),
            "unassigned_rows": evidence["unassigned"],
            **extras,
        },
        validation={"valid": not evidence["errors"], "errors": evidence["errors"], "warnings": []},
        raw_refs=list(data.get("raw_refs") or []),
    )
    hero = data.get("hero")
    if isinstance(hero, str) and any(p.name == hero for p in hand.players):
        hand.result["hero"] = hero
    return _attach_events(hand, data)


def ofc_capabilities(hand: OFCHand) -> dict[str, bool]:
    """Report available evidence without upgrading partial timelines."""
    from fpdb_3_legacy.ofc_replay_projection import project_saved_ofc_events

    verified = bool(project_saved_ofc_events(hand))
    return {
        "settlement": bool(hand.result.get("points_settled")),
        "attributed_boards": any(p.top or p.middle or p.bottom for p in hand.players),
        "partial_timeline": bool(hand.rounds or project_saved_ofc_events(hand, allow_partial=True)),
        "verified_timeline": verified,
    }
