"""Exact observed preflop opportunities: selection, coverage, export (#1280).

The spot predicates are tested against the pinned v1 contract fixtures from
#1309 from day one -- the same bytes PreflopAdvisor vendors -- reconstructed
into the action shape the predicates read. The selection and export are tested
with an injected hand loader over a fake cursor, and end-to-end on a throwaway
SQLite through the real importer and the default hand_factory read-back.
"""

from __future__ import annotations

import json
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from fpdb_3_legacy.research_export_manifest import canonical_json, content_hash
from fpdb_3_legacy.research_preflop_opportunities import (
    BB_VS_BU_OPEN,
    BU_FACING_LIMPERS,
    BU_UNOPENED,
    DEFAULT_SCOPE,
    DOCUMENT_FILE,
    MANIFEST_FILE,
    OPPORTUNITIES_JSON_SCHEMA,
    SCHEMA_ID,
    SCHEMA_VERSION,
    SPOT_PREDICATES,
    CoverageCounts,
    OpportunityExportConfig,
    OpportunityScope,
    OpportunitySelectionCancelled,
    build_opportunities_export,
    classify_decision,
    load_opportunities,
    select_opportunities,
    select_opportunity_page,
    validate_opportunities_document,
    verify_opportunities_manifest,
)
from tests.helpers import research_export_validator as validator

CONTRACT = Path(__file__).resolve().parent / "fixtures" / "hand_review_contract"
REVIEW_HH = Path(__file__).resolve().parent / "fixtures" / "hands" / "pokerstars" / "review"


def payload(name: str, hand: int = 0) -> dict[str, Any]:
    document = json.loads((CONTRACT / f"{name}.json").read_text(encoding="utf-8"))
    return document["hands"][hand]


def actions_of(entry: dict[str, Any]) -> list[SimpleNamespace]:
    """The pinned payload's actions in the shape the predicates read."""
    return [
        SimpleNamespace(
            kind=action["fpdb_action"],
            position=action["seat"],
            is_hero=action["is_hero"],
            index=action["index"],
        )
        for action in entry["actions"]
    ]


# ---------------------------------------------------------------------------
# The spot predicates against the pinned contract fixtures, day one.
# ---------------------------------------------------------------------------


def test_the_button_spots_read_the_pinned_pot_distinction() -> None:
    unopened, limped = payload("bu_spots", 0), payload("bu_spots", 1)
    # The pinned 1.5 BB pot: folded to the button.
    assert classify_decision(actions_of(unopened), 3) == BU_UNOPENED
    assert unopened["actions"][3]["pot_before_bb"] == 1.5
    # The pinned 2.5 BB pot: the cutoff limped in front of the button.
    assert classify_decision(actions_of(limped), 3) == BU_FACING_LIMPERS
    assert limped["actions"][3]["pot_before_bb"] == 2.5
    # The two decisions stay visibly distinct, in the pinned words.
    assert classify_decision(actions_of(unopened), 3) != classify_decision(actions_of(limped), 3)


def test_the_big_blind_spot_reads_the_pinned_aggressor() -> None:
    # BB 3-bets over the button's open: single-raised pot, aggressor BU.
    entry = payload("two_hero_turns")
    assert classify_decision(actions_of(entry), 5) == BB_VS_BU_OPEN
    # The second hero turn faces a 4-bet: a three-bet pot, not the starting spot.
    assert classify_decision(actions_of(entry), 7) is None
    # The short-stack pin: the big blind folds, but the opportunity is the same.
    short = payload("short_stack_numbers")
    assert classify_decision(actions_of(short), 5) == BB_VS_BU_OPEN
    assert short["actions"][5]["action"] == "Fold"
    assert short["actions"][5]["pot_before_bb"] == 6.5


def test_the_heads_up_open_is_not_a_button_open() -> None:
    # HU the small blind opens: the aggressor is SB, so BB vs BU open cannot match.
    for hand in (0, 1):
        entry = payload("hu_plo4_open_fold_call", hand)
        assert classify_decision(actions_of(entry), 1) is None


