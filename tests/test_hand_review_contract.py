"""Pin the preflop review contract against facts computed by hand (#1279).

The fixtures in tests/fixtures/hand_review_contract/ are written by the
generator module tools/regenerate_hand_review_fixtures.py, which runs
synthetic hands through the real builder. This file asserts the pinned bytes
against facts computed by hand, independently of the builder, so any change
in what the builder produces fails here before a reader -- PreflopAdvisor
above all -- can see it. Regenerating after an intentional change is one
command, run from the repository root:

    python -m tools.regenerate_hand_review_fixtures

The expectations below are the contract: they are written from the scenario
arithmetic, not from the builder's output.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import tools.regenerate_hand_review_fixtures as generator
from fpdb_3_legacy.hand_review_payload import dumps
from tools.regenerate_hand_review_fixtures import (
    FIXTURE_DIR,
    REVISION,
    build_documents,
    build_manifest,
    serialize,
)

V1_SCHEMA = "fpdb-3/preflop-hand-review"
V2_SCHEMA = "fpdb-3/hand-review"
SCENARIOS = [
    "hu_plo4_open_fold_call",
    "limp_check",
    "bu_spots",
    "squeeze",
    "all_in_raise",
    "two_hero_turns",
    "short_stack_numbers",
    "games",
    "batch",
    "tournament",
    "full_v2",
]


def load(name: str) -> dict[str, Any]:
    """One pinned fixture, as a document."""
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))


def hand(name: str, index: int = 0) -> dict[str, Any]:
    return load(name)["hands"][index]


def action(name: str, hand_index: int, action_index: int) -> dict[str, Any]:
    return load(name)["hands"][hand_index]["actions"][action_index]


# -- the document frame --------------------------------------------------------


def test_every_fixture_pins_the_versioned_frame() -> None:
    for name in SCENARIOS:
        document = load(name)
        assert document["source"] == "fpdb-3"
        assert document["generated_at"] == "2024-01-01T00:00:00"
        if name == "full_v2":
            assert document["version"] == 2
            assert document["schema"] == V2_SCHEMA
        else:
            assert document["version"] == 1
            assert document["schema"] == V1_SCHEMA


def test_the_manifest_pins_the_schema_version_and_revision() -> None:
    manifest = load("manifest")
    assert manifest["revision"] == REVISION
    assert manifest["schema"] == V1_SCHEMA
    assert manifest["version"] == 1
    assert manifest["full_schema"] == V2_SCHEMA
    assert manifest["full_version"] == 2
    assert manifest["generated_at"] == "2024-01-01T00:00:00"
    assert sorted(manifest["fixtures"]) == sorted(f"{name}.json" for name in SCENARIOS)


def test_the_manifest_digests_match_the_pinned_bytes() -> None:
    """The documented consumer procedure: digests over the raw file bytes."""
    manifest = load("manifest")
    for name, entry in manifest["fixtures"].items():
        raw = (FIXTURE_DIR / name).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"], name
        assert len(raw) == entry["bytes"], name


def test_the_pinned_bytes_match_a_fresh_regeneration() -> None:
    """Drift detection: the builder's current output must equal the pinned bytes."""
    serialized = serialize(build_documents())
    for name, text in serialized.items():
        pinned = (FIXTURE_DIR / name).read_bytes()
        assert pinned == text.encode("utf-8"), f"{name} drifted: re-run python -m tools.regenerate_hand_review_fixtures"
    assert json.loads((FIXTURE_DIR / "manifest.json").read_text(encoding="utf-8")) == build_manifest(serialized)


