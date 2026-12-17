"""Named, versioned filter presets (#951)."""

from __future__ import annotations

import json

import pytest

from fpdb_3_legacy.filter_model import FilterState, PeriodValue, RangeValue, Scope, Selection, capabilities_from_display
from fpdb_3_legacy.filter_presets import (
    SCHEMA_VERSION,
    Preset,
    PresetEdit,
    PresetError,
    PresetRepository,
    applicable,
    decode_state,
    encode_state,
    merge_criteria,
    preview_preset,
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
    assert updated.criteria["currencies"] == {"mode": "none", "values": []}
    # Everything the editing report did not mention is still there (#1085).
    assert updated.criteria["seats"] == {"low": 2, "high": 6}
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


# Writing a preset from another report (#1085). The graph viewer has no seats
# control, so a definition written from there used to lose everything that
# screen could not show.


def test_an_update_keeps_the_criteria_its_report_does_not_show(repo) -> None:
    preset = repo.save("Grind", Scope.CASH, STATE)
    edit = PresetEdit(FilterState.of({"games": Selection.subset(["holdem"])}), {"games": ("holdem", "omahahi")})

    updated = repo.update(preset.id, edit)

    assert updated.criteria["games"] == {"mode": "subset", "values": ["holdem"]}
    assert updated.criteria["seats"] == {"low": 2, "high": 6}
    assert updated.criteria["currencies"] == {"mode": "subset", "values": ["EUR"]}


def test_an_update_writes_every_criterion_its_report_shows(repo) -> None:
    preset = repo.save("Grind", Scope.CASH, STATE)
    edit = PresetEdit(
        FilterState.of({"seats": RangeValue(2, 2), "period": PeriodValue("custom", "2024-01-01", "2024-01-31")})
    )

    updated = repo.update(preset.id, edit)

    assert updated.criteria["seats"] == {"low": 2, "high": 2}
    assert updated.criteria["period"] == {"preset": "custom", "start": "2024-01-01", "end": "2024-01-31"}


@pytest.mark.parametrize("selection", [Selection.all(), Selection.none()], ids=["all", "none"])
def test_a_criterion_cleared_or_widened_on_screen_is_written_as_it_is(repo, selection) -> None:
    """An intentional All or None comes from a control this screen shows, so it is an edit."""
    preset = repo.save("Grind", Scope.CASH, STATE)
    edit = PresetEdit(FilterState.of({"games": selection}), {"games": ("holdem", "omahahi")})

    updated = repo.update(preset.id, edit)

    assert updated.criteria["games"] == {"mode": selection.mode.value, "values": []}


def test_a_saved_value_this_report_does_not_offer_stays_selected(repo) -> None:
    """A stake from another database is not on screen, so the user cannot have unchecked it."""
    preset = repo.save("Grind", Scope.CASH, FilterState.of({"stakes": Selection.subset(["2nl", "5pl"])}))
    edit = PresetEdit(FilterState.of({"stakes": Selection.subset(["2nl"])}), {"stakes": ("2nl", "10pl")})

    updated = repo.update(preset.id, edit)

    assert updated.criteria["stakes"] == {"mode": "subset", "values": ["2nl", "5pl"]}


def test_an_update_keeps_a_criterion_it_cannot_read() -> None:
    raw = {"gadget": {"mode": "subset", "values": ["x"]}, "seats": {"low": 6, "high": 2}}
    document = {
        "version": SCHEMA_VERSION,
        "presets": [{"id": "abc", "name": "Grind", "scope": "cash", "criteria": raw}],
    }
    store = Store(json.dumps(document))
    repository = PresetRepository(store.read, store.write)

    repository.update("abc", PresetEdit(FilterState.of({"period": PeriodValue("last7")})))

    item = json.loads(store.raw)["presets"][0]
    assert item["criteria"] == {**raw, "period": {"preset": "last7", "start": None, "end": None}}


def test_an_update_keeps_the_id_scope_database_and_version_of_the_document() -> None:
    narrow = {"seats": {"low": 2, "high": 6}}
    document = {
        "version": SCHEMA_VERSION,
        "presets": [{"id": "abc", "name": "Grind", "scope": "tournament", "database": None, "criteria": narrow}],
    }
    store = Store(json.dumps(document))
    repository = PresetRepository(store.read, store.write, database="main")

    repository.update("abc", PresetEdit(FilterState.of({"period": PeriodValue("last7")})))

    written = json.loads(store.raw)
    assert written["version"] == SCHEMA_VERSION
    assert written["presets"][0] | {"criteria": None} == {
        "id": "abc",
        "name": "Grind",
        "scope": "tournament",
        "database": None,
        "criteria": None,
    }


def test_a_save_as_over_the_same_name_merges_into_the_preset_it_replaces(repo) -> None:
    first = repo.save("Grind", Scope.CASH, STATE)
    edit = PresetEdit(FilterState.of({"currencies": Selection.subset(["USD"])}))

    again = repo.save("grind", Scope.CASH, edit, overwrite=True)

    assert again.id == first.id and again.name == "grind"
    assert again.criteria["currencies"] == {"mode": "subset", "values": ["USD"]}
    assert again.criteria["seats"] == {"low": 2, "high": 6}


def test_a_save_that_is_refused_writes_nothing(repo) -> None:
    repo.save("Grind", Scope.CASH, STATE)
    before = repo.store.raw
    writes = repo.store.writes

    with pytest.raises(PresetError, match="already exists"):
        repo.save("grind", Scope.CASH, FilterState())
    with pytest.raises(PresetError, match="needs a name"):
        repo.save("   ", Scope.CASH, STATE)

    assert repo.store.raw == before and repo.store.writes == writes


def test_a_write_that_fails_is_reported_and_leaves_the_document_alone() -> None:
    class ReadOnly(Store):
        def write(self, value: str | None) -> None:
            raise OSError("read-only settings file")

    raw = json.dumps(
        {"version": SCHEMA_VERSION, "presets": [{"id": "abc", "name": "Grind", "scope": "cash", "criteria": {}}]}
    )
    store = ReadOnly(raw)
    repository = PresetRepository(store.read, store.write)

    with pytest.raises(PresetError, match="could not be saved"):
        repository.update("abc", PresetEdit(FilterState.of({"period": PeriodValue("last7")})))

    assert store.raw == raw


def test_a_round_trip_between_two_reports_keeps_each_report_s_edits(repo) -> None:
    """Saved in Ring Player Stats, edited in the graph viewer, read back here (#1085)."""
    options = {"games": ("holdem", "omahahi", "razz")}
    source = repo.save("Grind", Scope.CASH, PresetEdit(FilterState.of({"seats": RangeValue(2, 6)}), options))
    graph = PresetEdit(FilterState.of({"games": Selection.subset(["holdem"])}), options)

    saved = repo.update(source.id, graph)

    state, problems = decode_state(saved.criteria)
    assert not problems
    assert state.get("seats") == RangeValue(2, 6)
    assert state.get("games") == Selection.subset(["holdem"])


def test_a_relative_period_stays_relative_after_an_update_from_another_report(repo) -> None:
    preset = repo.save("Grind", Scope.CASH, STATE)

    updated = repo.update(preset.id, PresetEdit(FilterState.of({"seats": RangeValue(2, 2)})))

    assert updated.criteria["period"] == {"preset": "last7", "start": None, "end": None}


def test_merging_an_edit_only_touches_the_criteria_it_names() -> None:
    saved = {"seats": {"low": 2, "high": 6}, "games": {"mode": "all", "values": []}}

    merged = merge_criteria(saved, FilterState.of({"games": Selection.none()}))

    assert merged == {"seats": {"low": 2, "high": 6}, "games": {"mode": "none", "values": []}}


# Previewing a preset before it is applied (#1089): what it would change, what it
# already holds, and what this report cannot honour, all worked out from a saved
# definition and the screen's own capabilities. Nothing is written and nothing
# is queried.

ALL_GAMES = ("holdem", "omahahi", "razz")
GAME_LABELS = {"holdem": "Hold'em", "omahahi": "Omaha Hi", "stud": "Stud"}


def preset_with(**criteria: object) -> Preset:
    return Preset("p1", "Grind", Scope.CASH, criteria)


def cash_screen(shown: dict[str, object], games: tuple[str, ...] = ALL_GAMES) -> PresetEdit:
    """A cash report's sidebar: the criteria it shows, and the values it offers."""
    options = {"games": games} if games else {}
    return PresetEdit(FilterState.of(shown), options, {"games": GAME_LABELS})


def test_a_preview_names_the_criteria_it_would_change() -> None:
    preset = preset_with(games={"mode": "subset", "values": ["omahahi", "razz"]})

    preview = preview_preset(preset, cash_screen({"games": Selection.all()}))

    assert [change.title for change in preview.changes] == ["Games"]
    assert preview.changes[0].value == "2 selected"
    assert not preview.partial
    assert preview.summary_text().startswith("Will apply: Games")


def test_a_preview_says_a_criterion_already_holds_the_saved_value() -> None:
    preset = preset_with(games={"mode": "subset", "values": ["omahahi"]})

    preview = preview_preset(preset, cash_screen({"games": Selection.subset(["omahahi"])}))

    assert preview.unchanged == ("Games",)
    assert not preview.changes
    assert not preview.partial
    # Nothing to do at all: one sentence says it, and the detail names the criteria.
    assert "Nothing would change" in preview.summary_text()
    assert "Already as saved: Games" in preview.detail_text()


def test_a_preview_shows_one_value_by_its_label_not_its_canonical_id() -> None:
    preset = preset_with(games={"mode": "subset", "values": ["omahahi"]})

    preview = preview_preset(preset, cash_screen({"games": Selection.all()}))

    assert preview.changes[0].value == "Omaha Hi"


def test_a_preview_reports_a_field_this_report_has_no_control_for() -> None:
    """The Graph Viewer has no seats control: a seat constraint is partial there (#1089)."""
    preset = preset_with(seats={"low": 2, "high": 6}, games={"mode": "all", "values": []})

    preview = preview_preset(preset, cash_screen({"games": Selection.all()}))

    assert preview.unsupported == ("Number of players",)
    assert preview.partial
    assert "Not available in this report: Number of players" in preview.summary_text()
    # A field it cannot set is not also announced as a change it would make.
    assert not preview.changes
    assert "Number of players" not in {change.title for change in preview.changes}
    # What it can set is still applied: one unavailable field does not withdraw the rest.
    assert preview.state.get("games") == Selection.all()


def test_a_preview_reports_a_saved_value_the_database_no_longer_offers() -> None:
    preset = preset_with(games={"mode": "subset", "values": ["omahahi", "razz"]})

    preview = preview_preset(preset, cash_screen({"games": Selection.all()}, games=("holdem", "omahahi")))

    assert preview.unavailable == (("Games", ("razz",)),)
    assert preview.partial
    assert "razz" in preview.detail_text()


def test_a_preview_reports_a_saved_criterion_that_cannot_be_read() -> None:
    preset = Preset("p1", "Grind", Scope.CASH, {"games": {"mode": "sideways", "values": []}})

    preview = preview_preset(preset, cash_screen({"games": Selection.all()}))

    assert len(preview.unreadable) == 1
    assert preview.partial
    assert "could not be read" in preview.summary_text()


def test_a_preview_keeps_a_whole_list_and_a_span_readable() -> None:
    preset = preset_with(
        games={"mode": "subset", "values": ["holdem", "omahahi", "razz"]},
        seats={"low": 2, "high": 6},
        period={"preset": "last7", "start": None, "end": None},
    )
    screen = cash_screen({"games": Selection.none(), "seats": RangeValue(), "period": PeriodValue()})

    detail = preview_preset(preset, screen).detail_text()

    assert "Games: 3 selected" in detail
    assert "Number of players: 2\u20136" in detail
    assert "Period: " in detail


def test_a_preview_of_the_screen_s_own_state_changes_nothing(repo) -> None:
    saved = repo.save("Grind", Scope.CASH, PresetEdit(FilterState.of({"games": Selection.subset(["omahahi"])})))
    screen = cash_screen({"games": Selection.subset(["omahahi"])})

    preview = preview_preset(saved, screen)

    assert not preview.changes and not preview.partial
    assert preview.state.get("games") == Selection.subset(["omahahi"])
