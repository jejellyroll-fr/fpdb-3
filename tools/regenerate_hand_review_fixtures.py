"""Regenerate the pinned preflop review contract fixtures (#1279).

The fixtures pin what the version 1 builder actually produces, so FPDB and
PreflopAdvisor can both read the same bytes and detect drift without a
network or a runtime dependency: every scenario hand is synthetic (seat
names P1..P6, site "Fixture", fixed ids and timestamps), run through
:func:`build_hand_review` / :func:`review_document` exactly as a real
export would, and serialized with the payload module's own ``dumps``.

Run from the repository root, as a module so the application package is
importable without path manipulation:

    python -m tools.regenerate_hand_review_fixtures           # write fixtures + manifest
    python -m tools.regenerate_hand_review_fixtures --check   # verify, exit 1 on drift

The tests in tests/test_hand_review_contract.py assert the pinned bytes
against facts computed by hand, independently of this generator.
"""

from __future__ import annotations

import hashlib
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

from fpdb_3_legacy.hand_review_payload import (
    FULL_SCHEMA,
    FULL_VERSION,
    PAYLOAD_VERSION,
    SCHEMA,
    SOURCE,
    build_full_review,
    build_hand_review,
    dumps,
    full_review_document,
    review_document,
    review_hands,
)

#: Bumped whenever the pinned facts are re-examined and re-approved.
REVISION: Final = 1

#: Where the pinned fixtures live; the copy PreflopAdvisor vendors. Resolved
#: from this file, so the command works from any working directory.
FIXTURE_DIR: Final = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "hand_review_contract"

#: Fixed values so the bytes never depend on when or where they were made.
FIXED_GENERATED_AT: Final = "2024-01-01T00:00:00"
FIXED_PLAYED_AT: Final = datetime(2024, 1, 1, 12, 0, 0)
SITE: Final = "Fixture"
TABLE: Final = "Fixture Table"

D = Decimal


def make_hand(
    *,
    seats: list[tuple[int, str]],
    stacks: dict[str, str],
    hero: str,
    sb: str,
    bb: str,
    small_blind: str,
    big_blind: str,
    preflop: list[tuple],
    cards: dict[str, list[str]],
    hand_id: str,
    category: str = "holdem",
    limit: str = "nl",
    game_type: str = "ring",
    button: int | None = None,
    posts: list[tuple] | None = None,
    streets: dict[str, list[tuple]] | None = None,
    board: dict[str, list[str]] | None = None,
    extra: dict[str, Any] | None = None,
    stored_id: int | None = None,
) -> SimpleNamespace:
    """One synthetic hand in the shape the payload builder reads.

    Action tuples follow the parsers' shape: ``(name, "folds")``,
    ``(name, "checks")``, ``(name, "calls", amount_added, all_in?)``,
    ``(name, "bets", amount_added, all_in?)`` and
    ``(name, "raises", amount_added, street_total_to, None, all_in?)`` --
    the builder reads a raise's ``to`` and its all-in flag, and a call's
    added amount and its all-in flag.
    """
    if posts is None:
        posts = [
            (small_blind, "small blind", D(sb), False),
            (big_blind, "big blind", D(bb), False),
        ]
    actions: dict[str, list[tuple]] = {"BLINDSANTES": posts, "PREFLOP": preflop}
    if streets:
        actions.update(streets)
    hand = SimpleNamespace(
        gametype={"category": category, "limitType": limit, "type": game_type, "currency": "USD"},
        hero=hero,
        sb=sb,
        bb=bb,
        sitout=set(),
        players=[[seat, name, stacks[name], None, None] for seat, name in seats],
        buttonpos=button,
        actions=actions,
        handid=hand_id,
        sitename=SITE,
        tablename=TABLE,
        startTime=FIXED_PLAYED_AT,
        board=board or {},
        join_holecards=lambda player, asList=True: list(cards.get(player, [])),
    )
    if stored_id is not None:
        hand.handid_selected = stored_id
    for key, value in (extra or {}).items():
        setattr(hand, key, value)
    return hand


#: The six-max table the spot scenarios share: P5 posts the small blind,
#: P6 the big blind, the button sits on P4, so the acting order names
#: P1..P6 UTG, MP, CO, BU, SB, BB.
SIX_SEATS: Final = [(1, "P1"), (2, "P2"), (3, "P3"), (4, "P4"), (5, "P5"), (6, "P6")]
SIX_STACKS: Final = {f"P{seat}": "100" for seat in range(1, 7)}
PLO_CARDS: Final = ["Ah", "Kh", "Qd", "Jc"]
NL_CARDS: Final = ["Ah", "Kd"]


