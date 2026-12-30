"""Guided questions use stable declarative study metadata."""

import json

import pytest

from fpdb_3_legacy import research_studies as studies


def test_shipped_questions_cover_the_catalogue_without_changing_variants():
    registry = studies.builtin_studies()
    assert len(registry.studies) == 43
    assert sum(s.tournament is False for s in registry.studies) == 33
    assert sum(s.tournament is True for s in registry.studies) == 10
    assert sum("omahahi" in s.games for s in registry.studies) == 22
    assert sum({"omahahi", "5_omahahi"} <= set(s.games) for s in registry.studies) == 14
    assert {q.id for q in registry.guided_questions()} == set(studies.QUESTION_LABELS) - {"mixed-game"}
    assert "srp_pfr_ip_flop" in {s.id for s in registry.question_studies("cbet", game="holdem", tournament=False)}
    assert [s.id for s in registry.question_studies("first-in", game="holdem", tournament=True)] == ["mtt_preflop_rfi"]
    assert all(s.tournament is False for s in registry.question_studies("omaha-river", game="omahahi"))
    assert not registry.question_studies("omaha-river", game="5_omahahi")


def test_optional_multiple_and_duplicate_questions_are_scoped():
    original = studies.builtin_studies().get("srp_pfr_ip_flop").as_dict()
    mapped = {**original, "id": "extra", "questions": ["cbet", "facing-cbet", "cbet"]}
    legacy = {key: value for key, value in original.items() if key != "questions"}
    legacy["id"] = "legacy"
    registry = studies.StudyRegistry.from_mappings([mapped, legacy])
    assert registry.get("extra").questions == ("cbet", "facing-cbet")
    assert registry.get("legacy").questions == ()
    assert {q.id: q.count for q in registry.guided_questions()} == {"cbet": 1, "facing-cbet": 1}
    assert [s.id for s in registry.question_studies("cbet", study_ids={"legacy"})] == []
    assert registry.get("legacy").id == "legacy"
    assert studies.StudySpec.from_mapping(registry.get("extra").as_dict()).questions == ("cbet", "facing-cbet")


@pytest.mark.parametrize("value", [["unknown"], ["Cbet"], [""], [42], None])
def test_invalid_question_ids_are_rejected(value):
    payload = studies.builtin_studies().get("srp_pfr_ip_flop").as_dict()
    with pytest.raises(studies.StudyValidationError):
        studies.StudySpec.from_mapping({**payload, "questions": value})


def test_new_pack_updates_counts_without_widget_changes(tmp_path):
    source = studies.builtin_studies().get("srp_pfr_ip_flop").as_dict()
    extra = {**source, "id": "extra-cbet", "questions": ["cbet", "cbet", "facing-cbet"]}
    legacy = {key: value for key, value in source.items() if key != "questions"}
    legacy["id"] = "legacy"
    pack = {"schema_version": 1, "pack": "test", "studies": [extra, legacy]}
    (tmp_path / "test.json").write_text(json.dumps(pack), encoding="utf-8")
    registry = studies.load_study_registry(tmp_path)
    assert {q.id: q.count for q in registry.guided_questions(game="holdem", tournament=False)} == {
        "cbet": 1, "facing-cbet": 1,
    }
    assert not registry.guided_questions(game="omahahi")
    assert not registry.question_studies("cbet", study_ids=[])
    assert registry.get("legacy").questions == ()
    with pytest.raises(studies.StudyValidationError, match="unknown question"):
        registry.question_studies("missing")


def test_every_scoped_count_matches_distinct_study_ids():
    registry = studies.builtin_studies()
    for game in ("holdem", "omahahi", "5_omahahi"):
        for tournament in (True, False):
            for question in registry.guided_questions(game=game, tournament=tournament):
                matches = registry.question_studies(question.id, game=game, tournament=tournament)
                assert question.count == len({study.id for study in matches})