def test_the_write_path_emits_the_serialized_bytes_exactly(tmp_path: Path, monkeypatch: Any) -> None:
    """No platform newline translation: the file bytes are the serialized bytes.

    Simulates a Windows write, where text-mode output translates LF to CRLF:
    whatever the platform does to text writes, the pinned bytes must land on
    disk exactly as serialized, or the fixtures would not match their own
    manifest on that platform.
    """
    monkeypatch.setattr(generator, "FIXTURE_DIR", tmp_path)
    real_write_bytes = Path.write_bytes

    def windows_write_text(  # pylint: disable=unused-argument  # mirrors Path.write_text's signature for the simulation
        self: Path, data: str, encoding: str | None = None, errors: str | None = None, newline: str | None = None
    ) -> int:
        # What Windows does to a text-mode write: LF becomes CRLF on disk.
        return real_write_bytes(self, data.replace("\n", "\r\n").encode(encoding or "utf-8"))

    monkeypatch.setattr(Path, "write_text", windows_write_text)
    assert generator.main([]) == 0
    serialized = serialize(build_documents())
    expected = {**serialized, "manifest.json": dumps(build_manifest(serialized))}
    for name, text in expected.items():
        assert (tmp_path / name).read_bytes() == text.encode("utf-8"), name


def test_check_detects_fixtures_whose_bytes_were_translated(tmp_path: Path, monkeypatch: Any, capsys: Any) -> None:
    """--check compares raw bytes: a newline-translated fixture is drift."""
    monkeypatch.setattr(generator, "FIXTURE_DIR", tmp_path)
    assert generator.main([]) == 0
    corrupted = tmp_path / "limp_check.json"
    corrupted.write_bytes(corrupted.read_bytes().replace(b"\n", b"\r\n"))
    assert generator.main(["--check"]) == 1
    assert "DRIFT limp_check.json" in capsys.readouterr().out


def test_no_private_fields_and_only_synthetic_names() -> None:
    """The contract fixtures carry no notes, tags or real-world identifiers."""

    def keys(node: Any) -> list[str]:
        found: list[str] = []
        if isinstance(node, dict):
            for key, value in node.items():
                found.append(key)
                found.extend(keys(value))
        elif isinstance(node, list):
            for item in node:
                found.extend(keys(item))
        return found

    for name in SCENARIOS + ["manifest"]:
        document = load(name)
        assert not ({"notes", "tags", "bookmarks", "memo"} & set(keys(document))), name
        for entry in document.get("hands", []):
            assert entry["site"] == "Fixture"
            assert entry["table"] == "Fixture Table"
            assert re.fullmatch(r"P\d+", entry["hero_name"]), entry["hero_name"]


# -- scenario 1: the HU PLO4 open, fold vs call --------------------------------


def test_the_hu_plo4_open_shares_one_prefix_and_pins_the_fold_fact() -> None:
    fold, call = hand("hu_plo4_open_fold_call", 0), hand("hu_plo4_open_fold_call", 1)
    # One prefix: the small blind opens to 3 BB over the 1.5 BB of blinds.
    for entry in (fold, call):
        opening = entry["actions"][0]
        assert (opening["seat"], opening["action"], opening["index"]) == ("SB", "Raise", 0)
        assert opening["amount"] == 2.5 and opening["amount_bb"] == 2.5
        assert opening["to"] == 3 and opening["to_bb"] == 3.0
        assert opening["pot_before"] == 1.5 and opening["pot_before_bb"] == 1.5
        assert opening["to_call"] == 0.5 and opening["to_call_bb"] == 0.5
        assert opening["all_in"] is False and opening["is_hero"] is False
        assert entry["hero"] == "BB" and entry["hero_cards"] == "AhKhQdJc"
        assert entry["game"] == "PLO" and entry["table_size"] == 2
        assert entry["hero_decisions"] == [1] and entry["selected_decision"] == 1
        assert entry["blinds"] == {"sb": 0.5, "bb": 1, "sb_bb": 0.5}
        assert entry["effective_stack_bb"] == 100.0
    # The fold: no chips added, and amount_bb is exactly 0 -- the fact every
    # reader must see pinned, so none reads it as an opening size.
    folded = fold["actions"][1]
    assert (folded["seat"], folded["action"], folded["index"]) == ("BB", "Fold", 1)
    assert folded["amount"] == 0 and folded["amount_bb"] == 0.0
    assert folded["to"] is None and "to_bb" not in folded
    assert folded["pot_before"] == 4 and folded["pot_before_bb"] == 4.0
    assert folded["to_call"] == 2 and folded["to_call_bb"] == 2.0
    assert folded["is_hero"] is True and folded["all_in"] is False
    # The call: 2 BB added to the big blind already posted, street total 3.
    called = call["actions"][1]
    assert (called["seat"], called["action"], called["index"]) == ("BB", "Call", 1)
    assert called["amount"] == 2 and called["amount_bb"] == 2.0
    assert called["to"] == 3 and called["to_bb"] == 3.0
    assert called["pot_before"] == 4 and called["to_call"] == 2
    assert called["is_hero"] is True
    # The two hands share the prefix byte for byte on the opening action.
    assert fold["actions"][0] == call["actions"][0]


