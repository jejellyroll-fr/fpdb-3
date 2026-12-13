"""Named, versioned filter presets (#951)."""

from __future__ import annotations

import json

import pytest

from fpdb_3_legacy.filter_model import FilterState, PeriodValue, RangeValue, Scope, Selection, capabilities_from_display
from fpdb_3_legacy.filter_presets import (
    SCHEMA_VERSION,
    PresetError,
    PresetRepository,
    applicable,
    decode_state,
    encode_state,
)

STATE = FilterState.of(
    {
        "games": Selection.subset(["omahahi"]),
        "currencies": Selection.subset(["EUR"]),
        "stakes": Selection.all(),
        "seats": RangeValue(2, 6),
        "period": PeriodValue("last7"),
        "group_by": Selection.subset(["limits"]),  # a display option: never saved
    },
)


class Store:
    def __init__(self, raw: str | None = None) -> None:
        self.raw = raw
        self.writes = 0

    def read(self) -> str | None:
        return self.raw

    def write(self, value: str | None) -> None:
        self.raw = value
        self.writes += 1


@pytest.fixture
def repo() -> PresetRepository:
    store = Store()
    repository = PresetRepository(store.read, store.write, database="main")
    repository.store = store  # type: ignore[attr-defined]
    return repository


def test_state_round_trips_through_json_without_display_options() -> None:
    encoded = encode_state(STATE)
    assert "group_by" not in encoded
    decoded, problems = decode_state(json.loads(json.dumps(encoded)))
    assert not problems
    assert decoded.get("games") == Selection.subset(["omahahi"])
    assert decoded.get("stakes") == Selection.all()
    assert decoded.get("seats") == RangeValue(2, 6)
    assert decoded.get("period") == PeriodValue("last7")


def test_relative_period_is_stored_as_a_name_not_dates() -> None:
    assert encode_state(STATE)["period"] == {"preset": "last7", "start": None, "end": None}


def test_decode_reports_unknown_and_invalid_criteria_instead_of_dropping_them_silently() -> None:
    state, problems = decode_state(
        {
            "currencies": {"mode": "subset", "values": ["EUR"]},
            "wat": {"mode": "all", "values": []},
            "period": {"preset": "yesterday"},
            "seats": {"low": 6, "high": 2},
            "games": {"mode": "subset", "values": [1]},
        },
    )
    assert state.get("currencies") == Selection.subset(["EUR"])
    assert sorted(p.split(":")[0] for p in problems) == ["games", "period", "seats", "wat"]


def test_save_list_get_sorted_and_scoped(repo) -> None:
    repo.save("My PLO grind", Scope.CASH, STATE)
    repo.save("alpha", Scope.CASH, STATE)
    repo.save("MTT review", Scope.TOURNAMENT, STATE)
    assert [p.name for p in repo.list(Scope.CASH)] == ["alpha", "My PLO grind"]
    assert [p.name for p in repo.list(Scope.TOURNAMENT)] == ["MTT review"]
    preset = repo.list(Scope.CASH)[0]
    assert repo.get(preset.id) == preset
    assert json.loads(repo.store.raw)["version"] == SCHEMA_VERSION


def test_names_are_unique_per_scope_ignoring_case_and_overwrite_is_explicit(repo) -> None:
    first = repo.save("Grind", Scope.CASH, STATE)
    with pytest.raises(PresetError, match="already exists"):
        repo.save("grind", Scope.CASH, STATE)
    repo.save("Grind", Scope.TOURNAMENT, STATE)  # another scope: fine
    again = repo.save("grind", Scope.CASH, FilterState(), overwrite=True)
    assert again.id == first.id and again.name == "grind"
    assert len(repo.list(Scope.CASH)) == 1


def test_names_are_validated(repo) -> None:
    with pytest.raises(PresetError):
        repo.save("   ", Scope.CASH, STATE)
    with pytest.raises(PresetError):
        repo.save("x" * 61, Scope.CASH, STATE)
    assert repo.save("  two   words ", Scope.CASH, STATE).name == "two words"


def test_rename_duplicate_update_delete(repo) -> None:
    a = repo.save("A", Scope.CASH, STATE)
    b = repo.save("B", Scope.CASH, STATE)
    with pytest.raises(PresetError):
        repo.rename(a.id, "b")
    assert repo.rename(a.id, "A2").name == "A2"
    copy = repo.duplicate(a.id)
    assert copy.name == "A2 (copy)" and copy.id != a.id and copy.criteria == a.criteria
    assert repo.duplicate(a.id).name == "A2 (copy 2)"
    updated = repo.update(b.id, FilterState.of({"currencies": Selection.none()}))
    assert updated.criteria == {"currencies": {"mode": "none", "values": []}}
    repo.delete(b.id)
    assert repo.get(b.id) is None
    with pytest.raises(PresetError, match="no longer exists"):
        repo.delete(b.id)


def test_presets_are_scoped_to_their_database(repo) -> None:
    repo.save("Here", Scope.CASH, STATE)
    other = PresetRepository(repo.store.read, repo.store.write, database="other")
    assert other.list() == []
    other.save("There", Scope.CASH, STATE)
    assert [p.name for p in repo.list()] == ["Here"]
    assert [p.name for p in other.list()] == ["There"]


def test_a_newer_or_unreadable_document_is_never_overwritten() -> None:
    for raw in ('{"version": 99, "presets": []}', "not json", '{"presets": []}', '{"version": 1, "presets": [{}]}'):
        store = Store(raw)
        repository = PresetRepository(store.read, store.write)
        assert repository.list() == []
        with pytest.raises(PresetError, match="left untouched"):
            repository.save("x", Scope.CASH, STATE)
        assert store.raw == raw and store.writes == 0


def test_older_documents_are_migrated_on_read(monkeypatch) -> None:
    from fpdb_3_legacy import filter_presets

    monkeypatch.setattr(filter_presets, "SCHEMA_VERSION", 2)
    monkeypatch.setitem(
        filter_presets._MIGRATIONS,
        1,
        lambda doc: {"version": 2, "presets": [{**p, "name": p["name"].upper()} for p in doc["presets"]]},
    )
    old = {"version": 1, "presets": [{"id": "a", "name": "grind", "scope": "cash", "criteria": {}}]}
    store = Store(json.dumps(old))
    assert [p.name for p in PresetRepository(store.read, store.write).list()] == ["GRIND"]


def test_a_preset_only_applies_to_reports_reading_its_scope(repo) -> None:
    preset = repo.save("Grind", Scope.CASH, STATE)
    assert applicable(preset, capabilities_from_display("cash", {"UseType": "ring", "Games": True}))
    assert not applicable(preset, capabilities_from_display("tour", {"UseType": "tour", "TourneyBuyin": True}))


@pytest.mark.parametrize("bad", [None, 3, "text", ["low", "high"]])
def test_a_criterion_that_is_not_an_object_is_reported_not_raised(bad) -> None:
    """A damaged document must not stop the readable criteria from applying."""
    decoded, problems = decode_state({"seats": bad, "games": bad, "period": bad, "stakes": {"mode": "all"}})
    assert sorted(problem.split(":")[0] for problem in problems) == ["games", "period", "seats"]
    assert decoded.get("stakes") == Selection.all()