def test_non_hero_actions_and_unknown_spots_are_refused() -> None:
    entry = payload("bu_spots", 0)
    actions = actions_of(entry)
    assert classify_decision(actions, 0) is None  # UTG's fold is not a hero decision
    with pytest.raises(ValueError, match="unknown spot"):
        classify_decision(actions, 3, spots=("made_up_spot",))


def test_the_starting_scope_reads_the_pinned_game_words() -> None:
    scope = DEFAULT_SCOPE
    assert scope.exclusion_reason(payload("bu_spots", 0)) is None  # PLO cash 6-max
    assert scope.exclusion_reason(payload("games", 0)) == "out_of_scope_game"  # NL
    assert scope.exclusion_reason(payload("games", 2)) == "out_of_scope_game"  # PLO8
    assert scope.exclusion_reason(payload("games", 3)) == "out_of_scope_game"  # PLO5
    assert scope.exclusion_reason(payload("games", 1)) == "out_of_scope_table_size"  # PLO heads-up
    # The pinned tournament fixture is NL heads-up, so the game check fires first.
    assert scope.exclusion_reason(payload("tournament")) == "out_of_scope_game"
    # A PLO tournament payload isolates the format check.
    assert scope.exclusion_reason({"game": "PLO", "game_type": "tour", "table_size": 6}) == "out_of_scope_format"
    wider = OpportunityScope(game="NL", table_size=2)
    assert wider.exclusion_reason(payload("games", 0)) is None


# ---------------------------------------------------------------------------
# Selection over a fake cursor with an injected loader -- no database needed.
# ---------------------------------------------------------------------------


def make_hand(
    *,
    seats: list[tuple[int, str]],
    hero: str,
    preflop: list[tuple],
    cards: list[str],
    category: str = "omahahi",
    limit: str = "pl",
    game_type: str = "ring",
    sb: str = "0.25",
    bb: str = "0.50",
    small_blind: str = "P5",
    big_blind: str = "P6",
    button: int | None = 4,
    stacks: dict[str, str] | None = None,
) -> SimpleNamespace:
    """A synthetic hand in the shape the pinned builder reads (mirrors #1309)."""
    names = [name for _, name in seats]
    stack_map = stacks or {name: "50" for name in names}
    return SimpleNamespace(
        gametype={"category": category, "limitType": limit, "type": game_type, "currency": "USD"},
        hero=hero,
        sb=sb,
        bb=bb,
        sitout=set(),
        players=[[seat, name, stack_map[name], None, None] for seat, name in seats],
        buttonpos=button,
        actions={
            "BLINDSANTES": [
                (small_blind, "small blind", Decimal(sb), False),
                (big_blind, "big blind", Decimal(bb), False),
            ],
            "PREFLOP": preflop,
        },
        handid="T1",
        sitename="Fixture",
        tablename="Fixture Table",
        startTime=None,
        join_holecards=lambda player, asList=True: list(cards) if player == hero else [],
    )


SIX = [(1, "P1"), (2, "P2"), (3, "P3"), (4, "P4"), (5, "P5"), (6, "P6")]
PLO_CARDS = ["As", "Ad", "Kh", "Qh"]


def bu_unopened_hand() -> SimpleNamespace:
    return make_hand(
        seats=SIX,
        hero="P4",
        preflop=[
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "raises", Decimal("1.5"), Decimal("1.5"), None, False),
            ("P5", "folds"),
            ("P6", "folds"),
        ],
        cards=PLO_CARDS,
    )


def bu_limped_hand() -> SimpleNamespace:
    return make_hand(
        seats=SIX,
        hero="P4",
        preflop=[
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "calls", Decimal("0.5")),
            ("P4", "raises", Decimal("1.5"), Decimal("2"), None, False),
            ("P5", "folds"),
            ("P6", "folds"),
        ],
        cards=PLO_CARDS,
    )