def test_the_document_frame_facts_are_pinned() -> None:
    entry = hand("hu_plo4_open_fold_call")
    assert entry["hand_id"] == "9001" and entry["fpdb_hand_id"] == 9001
    assert entry["site_hand_no"] == "H9001" and entry["site"] == "Fixture"
    assert entry["played_at"] == "2024-01-01T12:00:00"
    assert entry["stake_label"] == "0.5/1 USD"
    assert entry["position_scheme"] == "preflop-advisor-default"
    assert entry["table"] == "Fixture Table" and entry["currency"] == "USD"
    assert entry["game_type"] == "ring" and entry["ante"] == 0 and entry["ante_bb"] == 0.0
    assert entry["hero_name"] == "P2" and entry["hero_seat_no"] == 2
    assert entry["players"] == [
        {"position": "SB", "seat_no": 1, "stack": 100, "stack_bb": 100.0, "is_hero": False},
        {"position": "BB", "seat_no": 2, "stack": 100, "stack_bb": 100.0, "is_hero": True},
    ]


# -- scenario 2: limp/check -----------------------------------------------------


def test_the_limp_check_line() -> None:
    entry = hand("limp_check")
    limp, check = entry["actions"]
    assert (limp["seat"], limp["action"]) == ("SB", "Call")
    assert limp["amount"] == 0.5 and limp["to"] == 1 and limp["to_bb"] == 1.0
    assert limp["pot_before"] == 1.5 and limp["to_call"] == 0.5
    assert (check["seat"], check["action"]) == ("BB", "Check")
    assert check["amount"] == 0 and check["amount_bb"] == 0.0 and check["to"] is None
    assert check["pot_before"] == 2 and check["pot_before_bb"] == 2.0
    assert check["to_call"] == 0 and check["to_call_bb"] == 0.0
    assert check["is_hero"] is True and entry["selected_decision"] == 1


# -- scenario 3: the button unopened vs facing a limper -------------------------


def test_the_button_spots_stay_visibly_distinct() -> None:
    unopened, limped = hand("bu_spots", 0), hand("bu_spots", 1)
    assert unopened["seats"] == ["UTG", "MP", "CO", "BU", "SB", "BB"]
    assert unopened["table_size"] == 6 and unopened["game"] == "PLO"
    # Unopened: three folds, then the button raises into a 1.5 BB pot.
    assert [a["action"] for a in unopened["actions"][:3]] == ["Fold", "Fold", "Fold"]
    open_spot = unopened["actions"][3]
    assert (open_spot["seat"], open_spot["action"], open_spot["index"]) == ("BU", "Raise", 3)
    assert open_spot["pot_before"] == 1.5 and open_spot["pot_before_bb"] == 1.5
    assert open_spot["to_call"] == 1 and open_spot["amount"] == 3 and open_spot["to"] == 3
    assert open_spot["is_hero"] is True and unopened["selected_decision"] == 3
    # Facing a limper: the cutoff completes, and the button raises into 2.5 BB.
    assert [a["action"] for a in limped["actions"][:3]] == ["Fold", "Fold", "Call"]
    limp = limped["actions"][2]
    assert (limp["seat"], limp["amount"], limp["to"]) == ("CO", 1, 1)
    assert limp["pot_before"] == 1.5 and limp["to_call"] == 1
    isolation = limped["actions"][3]
    assert (isolation["seat"], isolation["action"], isolation["index"]) == ("BU", "Raise", 3)
    assert isolation["pot_before"] == 2.5 and isolation["pot_before_bb"] == 2.5
    assert isolation["to_call"] == 1 and isolation["amount"] == 4 and isolation["to"] == 4
    assert isolation["is_hero"] is True and limped["selected_decision"] == 3
    # The two decisions differ in the pot they face, not in their seat.
    assert open_spot["pot_before_bb"] != isolation["pot_before_bb"]