def _hu(seats_cards: list[str], **overrides: Any) -> SimpleNamespace:
    """A heads-up hand: P1 posts the small blind and acts first, P2 the big blind."""
    options: dict[str, Any] = {
        "seats": [(1, "P1"), (2, "P2")],
        "stacks": {"P1": "100", "P2": "100"},
        "hero": "P2",
        "sb": "0.5",
        "bb": "1",
        "small_blind": "P1",
        "big_blind": "P2",
        "cards": {"P2": seats_cards},
    }
    options.update(overrides)
    return make_hand(**options)


def _six(
    preflop: list[tuple], *, hero: str, cards: list[str], stacks: dict[str, str] | None = None, **overrides: Any
) -> SimpleNamespace:
    """A six-max hand on the shared table; the blinds are P5/P6, button P4."""
    options: dict[str, Any] = {
        "seats": SIX_SEATS,
        "stacks": stacks or SIX_STACKS,
        "hero": hero,
        "sb": "0.5",
        "bb": "1",
        "small_blind": "P5",
        "big_blind": "P6",
        "button": 4,
        "preflop": preflop,
        "cards": {hero: cards},
    }
    options.update(overrides)
    return make_hand(**options)


def scenario_hu_plo4_open_fold_call() -> dict[str, Any]:
    """PLO4 heads-up 100 BB: the small blind opens to 3 BB, the big blind folds or calls.

    The pair shares one prefix; only the hero's answer differs. The fold's
    ``amount_bb`` is 0 -- pinned here as the explicit fact #1279 exists to
    make unambiguous for every reader.
    """
    opening = [("P1", "raises", D("2.5"), D("3"), None, False)]
    fold = _hu(PLO_CARDS, category="omahahi", limit="pl", preflop=opening + [("P2", "folds")], hand_id="H9001")
    call = _hu(PLO_CARDS, category="omahahi", limit="pl", preflop=opening + [("P2", "calls", D("2"))], hand_id="H9002")
    reviews = [
        build_hand_review(fold, fpdb_hand_id=9001, selected_decision=1),
        build_hand_review(call, fpdb_hand_id=9002, selected_decision=1),
    ]
    return review_document(reviews, generated_at=FIXED_GENERATED_AT)


def scenario_limp_check() -> dict[str, Any]:
    """Heads-up NL: the small blind limps, the big blind checks."""
    hand = _hu(NL_CARDS, preflop=[("P1", "calls", D("0.5")), ("P2", "checks")], hand_id="H9010")
    return review_document(
        [build_hand_review(hand, fpdb_hand_id=9010, selected_decision=1)], generated_at=FIXED_GENERATED_AT
    )


def scenario_bu_spots() -> dict[str, Any]:
    """Six-max PLO: the button unopened, and the button facing a genuine limper.

    The two hero decisions must stay visibly distinct -- the unopened pot is
    1.5 BB, the limped pot 2.5 BB -- because #1280's spot predicates read
    exactly this difference.
    """
    unopened = _six(
        [
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "raises", D("3"), D("3"), None, False),
            ("P5", "folds"),
            ("P6", "folds"),
        ],
        hero="P4",
        cards=PLO_CARDS,
        category="omahahi",
        limit="pl",
        hand_id="H9020",
    )
    limped = _six(
        [
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "calls", D("1")),
            ("P4", "raises", D("4"), D("4"), None, False),
            ("P5", "folds"),
            ("P6", "folds"),
        ],
        hero="P4",
        cards=PLO_CARDS,
        category="omahahi",
        limit="pl",
        hand_id="H9021",
    )
    reviews = [
        build_hand_review(unopened, fpdb_hand_id=9020, selected_decision=3),
        build_hand_review(limped, fpdb_hand_id=9021, selected_decision=3),
    ]
    return review_document(reviews, generated_at=FIXED_GENERATED_AT)


def scenario_squeeze() -> dict[str, Any]:
    """Six-max NL: CO opens to 3, BU calls, the small blind squeezes to 10."""
    hand = _six(
        [
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "raises", D("3"), D("3"), None, False),
            ("P4", "calls", D("3")),
            ("P5", "raises", D("9.5"), D("10"), None, False),
            ("P6", "folds"),
            ("P3", "folds"),
            ("P4", "folds"),
        ],
        hero="P5",
        cards=NL_CARDS,
        hand_id="H9030",
    )
    return review_document(
        [build_hand_review(hand, fpdb_hand_id=9030, selected_decision=4)], generated_at=FIXED_GENERATED_AT
    )