def bb_vs_bu_hand() -> SimpleNamespace:
    # Button on P1: the blinds are P2/P3, so the hero big blind is P3.
    return make_hand(
        seats=SIX,
        hero="P3",
        small_blind="P2",
        big_blind="P3",
        button=1,
        preflop=[
            ("P4", "folds"),
            ("P5", "folds"),
            ("P6", "folds"),
            ("P1", "raises", Decimal("1.25"), Decimal("1.75"), None, False),
            ("P2", "folds"),
            ("P3", "calls", Decimal("1.25")),
        ],
        cards=PLO_CARDS,
    )


class FakeCursor:
    """The cursor the engine's drill-down query runs against: preset hand ids."""

    def __init__(self, hand_ids: list[int]) -> None:
        self.hand_ids = hand_ids
        self.executed: list[tuple[str, tuple[Any, ...]]] = []

    def execute(self, sql: str, params: tuple[Any, ...]) -> None:
        self.executed.append((sql, params))

    def fetchall(self) -> list[tuple[int]]:
        return [(hand_id,) for hand_id in self.hand_ids]


class FakeDb:
    """Just what run_hand_ids reads: a cursor, and no sql catalogue."""

    def __init__(self, hand_ids: list[int]) -> None:
        self.cursor = FakeCursor(hand_ids)
        self.backend = 4  # sqlite, so the compiler names the backend honestly

    def get_cursor(self) -> FakeCursor:
        return self.cursor


def loader_for(hands: dict[int, Any], failing: set[int] | None = None) -> Any:
    failing = failing or set()

    def load(hand_id: int) -> Any:
        if hand_id in failing:
            raise OSError("the hand could not be read")
        return hands.get(hand_id)

    return load


def test_the_three_starting_spots_are_selected_with_exact_indices() -> None:
    hands = {1: bu_unopened_hand(), 2: bu_limped_hand(), 3: bb_vs_bu_hand()}
    db = FakeDb([1, 2, 3])
    selection = select_opportunities(db, {}, load_hand=loader_for(hands))

    assert [(d.hand_id, d.action_index, d.spot) for d in selection.decisions] == [
        (1, 3, BU_UNOPENED),
        (2, 3, BU_FACING_LIMPERS),
        (3, 5, BB_VS_BU_OPEN),
    ]
    coverage = selection.coverage
    assert coverage.candidate_hands == 3
    assert coverage.eligible_hands == 3
    assert coverage.eligible_decisions == 3
    assert coverage.exported_decisions == 3
    assert not coverage.exclusions
    assert coverage.unavailable == 0
    # The engine's own drill-down query ran, with the caller's filters.
    assert db.cursor.executed, "the candidate query never ran"


def test_the_period_and_variant_filters_reach_the_engine_query() -> None:
    db = FakeDb([1])
    select_opportunities(
        db,
        {"game": ["omahahi"], "date_from": "2026-09-01", "tournament": False},
        load_hand=loader_for({1: bu_unopened_hand()}),
    )
    sql, params = db.cursor.executed[0]
    assert "SELECT DISTINCT" in sql
    assert params, "the filter values must be bound parameters, not literals"


def test_a_zero_result_population_exports_an_empty_document() -> None:
    db = FakeDb([])
    selection = select_opportunities(db, {}, load_hand=loader_for({}))
    assert not selection.decisions
    assert selection.coverage == CoverageCounts(0, 0, 0, 0, (), 0)
    export = build_opportunities_export(db, {}, load_hand=loader_for({}))
    assert export.document["decisions"] == []
    assert export.document["coverage"]["exported_decisions"] == 0
    validate_opportunities_document(export.document)


