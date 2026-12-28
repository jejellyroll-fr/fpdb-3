"""Checks for benchmark summaries and population validation."""

import pytest

from tools.benchmark_study_explorer import matches_reference, summarize, valid_observation, validate_corpus


def observation():
    return {
        "identities": {"hero": {"count": 2}, "field": {"count": 3}},
        "samples": {"hero": {"opportunities": 2, "actions": 0}, "field": {"opportunities": 3, "actions": 2}},
        "search_sql_selects": 0,
        "stale_results": 0,
    }


def test_summary_uses_nearest_rank_only_for_twenty_or_more_observations():
    assert summarize([1, 2, 3]) == {"n": 3, "median": 2, "max": 3, "p95_nearest_rank": None}
    assert summarize(list(range(1, 21)))["p95_nearest_rank"] == 19


@pytest.mark.parametrize("defect", ["population", "actions", "search", "stale"])
def test_invalid_observations_are_not_comparable(defect):
    result = observation()
    assert valid_observation(result)
    if defect == "population":
        result["samples"]["hero"]["opportunities"] = 1
    elif defect == "actions":
        result["samples"]["hero"]["actions"] = 3
    elif defect == "search":
        result["search_sql_selects"] = 1
    else:
        result["stale_results"] = 1
    assert not valid_observation(result)


def test_matching_but_incomplete_populations_are_rejected():
    samples = {"hero": {"opportunities": 2, "actions": 0}, "field": {"opportunities": 2, "actions": 0}}
    assert matches_reference("plo4_river", {"samples": samples})
    samples["field"]["opportunities"] = 1
    assert not matches_reference("plo4_river", {"samples": samples})


@pytest.mark.parametrize("hands", [list(range(1, 11)), list(range(1, 12)) + [1], list(range(2, 13))])
def test_incomplete_or_duplicate_corpus_is_rejected(tmp_path, hands):
    import sqlite3

    path = tmp_path / "synthetic.db3"
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE Gametypes(id INTEGER, category TEXT);"
                         "CREATE TABLE Hands(siteHandNo TEXT, gametypeId INTEGER);"
                         "INSERT INTO Gametypes VALUES(1, 'omahahi');")
        db.executemany("INSERT INTO Hands VALUES(?,1)", [(str(3400000000 + n),) for n in hands])
    with pytest.raises(ValueError, match="PLO river"):
        validate_corpus(path)


def test_complete_corpus_is_accepted(tmp_path):
    import sqlite3

    path = tmp_path / "synthetic.db3"
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE Gametypes(id INTEGER, category TEXT);"
                         "CREATE TABLE Hands(siteHandNo TEXT, gametypeId INTEGER);"
                         "INSERT INTO Gametypes VALUES(1, 'omahahi');")
        db.executemany("INSERT INTO Hands VALUES(?,1)", [(str(3400000000 + n),) for n in range(1, 12)])
    validate_corpus(path)


@pytest.mark.parametrize("failure", ["empty", "rejected", "errors", "duplicate"])
def test_fixture_import_failures_are_reported(failure):
    from unittest.mock import Mock

    from tools.prepare_study_benchmark import import_river_files

    importer = Mock()
    importer.addImportFile.return_value = failure != "rejected"
    importer.runImport.return_value = (
        10 if failure == "errors" else 11,
        1 if failure == "duplicate" else 0,
        0, 0, 1 if failure == "errors" else 0, 0.1,
    )
    paths = [] if failure == "empty" else list(range(11))
    with pytest.raises(ValueError):
        import_river_files(importer, paths)


def test_complete_fixture_import_is_accepted():
    from unittest.mock import Mock

    from tools.prepare_study_benchmark import import_river_files

    importer = Mock()
    importer.addImportFile.return_value = True
    importer.runImport.return_value = (11, 0, 0, 0, 0, 0.1)
    import_river_files(importer, list(range(11)))
    assert importer.addImportFile.call_count == 11
