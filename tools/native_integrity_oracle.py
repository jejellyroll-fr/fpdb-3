"""Independent iPoker XML ledger for native-import QA.

This module deliberately does not import the FPDB parser. It preserves amounts
as written in the XML and never infers pots or awards from action totals.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path

from defusedxml import ElementTree

# iPoker action codes with unambiguous voluntary decisions. Code 7 (all-in)
# can also represent a forced contribution, so it is counted separately.
DECISION_CODES = frozenset({"0", "3", "4", "5", "6"})


def ipoker_ledger(data: bytes) -> list[dict]:
    """Read each game separately and retain the source's seat and board evidence."""
    root = ElementTree.fromstring(data)
    games = []
    for game in root.iter("game"):
        players = []
        seats = set()
        names = set()
        for player in game.findall("./general/players/player"):
            name = player.get("name", "")
            if not name.strip():
                continue
            seat = player.get("seat")
            if seat is None or seat in seats or name in names:
                raise ValueError(f"Invalid or duplicate occupied seat in game {game.get('gamecode')}")
            seats.add(seat)
            names.add(name)
            players.append(
                {
                    "attributes": dict(player.attrib),
                    "children": [
                        {"tag": child.tag, "attributes": dict(child.attrib), "text": child.text} for child in player
                    ],
                }
            )

        rounds = []
        for street in game.findall("round"):
            actions = []
            for action in street.findall("action"):
                if action.get("player") not in names:
                    raise ValueError(f"Unknown action player in game {game.get('gamecode')}")
                actions.append(dict(action.attrib))
            cards = [
                {"attributes": dict(card.attrib), "text": (card.text or "").strip()} for card in street.findall("cards")
            ]
            rounds.append({"number": street.get("no"), "actions": actions, "cards": cards})
        games.append({"gamecode": game.get("gamecode"), "players": players, "rounds": rounds})
    return games


def summarize_ipoker(data: bytes) -> dict:
    """Summarize source counts without publishing player names or hand contents."""
    games = ipoker_ledger(data)
    actions = [action for game in games for street in game["rounds"] for action in street["actions"]]
    players = [player for game in games for player in game["players"]]
    attributes = [player["attributes"] for player in players]
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "hands": len(games),
        "occupied_seats": len(players),
        "actions": len(actions),
        "decisions": sum(action.get("type") in DECISION_CODES for action in actions),
        "all_in_actions": sum(action.get("type") == "7" for action in actions),
        "knockout_children": sum(child["tag"] == "knockout" for player in players for child in player["children"]),
        "cashout_fields": sum("cashout" in attrs for attrs in attributes),
        "cashout_fee_fields": sum("cashout_fee" in attrs for attrs in attributes),
        "rakeamount_fields": sum("rakeamount" in attrs for attrs in attributes),
        "board_award_fields": sum(key in attrs for attrs in attributes for key in ("board1win", "board2win")),
    }


def summarize_text(data: bytes, room: str) -> dict:
    """Count explicitly recorded seat and betting lines in selected text formats.

    Counts posts as actions, and bets/calls/raises/checks/folds/completes as
    decisions. Showdown, awards, and card lines are outside these counts.
    """
    header = {"Everleaf": r"(?m)^Everleaf Gaming Game #", "Winamax": r"(?m)^Winamax Poker - "}[room]
    # The protocol markers and betting verbs are ASCII. Some older histories
    # use a legacy code page, so decode only for line matching.
    blocks = re.split(header, data.decode("cp1252", errors="replace"))[1:]
    seats = actions = decisions = 0
    for block in blocks:
        names = set(re.findall(r"(?m)^Seat \d+: (.*?) \(", block))
        seats += len(names)
        if not names:
            continue
        actors = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
        pattern = rf"(?m)^({actors}):?\s+(posts|bets|calls|raises|checks|folds|completes)\b"
        verbs = [match.group(2) for match in re.finditer(pattern, block)]
        actions += len(verbs)
        decisions += sum(verb != "posts" for verb in verbs)
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "hands": len(blocks),
        "occupied_seats": seats,
        "actions": actions,
        "decisions": decisions,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--text-room", choices=("Everleaf", "Winamax"), help="Count text histories instead of iPoker XML"
    )
    parser.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    summarize = (lambda data: summarize_text(data, args.text_room)) if args.text_room else summarize_ipoker
    print(json.dumps({str(path): summarize(path.read_bytes()) for path in args.files}, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