def test_exclusions_are_counted_by_reason_and_never_silently_dropped() -> None:
    no_hero = make_hand(seats=SIX, hero="", preflop=[("P1", "folds")], cards=PLO_CARDS)
    nl_hand = make_hand(
        seats=SIX,
        hero="P4",
        category="holdem",
        limit="nl",
        cards=["As", "Ad"],
        preflop=[
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "raises", Decimal("1.5"), Decimal("1.5"), None, False),
            ("P5", "folds"),
            ("P6", "folds"),
        ],
    )
    tournament_hand = make_hand(
        seats=SIX,
        hero="P4",
        game_type="tour",
        cards=PLO_CARDS,
        preflop=[
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "raises", Decimal("1.5"), Decimal("1.5"), None, False),
            ("P5", "folds"),
            ("P6", "folds"),
        ],
    )
    hu_hand = make_hand(
        seats=[(1, "P1"), (2, "P2")],
        hero="P2",
        small_blind="P1",
        big_blind="P2",
        button=None,
        preflop=[("P1", "raises", Decimal("1.5"), Decimal("2"), None, False), ("P2", "calls", Decimal("1"))],
        cards=PLO_CARDS,
    )
    unmatched = make_hand(
        seats=SIX,
        hero="P1",
        preflop=[
            ("P1", "raises", Decimal("1.5"), Decimal("1.5"), None, False),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "folds"),
            ("P5", "folds"),
            ("P6", "folds"),
        ],
        cards=PLO_CARDS,
    )
    hands = {1: bu_unopened_hand(), 2: no_hero, 3: nl_hand, 4: tournament_hand, 5: hu_hand, 6: unmatched}
    db = FakeDb([1, 2, 3, 4, 5, 6, 7])
    selection = select_opportunities(db, {}, load_hand=loader_for(hands, failing={7}))

    assert [d.hand_id for d in selection.decisions] == [1]
    exclusions = dict(selection.coverage.exclusions)
    assert exclusions["no_hero"] == 1
    assert exclusions["out_of_scope_game"] == 1
    assert exclusions["out_of_scope_format"] == 1
    assert exclusions["out_of_scope_table_size"] == 1
    assert exclusions["spot_not_matched"] == 1
    assert selection.coverage.unavailable == 1
    assert selection.coverage.candidate_hands == 7
    assert selection.coverage.eligible_hands == 2  # the BU hand and the unmatched UTG hand
    assert selection.coverage.eligible_decisions == 2
    assert selection.coverage.exported_decisions == 1


def test_duplicate_hand_ids_are_counted_and_not_exported_twice() -> None:
    db = FakeDb([1, 1, 2])
    selection = select_opportunities(db, {}, load_hand=loader_for({1: bu_unopened_hand(), 2: bu_limped_hand()}))
    assert [d.hand_id for d in selection.decisions] == [1, 2]
    assert dict(selection.coverage.exclusions)["duplicate_hand"] == 1


def test_several_qualifying_decisions_in_one_hand_keep_their_exact_indices(monkeypatch: Any) -> None:
    """The document structure carries several decisions of one hand (#1280).

    A test-only spot is registered for the proof -- the shipped registry keeps
    the three starting spots -- and a hand whose hero acts twice preflop
    exports two entries with their exact, distinct action indices.
    """
    monkeypatch.setitem(SPOT_PREDICATES, "test_every_hero_turn", lambda actions, index: actions[index].is_hero)
    hand = make_hand(
        seats=SIX,
        hero="P6",
        preflop=[
            ("P1", "folds"),
            ("P2", "folds"),
            ("P3", "folds"),
            ("P4", "raises", Decimal("1.5"), Decimal("1.75"), None, False),
            ("P5", "folds"),
            ("P6", "raises", Decimal("4"), Decimal("5"), None, False),
            ("P4", "raises", Decimal("8"), Decimal("10"), None, False),
            ("P6", "calls", Decimal("5")),
        ],
        cards=PLO_CARDS,
        small_blind="P5",
        big_blind="P6",
    )
    db = FakeDb([1])
    selection = select_opportunities(db, {}, spots=("test_every_hero_turn",), load_hand=loader_for({1: hand}))
    assert [(d.hand_id, d.action_index) for d in selection.decisions] == [(1, 5), (1, 7)]
    assert selection.coverage.eligible_decisions == 2
    assert selection.coverage.exported_decisions == 2