# -- scenario 4: the squeeze ----------------------------------------------------


def test_the_squeeze_line() -> None:
    entry = hand("squeeze")
    actions = entry["actions"]
    assert [a["action"] for a in actions] == ["Fold", "Fold", "Raise", "Call", "Raise", "Fold", "Fold", "Fold"]
    opening, call, squeeze = actions[2], actions[3], actions[4]
    assert (opening["seat"], opening["to"], opening["pot_before"]) == ("CO", 3, 1.5)
    assert (call["seat"], call["amount"], call["to"], call["pot_before"], call["to_call"]) == ("BU", 3, 3, 4.5, 3)
    assert (squeeze["seat"], squeeze["index"]) == ("SB", 4)
    assert squeeze["amount"] == 9.5 and squeeze["amount_bb"] == 9.5
    assert squeeze["to"] == 10 and squeeze["to_bb"] == 10.0
    assert squeeze["pot_before"] == 7.5 and squeeze["pot_before_bb"] == 7.5
    assert squeeze["to_call"] == 2.5 and squeeze["to_call_bb"] == 2.5
    assert squeeze["is_hero"] is True and entry["selected_decision"] == 4
    assert entry["hero"] == "SB"


# -- scenario 5: the all-in raise ----------------------------------------------


def test_the_all_in_raise_and_its_call() -> None:
    entry = hand("all_in_raise")
    shove, call = entry["actions"][2], entry["actions"][5]
    assert (shove["seat"], shove["action"], shove["index"]) == ("CO", "AllIn", 2)
    assert shove["amount"] == 12 and shove["amount_bb"] == 12.0
    assert shove["to"] == 12 and shove["to_bb"] == 12.0
    assert shove["all_in"] is True and shove["is_hero"] is True
    assert shove["pot_before"] == 1.5 and shove["to_call"] == 1
    # The shover's whole stack is the effective stack: 12 BB, not 100.
    assert shove["effective_stack"] == 12 and shove["effective_stack_bb"] == 12.0
    assert entry["selected_decision"] == 2
    assert next(p for p in entry["players"] if p["position"] == "CO")["stack_bb"] == 12.0
    # The big blind calls 11 more to match the 12; the only opponent still in
    # is the all-in shover with nothing behind, which caps the effective
    # stack at 0 -- the documented cap by the deepest opponent still in.
    assert (call["seat"], call["action"]) == ("BB", "Call")
    assert call["amount"] == 11 and call["to"] == 12 and call["to_bb"] == 12.0
    assert call["pot_before"] == 13.5 and call["pot_before_bb"] == 13.5
    assert call["to_call"] == 11 and call["to_call_bb"] == 11.0
    assert call["all_in"] is False and call["effective_stack"] == 0


# -- scenario 6: two hero turns, the second selected ----------------------------