def scenario_all_in_raise() -> dict[str, Any]:
    """Six-max NL: the cutoff open-shoves 12 BB and the big blind calls."""
    stacks = dict(SIX_STACKS)
    stacks["P3"] = "12"
    hand = _six(
        [
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "raises", D("12"), D("12"), None, True),
            ("P4", "folds"),
            ("P5", "folds"),
            ("P6", "calls", D("11")),
        ],
        hero="P3",
        cards=NL_CARDS,
        stacks=stacks,
        hand_id="H9040",
    )
    return review_document(
        [build_hand_review(hand, fpdb_hand_id=9040, selected_decision=2)], generated_at=FIXED_GENERATED_AT
    )


def scenario_two_hero_turns() -> dict[str, Any]:
    """Six-max NL: the big blind 3-bets and then calls a 4-bet -- two hero turns.

    The second turn is the selected decision; ``hero_decisions`` pins both
    indices so a reader can tell the selection from the full set.
    """
    hand = _six(
        [
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "raises", D("3"), D("3"), None, False),
            ("P5", "folds"),
            ("P6", "raises", D("8"), D("9"), None, False),
            ("P4", "raises", D("17"), D("20"), None, False),
            ("P6", "calls", D("11")),
        ],
        hero="P6",
        cards=NL_CARDS,
        hand_id="H9050",
    )
    return review_document(
        [build_hand_review(hand, fpdb_hand_id=9050, selected_decision=7)], generated_at=FIXED_GENERATED_AT
    )


def scenario_short_stack_numbers() -> dict[str, Any]:
    """The issue's arithmetic, pinned fact by fact.

    Stakes 0.4/1: the pot starts at 1.4 BB. The button opens to 3.5, the
    small blind calls all-in to 2 (adding 1.6), and the big blind faces a
    6.5 BB pot with 2.5 BB to call.
    """
    stacks = dict(SIX_STACKS)
    stacks["P5"] = "2"
    hand = _six(
        [
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "raises", D("3.5"), D("3.5"), None, False),
            ("P5", "calls", D("1.6"), True),
            ("P6", "folds"),
        ],
        hero="P6",
        cards=NL_CARDS,
        stacks=stacks,
        sb="0.4",
        hand_id="H9060",
    )
    return review_document(
        [build_hand_review(hand, fpdb_hand_id=9060, selected_decision=5)], generated_at=FIXED_GENERATED_AT
    )


def scenario_games() -> dict[str, Any]:
    """One supported example per game: NL, PLO, PLO8 and PLO5 high."""
    games = [
        ("holdem", "nl", NL_CARDS, 9070, "G-NL"),
        ("omahahi", "pl", PLO_CARDS, 9071, "G-PLO"),
        ("omahahilo", "pl", PLO_CARDS, 9072, "G-PLO8"),
        ("5_omahahi", "pl", ["Ah", "Kh", "Qd", "Jc", "Ts"], 9073, "G-PLO5"),
    ]
    reviews = []
    for category, limit, cards, fpdb_id, hand_id in games:
        hand = _hu(
            cards,
            category=category,
            limit=limit,
            preflop=[("P1", "raises", D("1.5"), D("2"), None, False), ("P2", "calls", D("1"))],
            hand_id=hand_id,
        )
        reviews.append(build_hand_review(hand, fpdb_hand_id=fpdb_id, selected_decision=1))
    return review_document(reviews, generated_at=FIXED_GENERATED_AT)


def scenario_batch() -> dict[str, Any]:
    """A multi-hand batch with its refused hands listed by reason code."""
    good = [
        _hu(NL_CARDS, preflop=[("P1", "calls", D("0.5")), ("P2", "checks")], hand_id="B201", stored_id=201),
        _hu(
            NL_CARDS,
            preflop=[("P1", "raises", D("1.5"), D("2"), None, False), ("P2", "calls", D("1"))],
            hand_id="B202",
            stored_id=202,
        ),
    ]
    refused = [
        # An unsupported game: no trees, so no review.
        _hu(
            NL_CARDS,
            category="stud",
            limit="ll",
            preflop=[("P1", "calls", D("0.5")), ("P2", "checks")],
            hand_id="B301",
            stored_id=301,
        ),
        # No hero named.
        _hu(NL_CARDS, hero="", preflop=[("P1", "calls", D("0.5")), ("P2", "checks")], hand_id="B302", stored_id=302),
        # The hero's cards are not all known.
        _hu([], preflop=[("P1", "calls", D("0.5")), ("P2", "checks")], hand_id="B303", stored_id=303),
        # A straddle post the two-blind model cannot represent.
        _hu(
            NL_CARDS,
            preflop=[("P1", "calls", D("0.5")), ("P2", "checks")],
            posts=[
                ("P1", "small blind", D("0.5"), False),
                ("P2", "big blind", D("1"), False),
                ("P1", "straddle", D("2"), False),
            ],
            hand_id="B304",
            stored_id=304,
        ),
        # No preflop action recorded.
        _hu(NL_CARDS, preflop=[], hand_id="B305", stored_id=305),
    ]
    reviews, skipped = review_hands(good + refused)
    return review_document(reviews, generated_at=FIXED_GENERATED_AT, skipped=skipped)