def test_an_unknown_spot_is_refused_before_any_query_runs() -> None:
    db = FakeDb([1])
    with pytest.raises(ValueError, match="unknown spots"):
        select_opportunities(db, {}, spots=("made_up_spot",), load_hand=loader_for({}))
    assert not db.cursor.executed


# ---------------------------------------------------------------------------
# The export: preview, opt-in write, redactions, manifest, round-trip.
# ---------------------------------------------------------------------------


def built_export(**kwargs: Any) -> Any:
    hands = {1: bu_unopened_hand(), 2: bu_limped_hand(), 3: bb_vs_bu_hand()}
    db = FakeDb([1, 2, 3])
    return build_opportunities_export(db, {"game": ["omahahi"]}, load_hand=loader_for(hands), **kwargs)


def test_the_preview_shows_selection_counts_and_limitations_before_writing(tmp_path: Path) -> None:
    export = built_export()
    preview = export.preview()
    assert preview["selection"]["method"] == "all_eligible"
    assert preview["selection"]["spots"] == [BU_UNOPENED, BU_FACING_LIMPERS, BB_VS_BU_OPEN]
    assert preview["coverage"]["exported_decisions"] == 3
    assert preview["decisions"] == 3
    assert preview["limitations"] and preview["disclosure"]
    # The preview is the consent surface: nothing is written until write() is called.
    assert not list(tmp_path.iterdir())


def test_export_cancellation_and_new_directory_never_overwrite(tmp_path: Path) -> None:
    db = FakeDb([1, 2])
    with pytest.raises(OpportunitySelectionCancelled):
        build_opportunities_export(db, {}, cancelled=lambda: True)
    export = built_export()
    destination = tmp_path / "new"
    paths = export.write_new(destination)
    before = {key: path.read_bytes() for key, path in paths.items()}
    with pytest.raises(FileExistsError):
        export.write_new(destination)
    assert {key: path.read_bytes() for key, path in paths.items()} == before


def test_cancellation_writes_nothing(tmp_path: Path) -> None:
    export = built_export()
    export.preview()
    # The user cancels: write() is never called.
    assert not list(tmp_path.iterdir())


def test_the_write_is_local_explicit_bytes_and_round_trips(tmp_path: Path) -> None:
    export = built_export()
    paths = export.write(tmp_path)
    assert set(paths) == {"document", "manifest"}
    assert paths["document"].name == DOCUMENT_FILE and paths["manifest"].name == MANIFEST_FILE
    assert all(path.parent == tmp_path for path in paths.values())
    # Explicit bytes: the file on disk is the serialized UTF-8 exactly.
    document_bytes = paths["document"].read_bytes()
    assert document_bytes == (
        json.dumps(export.document, indent=2, sort_keys=True, ensure_ascii=True, default=str) + "\n"
    ).encode("utf-8")
    loaded = load_opportunities(paths["document"])
    assert loaded == export.document
    manifest = json.loads(paths["manifest"].read_text(encoding="utf-8"))
    assert verify_opportunities_manifest(manifest, loaded)
    assert manifest["content_hash"] == content_hash(export.document)
    assert export.hash.startswith("sha256:")
    # Determinism: a second build writes byte-identical files.
    second = built_export()
    assert canonical_json(second.document) == canonical_json(export.document)
    assert second.hash == export.hash


def test_the_manifest_detects_tampering() -> None:
    export = built_export()
    tampered = json.loads(json.dumps(export.document))
    tampered["coverage"]["exported_decisions"] += 1
    assert not verify_opportunities_manifest(export.manifest, tampered)


