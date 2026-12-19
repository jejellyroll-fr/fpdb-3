"""The consented paired analysis of two windows of one identity (#1062, 3b).

The corpus is the shared hand-checked one from
``tests/test_research_longitudinal.py``: day 1 is 8 hands in two sessions at
bb 100 (+350 cents), day 2 plus is 6 hands over two stakes (bb 200 then
bb 100, +200 cents). Every name is synthetic.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import pytest

from fpdb_3_legacy.Database import Database
from fpdb_3_legacy.research_export import REDACTED, ExportConfig, verify_manifest
from fpdb_3_legacy.research_longitudinal import Window
from fpdb_3_legacy.research_longitudinal_paired import (
    DEFAULT_CONSENT_STATEMENT,
    KIND_PAIRED_COMPARISON,
    PAIRED_JSON_SCHEMA,
    PAIRED_LIMITS,
    PairedConsent,
    compare_paired,
    export_paired,
    load_paired_export,
    validate_paired_document,
)
from tests.helpers import analytics_golden as golden
from tests.helpers import research_export_validator as validator
from tests.test_research_longitudinal import DAY1, DAY2_PLUS, HERO, SITE_NAME, seed_longitudinal_corpus

CONSENT = PairedConsent(granted=True, statement="the caller consents to this demo pairing")


@pytest.fixture(scope="module")
def paired_db(tmp_path_factory: pytest.TempPathFactory) -> Database:
    """A throwaway SQLite database holding only the synthetic corpus."""
    tmp = tmp_path_factory.mktemp("research-longitudinal-paired")
    config = golden.build_config(tmp)
    database = Database(config)
    database.recreate_tables()
    seed_longitudinal_corpus(database.get_cursor(), "?")
    database.commit()
    return database


def _walk_keys(value: Any) -> set[str]:
    """Every key anywhere in a JSON-shaped document."""
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(key)
            keys |= _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            keys |= _walk_keys(item)
    return keys


# ---------------------------------------------------------------------------
# The consent gate.
# ---------------------------------------------------------------------------


def test_the_analysis_refuses_without_consent(paired_db: Database) -> None:
    with pytest.raises(ValueError, match="explicit PairedConsent"):
        compare_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=PairedConsent())
    with pytest.raises(ValueError, match="explicit PairedConsent"):
        export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=PairedConsent(granted=False))


def test_the_consent_is_recorded(paired_db: Database) -> None:
    export = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)

    assert export.document["consent"] == {"granted": True, "statement": CONSENT.statement}
    assert export.document["disclosure_review"]["pairing_consented"] is True
    assert any(CONSENT.statement in note for note in export.document["notes"])
    # The default statement when the caller wrote none.
    assert PairedConsent(granted=True).as_dict()["statement"] == DEFAULT_CONSENT_STATEMENT


# ---------------------------------------------------------------------------
# The comparison itself.
# ---------------------------------------------------------------------------


def test_the_delta_is_hand_checked(paired_db: Database) -> None:
    comparison = compare_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)

    # Day 1: +350 cents over 8 hands at bb 100 -> 43.75 bb/100.
    # Day 2 plus: +200 cents over 6 hands (4 at bb 200, 2 at bb 100) -> 16.67.
    assert comparison.delta_bb_per_100 == pytest.approx(-27.0833)
    assert comparison.delta_hands == -2
    assert comparison.delta_sessions == 0
    assert comparison.composition_changed is True
    assert any("Unequal volume" in note for note in comparison.notes)
    assert any("composition changed" in note for note in comparison.notes)
    assert any("Paired analysis" in note for note in comparison.notes)
    assert any("Descriptive comparison only" in note for note in comparison.notes)
    json.dumps(comparison.as_dict())


def test_the_window_checks_are_the_shared_ones(paired_db: Database) -> None:
    with pytest.raises(ValueError, match="ordered and disjoint"):
        compare_paired(
            paired_db,
            HERO,
            Window(start=datetime(2026, 3, 1), end=datetime(2026, 3, 3)),
            Window(start=datetime(2026, 3, 2), end=datetime(2026, 3, 4)),
            consent=CONSENT,
        )
    with pytest.raises(ValueError, match="bounded windows"):
        compare_paired(paired_db, HERO, Window(), DAY2_PLUS, consent=CONSENT)
    # The pairing is by construction one identity: a filter spanning several
    # players is refused by the series itself.
    with pytest.raises(ValueError, match="per player"):
        compare_paired(paired_db, {}, DAY1, DAY2_PLUS, consent=CONSENT)


def test_the_room_clause_follows_its_permission(paired_db: Database) -> None:
    filters = {"player": ["Hero"], "site": [SITE_NAME]}
    default = export_paired(paired_db, filters, DAY1, DAY2_PLUS, consent=CONSENT)
    assert default.document["population"]["criteria"]["site"] == REDACTED
    assert any(entry["field"] == "filters.site" for entry in default.document["redactions"])
    assert default.document["disclosure_review"]["room_disclosed"] is False
    assert SITE_NAME not in json.dumps(default.document)

    permitted = export_paired(
        paired_db, filters, DAY1, DAY2_PLUS, consent=CONSENT, config=ExportConfig(include_room=True)
    )
    assert permitted.document["population"]["criteria"]["site"] == [SITE_NAME]
    assert permitted.document["disclosure_review"]["room_disclosed"] is True


def test_the_pairing_refuses_mismatched_identities(paired_db: Database) -> None:
    # Empty filters can match several players: a before window holding only
    # Villain's hands (16 and 17, at 10:30 and 10:35 on day 1) against
    # DAY2_PLUS, which holds only Hero's hands, passed both per-window reads
    # before the union check existed -- a supposedly same-identity comparison
    # between two different people.
    before = Window(start=datetime(2026, 3, 1, 10, 30), end=datetime(2026, 3, 1, 10, 40))
    with pytest.raises(ValueError, match="one identity"):
        compare_paired(paired_db, {}, before, DAY2_PLUS, consent=CONSENT)
    with pytest.raises(ValueError, match="one identity"):
        export_paired(paired_db, {}, before, DAY2_PLUS, consent=CONSENT)

    # The same shape under a single-player filter is allowed: both sides are
    # Villain's (the after side is empty, which carries no identity evidence).
    villain = {"player": ["Villain"]}
    comparison = compare_paired(
        paired_db,
        villain,
        Window(start=datetime(2026, 3, 1), end=datetime(2026, 3, 1, 10, 40)),
        Window(start=datetime(2026, 3, 1, 10, 40), end=datetime(2026, 3, 2)),
        consent=CONSENT,
    )
    assert comparison.before.players == 1
    assert comparison.after.hands == 0
    assert comparison.delta_bb_per_100 is None


def test_the_interval_is_deterministic_and_documents_its_unit(paired_db: Database) -> None:
    first = compare_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)
    second = compare_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)

    assert first.interval == second.interval
    assert first.interval.status == "cluster_bootstrap"
    assert first.interval.unit == "session"
    assert first.interval.level == 0.95
    assert first.interval.replicates == 2000
    assert first.interval.low is not None and first.interval.high is not None
    assert first.interval.low <= first.interval.high
    # The pairing assumption is stated, not hidden.
    assert any("cross-window session dependence is not modeled" in limit for limit in PAIRED_LIMITS)


def test_the_interval_is_unsupported_without_the_unit(paired_db: Database) -> None:
    # A before window holding a single session (hands 1-5, 10:00-10:20):
    # fewer than two usable sessions cannot establish the session unit.
    before = Window(start=datetime(2026, 3, 1), end=datetime(2026, 3, 1, 10, 30))
    comparison = compare_paired(paired_db, HERO, before, DAY2_PLUS, consent=CONSENT)

    assert comparison.interval.status == "unsupported"
    assert comparison.interval.unit == "session"
    assert "before 1" in comparison.interval.reason
    assert comparison.interval.low is None and comparison.interval.high is None


# ---------------------------------------------------------------------------
# The export: round-trip, determinism, independent validation.
# ---------------------------------------------------------------------------


def test_the_export_round_trips_and_validates_independently(paired_db: Database, tmp_path: Any) -> None:
    export = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)
    paths = export.write(tmp_path / "paired-out")

    assert load_paired_export(paths["document"]) == export.document
    assert json.loads(paths["manifest"].read_text(encoding="utf-8")) == export.manifest
    assert verify_manifest(export.manifest, export.document)
    assert not validator.validate_against_schema(export.document, PAIRED_JSON_SCHEMA)
    assert validator.independent_content_hash(export.document) == export.manifest["content_hash"]
    validate_paired_document(export.document)
    assert export.hash == export.manifest["content_hash"]


def test_the_export_is_deterministic(paired_db: Database, tmp_path: Any) -> None:
    first = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)
    second = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)

    assert first.hash == second.hash
    first_paths = first.write(tmp_path / "a")
    second_paths = second.write(tmp_path / "b")
    assert first_paths["document"].read_bytes() == second_paths["document"].read_bytes()
    assert first_paths["manifest"].read_bytes() == second_paths["manifest"].read_bytes()


def test_the_manifest_describes_from_the_redacted_criteria(paired_db: Database) -> None:
    export = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT, study_id="paired-demo")

    assert export.document["study_id"] == "paired-demo"
    description = export.manifest["query_description"]
    assert KIND_PAIRED_COMPARISON in description
    assert "Hero" not in description
    assert REDACTED in description
    assert export.manifest["counts"]["reports"] == 2


# ---------------------------------------------------------------------------
# The privacy boundary, self-checked against the #1061 clauses.
# ---------------------------------------------------------------------------


def test_no_raw_identifiers_reach_the_paired_document(paired_db: Database) -> None:
    export = export_paired(
        paired_db,
        HERO,
        Window(start=datetime(2026, 3, 1), end=datetime(2026, 3, 3)),
        Window(start=datetime(2026, 3, 3), end=datetime(2026, 3, 6)),
        consent=CONSENT,
    )
    text = json.dumps(export.document)

    keys = _walk_keys(export.document)
    assert "hand_ids" not in keys
    assert "hand_id" not in keys
    assert "actual_start" not in keys
    assert "actual_end" not in keys
    assert "Hero" not in text
    assert "Villain" not in text
    assert export.document["population"]["criteria"]["player"] == REDACTED
    assert any(entry["field"] == "filters.player" for entry in export.document["redactions"])
    assert export.document["disclosure_review"]["reviewed"] is False


def test_the_permissions_apply_to_both_sides(paired_db: Database) -> None:
    default = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT)
    for side in ("before", "after"):
        assert default.document["reports"][side]["rake_minor"] is None
    fields = {entry["field"] for entry in default.document["redactions"]}
    assert "reports.before.rake_minor" in fields
    assert "reports.after.rake_minor" in fields

    permitted = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT, config=ExportConfig(include_rake=True))
    # Day 1: 8 hands at 5 cents; day 2 plus: 4 hands at 10 cents and 2 at 5.
    assert permitted.document["reports"]["before"]["rake_minor"] == 40.0
    assert permitted.document["reports"]["after"]["rake_minor"] == 50.0

    no_stakes = export_paired(
        paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT, config=ExportConfig(include_stakes=False)
    )
    for side in ("before", "after"):
        assert no_stakes.document["reports"][side]["stake_exposure"] == []
    assert "reports.before.stake_exposure" in no_stakes.document["suppression"]["withheld_sections"]
    assert "reports.after.stake_exposure" in no_stakes.document["suppression"]["withheld_sections"]

    no_intervals = export_paired(
        paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT, config=ExportConfig(include_intervals=False)
    )
    interval = no_intervals.document["comparison"]["interval"]
    assert interval["low"] is None and interval["high"] is None
    assert interval["status"] == "cluster_bootstrap"
    assert interval["unit"] == "session"


def test_a_small_window_withholds_the_delta(paired_db: Database) -> None:
    # A one-hand before window (hand 8) against day 2 plus: the delta would
    # re-derive the withheld result, so it goes too.
    before = Window(end=datetime(2026, 3, 2), hand_count=1)
    export = export_paired(paired_db, HERO, before, DAY2_PLUS, consent=CONSENT)

    assert export.document["sample"]["before"]["hands"] == 1
    assert export.document["comparison"]["delta_bb_per_100"] is None
    assert export.document["comparison"]["interval"] is None
    assert "comparison" in export.document["suppression"]["withheld_sections"]
    assert any(entry["field"] == "comparison.delta" for entry in export.document["redactions"])
    # The small side's results are withheld; the normal side still exports.
    assert export.document["reports"]["before"]["profit_minor"] is None
    assert export.document["reports"]["after"]["profit_minor"] == 200.0
    assert any(entry["field"] == "reports.before.results" for entry in export.document["redactions"])
    assert verify_manifest(export.manifest, export.document)
    validate_paired_document(export.document)


# ---------------------------------------------------------------------------
# The version gate.
# ---------------------------------------------------------------------------


def test_the_version_gate_refuses_what_it_cannot_read(paired_db: Database) -> None:
    document = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT).document

    with pytest.raises(ValueError, match="unknown export schema"):
        validate_paired_document({**document, "schema": "some.other-schema"})
    with pytest.raises(ValueError, match="newer than"):
        validate_paired_document({**document, "schema_version": 999})
    with pytest.raises(ValueError, match="unknown export kind"):
        validate_paired_document({**document, "kind": "longitudinal_window_study"})
    with pytest.raises(ValueError, match="missing 'reports'"):
        validate_paired_document({key: value for key, value in document.items() if key != "reports"})
    with pytest.raises(ValueError, match="granted consent"):
        validate_paired_document({**document, "consent": {"granted": False, "statement": "revoked"}})
    with pytest.raises(ValueError, match="non-negative integer"):
        validate_paired_document(
            {**document, "sample": {**document["sample"], "before": {**document["sample"]["before"], "hands": -1}}}
        )
    with pytest.raises(ValueError, match="must be an object"):
        validate_paired_document([1, 2, 3])


def test_the_independent_validator_catches_a_broken_document(paired_db: Database) -> None:
    document = export_paired(paired_db, HERO, DAY1, DAY2_PLUS, consent=CONSENT).document
    broken = {**document, "kind": "something_else"}

    assert validator.validate_against_schema(broken, PAIRED_JSON_SCHEMA)
    with pytest.raises(ValueError, match="unknown export kind"):
        validate_paired_document(broken)