def scenario_tournament() -> dict[str, Any]:
    """A tournament hand: the metadata block rides along the factual payload."""
    hand = _hu(
        NL_CARDS,
        game_type="tour",
        preflop=[("P1", "raises", D("1.5"), D("2"), None, False), ("P2", "calls", D("1"))],
        hand_id="H9080",
        extra={"tourNo": "T500", "level": "III", "buyin": "10+1", "isKO": False},
    )
    return review_document(
        [build_hand_review(hand, fpdb_hand_id=9080, selected_decision=1)], generated_at=FIXED_GENERATED_AT
    )


def scenario_full_v2() -> dict[str, Any]:
    """One whole-hand document, pinned as its own schema so a v1 reader never meets it."""
    hand = _hu(
        NL_CARDS,
        preflop=[("P1", "raises", D("1.5"), D("2"), None, False), ("P2", "calls", D("1"))],
        streets={"FLOP": [("P2", "checks"), ("P1", "bets", D("1")), ("P2", "calls", D("1"))]},
        board={"FLOP": ["Ah", "Kd", "Qs"]},
        hand_id="H9090",
    )
    review = build_full_review(hand, fpdb_hand_id=9090)
    return full_review_document([review], generated_at=FIXED_GENERATED_AT)


SCENARIOS: Final = {
    "hu_plo4_open_fold_call": scenario_hu_plo4_open_fold_call,
    "limp_check": scenario_limp_check,
    "bu_spots": scenario_bu_spots,
    "squeeze": scenario_squeeze,
    "all_in_raise": scenario_all_in_raise,
    "two_hero_turns": scenario_two_hero_turns,
    "short_stack_numbers": scenario_short_stack_numbers,
    "games": scenario_games,
    "batch": scenario_batch,
    "tournament": scenario_tournament,
    "full_v2": scenario_full_v2,
}


def build_documents() -> dict[str, dict[str, Any]]:
    """Every scenario's document, by fixture name."""
    return {name: build() for name, build in SCENARIOS.items()}


def serialize(documents: dict[str, dict[str, Any]]) -> dict[str, str]:
    """The pinned bytes of every fixture, named ``<scenario>.json``."""
    return {f"{name}.json": dumps(document) for name, document in documents.items()}


def _utf8(text: str) -> bytes:
    """The pinned bytes of a serialized document.

    Everything that writes or verifies a fixture goes through this, so the
    bytes on disk are the serialized UTF-8 exactly, on every platform: no
    text-mode newline translation may ever touch them, or a fixture written
    on Windows would not match its own manifest.
    """
    return text.encode("utf-8")


def build_manifest(serialized: dict[str, str]) -> dict[str, Any]:
    """The manifest a consumer vendors to detect drift: revision and digests."""
    return {
        "revision": REVISION,
        "schema": SCHEMA,
        "version": PAYLOAD_VERSION,
        "full_schema": FULL_SCHEMA,
        "full_version": FULL_VERSION,
        "source": SOURCE,
        "generated_at": FIXED_GENERATED_AT,
        "fixtures": {
            name: {"sha256": hashlib.sha256(_utf8(text)).hexdigest(), "bytes": len(_utf8(text))}
            for name, text in sorted(serialized.items())
        },
    }


def main(argv: list[str]) -> int:
    """Write the fixtures and manifest, or verify them with ``--check``."""
    check = "--check" in argv
    serialized = serialize(build_documents())
    manifest = dumps(build_manifest(serialized))
    expected = {**serialized, "manifest.json": manifest}
    if check:
        drift = [
            name
            for name, text in expected.items()
            if not (FIXTURE_DIR / name).is_file() or (FIXTURE_DIR / name).read_bytes() != _utf8(text)
        ]
        extra = sorted(path.name for path in FIXTURE_DIR.glob("*.json") if path.name not in expected)
        for name in drift:
            print(f"DRIFT {name}")
        for name in extra:
            print(f"UNPINNED {name}")
        print(f"{len(expected) - len(drift)}/{len(expected)} fixtures match revision {REVISION}")
        return 1 if drift or extra else 0
    FIXTURE_DIR.mkdir(parents=True, exist_ok=True)
    for name, text in expected.items():
        # Explicit bytes, never a text-mode write: the pinned bytes must be
        # identical on every platform, with no newline translation.
        (FIXTURE_DIR / name).write_bytes(_utf8(text))
        print(f"wrote {FIXTURE_DIR / name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