def test_the_document_validates_against_an_independent_validator() -> None:
    export = built_export()
    errors = validator.validate_against_schema(export.document, OPPORTUNITIES_JSON_SCHEMA)
    assert not errors
    assert validator.independent_content_hash(export.document) == export.manifest["content_hash"]
    validate_opportunities_document(export.document)


def test_the_independent_validator_catches_a_broken_document() -> None:
    export = built_export()
    broken = json.loads(json.dumps(export.document))
    del broken["coverage"]
    broken["decisions"][0]["hand_id"] = "not-an-int"
    errors = validator.validate_against_schema(broken, OPPORTUNITIES_JSON_SCHEMA)
    assert any("coverage" in error for error in errors)
    assert any("hand_id" in error for error in errors)
    with pytest.raises(ValueError, match="missing 'coverage'"):
        validate_opportunities_document(broken)


def test_the_version_gate_refuses_newer_and_unknown_documents() -> None:
    export = built_export()
    newer = json.loads(json.dumps(export.document))
    newer["schema_version"] = SCHEMA_VERSION + 1
    with pytest.raises(ValueError, match="newer than"):
        validate_opportunities_document(newer)
    wrong = json.loads(json.dumps(export.document))
    wrong["schema"] = "fpdb-3.research-export"
    with pytest.raises(ValueError, match="unknown export schema"):
        validate_opportunities_document(wrong)
    assert SCHEMA_ID == "fpdb-3.preflop-opportunities"


def test_the_default_redactions_keep_names_out_and_cards_in() -> None:
    export = built_export(hero="P4")
    document = export.document
    assert document["selection"]["hero"] == "<redacted>"
    assert document["selection"]["filters"] == {"game": ["omahahi"]}
    for decision in document["decisions"]:
        review = decision["review"]
        assert "hero_name" not in review
        assert "site" not in review and "table" not in review
        assert "site_hand_no" not in review
        assert review["played_at"] is None or len(str(review["played_at"])) <= 10
        # Approved arbitration: the hero's own cards ride along, disclosed.
        assert review["hero_cards"] == "AsAdKhQh"
        assert review["selected_decision"] == decision["action_index"]
        assert review["hand_id"] == str(decision["hand_id"])
    assert document["disclosure"]["include_hero_cards"] is True
    fields = {r["field"] for r in document["redactions"]}
    assert {"hero_name", "site", "table", "site_hand_no", "selection.hero"} <= fields
    # The manifest echoes the disclosure and the redactions.
    assert export.manifest["config"]["include_hero_cards"] is True
    assert export.manifest["redactions"] == document["redactions"]


def test_the_disclosure_opt_ins_flip_each_redaction() -> None:
    config = OpportunityExportConfig(
        include_hero_name=True,
        include_room=True,
        include_site_hand_no=True,
        include_exact_times=True,
        include_hero_cards=False,
    )
    export = built_export(config=config, hero="P4")
    review = export.document["decisions"][0]["review"]
    assert review["hero_name"] == "P4"
    assert review["site"] == "Fixture" and review["table"] == "Fixture Table"
    assert review["site_hand_no"] == "T1"
    assert "hero_cards" not in review
    assert export.document["selection"]["hero"] == "P4"


def test_identifying_filter_values_are_redacted_by_default() -> None:
    hands = {1: bu_unopened_hand()}
    db = FakeDb([1])
    export = build_opportunities_export(
        db,
        {"player": ["P4"], "site": ["Fixture"]},
        load_hand=loader_for(hands),
        hero="P4",
    )
    assert export.document["selection"]["filters"] == {"player": "<redacted>", "site": "<redacted>"}
    fields = {r["field"] for r in export.document["redactions"]}
    assert "filters.player" in fields and "filters.site" in fields