def test_the_two_hero_turns_and_the_second_selection() -> None:
    entry = hand("two_hero_turns")
    actions = entry["actions"]
    assert [a["action"] for a in actions] == ["Fold", "Fold", "Fold", "Raise", "Fold", "Raise", "Raise", "Call"]
    open_, three_bet, four_bet, call = actions[3], actions[5], actions[6], actions[7]
    assert (open_["seat"], open_["to"], open_["pot_before"], open_["to_call"]) == ("BU", 3, 1.5, 1)
    assert (three_bet["seat"], three_bet["index"]) == ("BB", 5)
    assert three_bet["amount"] == 8 and three_bet["to"] == 9 and three_bet["to_bb"] == 9.0
    assert three_bet["pot_before"] == 4.5 and three_bet["to_call"] == 2
    assert three_bet["is_hero"] is True
    assert (four_bet["seat"], four_bet["index"]) == ("BU", 6)
    assert four_bet["amount"] == 17 and four_bet["to"] == 20
    assert four_bet["pot_before"] == 12.5 and four_bet["to_call"] == 6
    assert (call["seat"], call["index"]) == ("BB", 7)
    assert call["amount"] == 11 and call["amount_bb"] == 11.0
    assert call["to"] == 20 and call["to_bb"] == 20.0
    assert call["pot_before"] == 29.5 and call["pot_before_bb"] == 29.5
    assert call["to_call"] == 11 and call["to_call_bb"] == 11.0
    assert call["is_hero"] is True
    # Both hero turns are listed; the second one is the selected decision.
    assert entry["hero_decisions"] == [5, 7]
    assert entry["selected_decision"] == 7
    assert entry["hero"] == "BB"


# -- scenario 7: the short-stack arithmetic ------------------------------------


def test_the_short_stack_arithmetic() -> None:
    entry = hand("short_stack_numbers")
    assert entry["blinds"] == {"sb": 0.4, "bb": 1, "sb_bb": 0.4}
    opening, all_in_call, fold = entry["actions"][3], entry["actions"][4], entry["actions"][5]
    # The pot starts at 1.4 BB (0.4 + 1).
    assert opening["pot_before"] == 1.4 and opening["pot_before_bb"] == 1.4
    assert (opening["seat"], opening["amount"], opening["to"]) == ("BU", 3.5, 3.5)
    assert opening["to_call"] == 1
    # The small blind calls all-in to 2: 1.6 added on top of the 0.4 posted.
    assert (all_in_call["seat"], all_in_call["action"]) == ("SB", "Call")
    assert all_in_call["amount"] == 1.6 and all_in_call["amount_bb"] == 1.6
    assert all_in_call["to"] == 2 and all_in_call["to_bb"] == 2.0
    assert all_in_call["all_in"] is True
    assert all_in_call["pot_before"] == 4.9 and all_in_call["pot_before_bb"] == 4.9
    assert all_in_call["to_call"] == 3.1 and all_in_call["to_call_bb"] == 3.1
    assert all_in_call["effective_stack"] == 1.6 and all_in_call["effective_stack_bb"] == 1.6
    assert next(p for p in entry["players"] if p["position"] == "SB")["stack_bb"] == 2.0
    # The big blind faces a 6.5 BB pot with 2.5 BB to call, and folds.
    assert (fold["seat"], fold["action"], fold["index"]) == ("BB", "Fold", 5)
    assert fold["pot_before"] == 6.5 and fold["pot_before_bb"] == 6.5
    assert fold["to_call"] == 2.5 and fold["to_call_bb"] == 2.5
    assert fold["amount"] == 0 and fold["amount_bb"] == 0.0
    assert fold["is_hero"] is True and entry["selected_decision"] == 5


# -- scenario 8: one example per supported game --------------------------------


def test_one_example_per_supported_game() -> None:
    document = load("games")
    expected = [
        ("9070", "NL", "holdem", "nl", "AhKd"),
        ("9071", "PLO", "omahahi", "pl", "AhKhQdJc"),
        ("9072", "PLO8", "omahahilo", "pl", "AhKhQdJc"),
        ("9073", "PLO5", "5_omahahi", "pl", "AhKhQdJcTs"),
    ]
    assert [h["hand_id"] for h in document["hands"]] == [e[0] for e in expected]
    for entry, (_, game, category, limit, cards) in zip(document["hands"], expected, strict=True):
        assert entry["game"] == game
        assert entry["category"] == category and entry["limit_type"] == limit
        assert entry["hero_cards"] == cards
        opening, call = entry["actions"]
        assert (opening["seat"], opening["action"], opening["to"]) == ("SB", "Raise", 2)
        assert opening["amount"] == 1.5 and opening["pot_before"] == 1.5 and opening["to_call"] == 0.5
        assert (call["seat"], call["action"], call["amount"], call["to"]) == ("BB", "Call", 1, 2)
        assert call["pot_before"] == 3 and call["to_call"] == 1
        assert call["is_hero"] is True and entry["selected_decision"] == 1


