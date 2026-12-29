"""Deterministic, labelled synthetic populations derived from repository Draw fixtures."""

from __future__ import annotations

import hashlib
import json
import random
import re
from collections import Counter
from pathlib import Path

FIXTURES = ("5card_draw.txt", "badugi.txt", "triple_draw.txt")
PLAYER_NAMES = {
    "5card_draw.txt": ("Player1", "Player2"),
    "badugi.txt": ("Player1", "Player2", "Player3", "Player4"),
    "triple_draw.txt": ("Hero", "rumble1111", "Eisenherz73", "cypis28", "bakter9", "TheLabman"),
}
VARIANTS = {"5card_draw.txt": "fivedraw", "badugi.txt": "badugi", "triple_draw.txt": "27_3draw"}
HAND_HEADER = re.compile(r"(?m)^(PokerStars (?:Hand|Game) #)\d+")
FIRST_HAND = 98000000000


def identity_digest(ids):
    """Hash ordered site hand IDs without collecting the population."""
    digest = hashlib.sha256()
    count = 0
    for hand_id in ids:
        digest.update(f"{int(hand_id)}\n".encode())
        count += 1
    return count, digest.hexdigest()


def expected_identity(start, count):
    return identity_digest(range(FIRST_HAND + start, FIRST_HAND + start + count))


def generate_population(root: Path, destination: Path, count: int, seed: int, *, start: int = 0) -> dict:
    """Write one importable history and a reproducible manifest without retaining all hands."""
    if count < 0 or start < 0:
        raise ValueError("count and start must be non-negative")
    rng = random.Random(seed)  # nosec B311 - deterministic synthetic data
    base = root / "tests/fixtures/hands/pokerstars/draw"
    templates = {name: (base / name).read_text(encoding="utf-8") for name in FIXTURES}
    provenance = {name: hashlib.sha256(text.encode()).hexdigest() for name, text in templates.items()}
    digest = hashlib.sha256()
    distributions: dict[str, Counter] = {key: Counter() for key in ("variant", "rounds", "seats", "action_length")}
    all_in = 0
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", encoding="utf-8", newline="\n") as output:
        for index in range(start + count):
            name = rng.choice(FIXTURES)
            rotation = rng.randrange(8)
            vary_draw = name == "triple_draw.txt" and rng.randrange(2)
            if index < start:
                continue
            source = templates[name]
            if name == "badugi.txt":
                # The source fixture awards 5700 against 4500 in contributions
                # and gives the bettor only 1500 chips. Use a conserved pot and
                # sufficient stacks in the synthetic benchmark copy only.
                source = (source.replace("(1500 in chips)", "(5000 in chips)")
                          .replace("Player3 collected 5700 from pot", "Player3 collected 4500 from pot")
                          .replace("Total pot 5700 |", "Total pot 4500 |")
                          .replace("won (5700)", "won (4500)"))
            names = PLAYER_NAMES[name]
            # Replace names in one pass so rotations cannot cascade.
            pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, names)) + r")\b")
            replacements = {player: f"Draw{(seat + rotation) % 12}" for seat, player in enumerate(names)}
            source = pattern.sub(lambda match, names_by_token=replacements: names_by_token[match.group()], source)
            source, changed = HAND_HEADER.subn(
                lambda match, hand_index=index: match.group(1) + str(FIRST_HAND + hand_index), source, count=1
            )
            if changed != 1:
                raise ValueError(f"missing hand header in {name}")
            # Vary a declared draw count in the synthetic Triple Draw line.
            if vary_draw:
                source = source.replace("discards 2 cards", "discards 3 cards", 1)
            block = source.rstrip() + "\n\n"
            output.write(block)
            digest.update(block.encode())
            rounds = len(re.findall(r"(?m)^\*\*\* (?:FIRST |SECOND |THIRD )?DRAW \*\*\*", source))
            actions = len(re.findall(r"(?m)^\w+: (?:folds|calls|raises|checks|bets|stands pat|discards)", source))
            distributions["variant"][VARIANTS[name]] += 1
            distributions["rounds"][str(rounds)] += 1
            distributions["seats"][str(len(names))] += 1
            distributions["action_length"][str(actions)] += 1
            all_in += "all-in" in source
    manifest = {
        "seed": seed, "hands": count, "sha256": digest.hexdigest(), "fixture_sha256": provenance,
        "distribution": {key: dict(sorted(values.items())) for key, values in distributions.items()},
        "all_in_hands": all_in,
        "policy": "synthetic rotations and draw-count variation; Badugi stacks and pot corrected (v2)",
    }
    if start:
        manifest["start"] = start
    return manifest


def manifest_digest(manifest: dict) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