def test_linked_identity_filters_are_redacted_by_default() -> None:
    """A linked (site, alias) identity never echoes, in document or manifest (#1061 family)."""
    hands = {1: bu_unopened_hand()}
    export = build_opportunities_export(
        FakeDb([1]),
        {"identity": [["PokerStars", "private-alias"]]},
        load_hand=loader_for(hands),
    )
    assert export.document["selection"]["filters"] == {"identity": "<redacted>"}
    assert export.manifest["selection"]["filters"] == {"identity": "<redacted>"}
    fields = {r["field"] for r in export.document["redactions"]}
    assert "filters.identity" in fields
    assert "private-alias" not in canonical_json(export.document)
    assert "private-alias" not in canonical_json(export.manifest)


def test_every_supported_identity_representation_is_redacted() -> None:
    """Mapping, 'Site:alias' strings (listed or bare) and 2-sequences all carry the pair."""
    hands = {1: bu_unopened_hand()}
    representations = [
        {"PokerStars": "private-alias"},
        ["PokerStars:private-alias"],
        "PokerStars:private-alias",
        [["PokerStars", "private-alias"]],
        [("PokerStars", "private-alias")],
    ]
    for value in representations:
        export = build_opportunities_export(FakeDb([1]), {"identity": value}, load_hand=loader_for(hands))
        echoed = export.document["selection"]["filters"]["identity"]
        assert echoed == "<redacted>", f"identity representation {value!r} echoed verbatim: {echoed!r}"
        assert "private-alias" not in canonical_json(export.document)
        assert "PokerStars" not in canonical_json(export.manifest)


def test_identity_components_follow_their_own_disclosure_permissions() -> None:
    """The site component answers to include_room, the alias to include_hero_name."""
    hands = {1: bu_unopened_hand()}

    def echoed(config: OpportunityExportConfig) -> Any:
        export = build_opportunities_export(
            FakeDb([1]),
            {"identity": [["PokerStars", "private-alias"]]},
            config=config,
            load_hand=loader_for(hands),
        )
        return export.document["selection"]["filters"]["identity"]

    assert echoed(OpportunityExportConfig(include_hero_name=True, include_room=True)) == [
        ["PokerStars", "private-alias"]
    ]
    assert echoed(OpportunityExportConfig(include_hero_name=True)) == [["<redacted>", "private-alias"]]
    assert echoed(OpportunityExportConfig(include_room=True)) == [["PokerStars", "<redacted>"]]


def test_event_and_time_bound_filters_follow_their_disclosure_permissions() -> None:
    """Event identifiers answer to include_room; time bounds are coarsened to the date."""
    hands = {1: bu_unopened_hand()}
    filters = {"tournament_id": ["T-42"], "date_from": datetime(2026, 3, 1, 10, 30)}
    default = build_opportunities_export(FakeDb([1]), filters, load_hand=loader_for(hands))
    echoed = default.document["selection"]["filters"]
    assert echoed["tournament_id"] == "<redacted>"
    assert echoed["date_from"] == "2026-03-01"
    fields = {r["field"] for r in default.document["redactions"]}
    assert "filters.tournament_id" in fields and "filters.date_from" in fields
    assert "10:30" not in canonical_json(default.document)

    permitted = build_opportunities_export(
        FakeDb([1]),
        filters,
        config=OpportunityExportConfig(include_room=True, include_exact_times=True),
        load_hand=loader_for(hands),
    )
    assert permitted.document["selection"]["filters"]["tournament_id"] == ["T-42"]
    assert permitted.document["selection"]["filters"]["date_from"] == "2026-03-01T10:30:00"


def test_the_export_refuses_an_unknown_spot_before_writing(tmp_path: Path) -> None:
    db = FakeDb([1])
    with pytest.raises(ValueError, match="unknown spots"):
        build_opportunities_export(db, {}, spots=("made_up_spot",), load_hand=loader_for({1: bu_unopened_hand()}))
    assert not list(tmp_path.iterdir())


# ---------------------------------------------------------------------------
# End-to-end on a throwaway SQLite: real import, real hand_factory read-back.
# ---------------------------------------------------------------------------