# -- scenario 9: the batch and its refusals ------------------------------------


def test_the_batch_lists_its_hands_and_its_refusals() -> None:
    document = load("batch")
    assert [h["hand_id"] for h in document["hands"]] == ["201", "202"]
    assert all(h["game"] == "NL" and h["hero"] == "BB" for h in document["hands"])
    skipped = {entry["hand"]: entry["code"] for entry in document["skipped"]}
    assert skipped == {
        "301": "unsupported_game",
        "302": "no_hero",
        "303": "hero_cards",
        "304": "unsupported_posts",
        "305": "missing_preflop",
    }
    assert all(entry["message"] for entry in document["skipped"])


# -- scenario 10: tournament metadata -------------------------------------------


def test_the_tournament_metadata_rides_along() -> None:
    entry = hand("tournament")
    assert entry["game_type"] == "tour"
    assert entry["tournament"] == {"tourney_no": "T500", "level": "III", "buyin": "10+1", "knockout": False}
    assert entry["game"] == "NL" and entry["selected_decision"] == 1


# -- scenario 11: the whole-hand document is a distinct schema ------------------


def test_the_whole_hand_document_is_a_distinct_schema() -> None:
    document = load("full_v2")
    assert document["version"] == 2 and document["schema"] == V2_SCHEMA
    entry = document["hands"][0]
    # A version 1 reader never meets these fields: the v1 keys are gone.
    assert "actions" not in entry and "selected_decision" not in entry
    assert entry["hand_id"] == "9090" and entry["board"] == "AhKdQs"
    assert [street["street"] for street in entry["streets"]] == ["PREFLOP", "FLOP"]
    preflop, flop = entry["streets"]
    assert preflop["pot_start"] == 1.5 and preflop["pot_start_bb"] == 1.5
    assert preflop["stacks"] == [
        {"seat": "SB", "stack": 99.5, "stack_bb": 99.5},
        {"seat": "BB", "stack": 99, "stack_bb": 99.0},
    ]
    assert [(a["seat"], a["action"]) for a in preflop["actions"]] == [("SB", "Raise"), ("BB", "Call")]
    assert flop["cards"] == "AhKdQs" and flop["board"] == "AhKdQs"
    assert flop["pot_start"] == 4 and flop["pot_start_bb"] == 4.0
    assert flop["stacks"] == [
        {"seat": "SB", "stack": 98, "stack_bb": 98.0},
        {"seat": "BB", "stack": 98, "stack_bb": 98.0},
    ]
    # Version 2 names actions as played and sizes a bet against its pot.
    assert [(a["seat"], a["action"], a["index"]) for a in flop["actions"]] == [
        ("BB", "Check", 0),
        ("SB", "Bet", 1),
        ("BB", "Call", 2),
    ]
    bet = flop["actions"][1]
    assert bet["amount"] == 1 and bet["pot_before"] == 4 and bet["size_pct_pot"] == 25.0
    # The hero's decisions are grouped by spot, the flop's two first.
    groups = {(g["spot"]["street"], g["count"]): [d["index"] for d in g["decisions"]] for g in document["spots"]}
    assert groups[("FLOP", 2)] == [0, 2]
    assert groups[("PREFLOP", 1)] == [1]
    flop_spot = next(g["spot"] for g in document["spots"] if g["spot"]["street"] == "FLOP")
    assert flop_spot["game"] == "NL" and flop_spot["table_size"] == 2
    assert flop_spot["hero"] == "BB" and flop_spot["aggressor"] == "SB"
    assert flop_spot["pot_type"] == "single_raised"


# -- every version 1 fixture stays free of version 2 fields ----------------------


def test_no_version_one_fixture_carries_whole_hand_fields() -> None:
    for name in SCENARIOS:
        if name == "full_v2":
            continue
        for entry in load(name)["hands"]:
            assert "streets" not in entry and "board" not in entry, name
            assert "actions" in entry and "selected_decision" in entry, name