def _assert_bounded_pages(db, selection, last_id):
    pages = []
    after = 0
    while True:
        page = select_opportunity_page(db, {"game": ["omahahi", "holdem"]}, after=after, limit=2)
        pages.append(page)
        if page.next_after is None:
            break
        assert page.next_after > after
        after = page.next_after
    assert [p.selection.coverage.candidate_hands for p in pages] == [2, 2, 1]
    assert tuple(d for p in pages for d in p.selection.decisions) == selection.decisions
    assert sum(p.selection.coverage.exported_decisions for p in pages) == 3
    assert not select_opportunity_page(db, {"game": ["omahahi"]}, after=last_id).selection.decisions
    with pytest.raises(OpportunitySelectionCancelled):
        select_opportunity_page(db, {}, cancelled=lambda: True)
    checks = iter((False, False, True))
    with pytest.raises(OpportunitySelectionCancelled):
        select_opportunity_page(db, {}, limit=2, cancelled=lambda: next(checks))


def test_the_pipeline_runs_end_to_end_on_sqlite(importer: Any, fresh_db: Any, tmp_path: Path) -> None:
    import shutil

    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind

    ordered = [
        ("plo_bu_unopened_6max.txt", BU_UNOPENED, 3),
        ("plo_bu_facing_limpers_6max.txt", BU_FACING_LIMPERS, 3),
        ("plo_bb_vs_bu_open_6max.txt", BB_VS_BU_OPEN, 5),
        ("plo_3bet_6max.txt", None, None),  # hero is the small blind: no starting spot
        ("nl_3bet_6max.txt", None, None),  # NL: out of the starting scope
    ]
    for name, _spot, _index in ordered:
        copy = tmp_path / name
        shutil.copy(REVIEW_HH / name, copy)
        importer.addImportFile(str(copy), "PokerStars",
                               source_declaration=SourceDeclaration("PokerStars.COM", SourceKind.NATIVE))
    assert importer.runImport()[0] == len(ordered)

    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT siteHandNo, id FROM Hands")
    hand_ids = {int(site_id): hand_id for site_id, hand_id in cursor.fetchall()}
    assert len(hand_ids) == len(ordered)

    selection = select_opportunities(fresh_db, {"game": ["omahahi", "holdem"]})
    by_hand = {d.hand_id: d for d in selection.decisions}
    # Import order can vary with file discovery. Match the synthetic site IDs.
    for site_id, (_name, spot, index) in zip((2810000101, 2810000102, 2810000103, 2810000002, 2810000001),
                                              ordered, strict=True):
        hand_id = hand_ids[site_id]
        if spot is None:
            assert hand_id not in by_hand
        else:
            assert hand_id in by_hand, selection.coverage
            assert (by_hand[hand_id].spot, by_hand[hand_id].action_index) == (spot, index)
    exclusions = dict(selection.coverage.exclusions)
    assert exclusions["out_of_scope_game"] == 1  # the NL hand
    assert exclusions["spot_not_matched"] >= 1  # the PLO hand whose hero is the small blind
    assert selection.coverage.exported_decisions == 3
    assert selection.coverage.unavailable == 0

    _assert_bounded_pages(fresh_db, selection, max(hand_ids.values()))

    # The default loader path (hand_factory read-back) produced the reviews.
    export = build_opportunities_export(fresh_db, {"game": ["omahahi", "holdem"]})
    paths = export.write(tmp_path / "out")
    loaded = load_opportunities(paths["document"])
    assert verify_opportunities_manifest(json.loads(paths["manifest"].read_text(encoding="utf-8")), loaded)
    assert len(loaded["decisions"]) == 3
    for decision in loaded["decisions"]:
        review = decision["review"]
        assert review["game"] == "PLO" and review["table_size"] == 6
        assert review["hero_cards"] == "AsAdKhQh"
        assert "hero_name" not in review and "site" not in review
        assert review["selected_decision"] == decision["action_index"]
    # No real player name leaked into the document.
    assert "Hero" not in json.dumps(loaded["decisions"])
