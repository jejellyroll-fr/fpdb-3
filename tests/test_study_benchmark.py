"""Checks for benchmark summaries and population validation."""

from hashlib import sha256

import pytest

from tools.benchmark_study_explorer import (
    matches_reference,
    select_preview,
    summarize,
    valid_observation,
    validate_corpus,
)


def test_standalone_benchmark_can_resolve_catalogue(tmp_path):
    import os
    import subprocess  # nosec B404 - isolated local Python process
    import sys
    from pathlib import Path

    script = Path(__file__).resolve().parents[1] / "tools" / "benchmark_study_explorer.py"
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH"}
    subprocess.run(  # nosec B603  # nosemgrep - fixed code and local script path
        [sys.executable, "-c", "import runpy,sys; runpy.run_path(sys.argv[1])['scenario_contract']()", str(script)],
        cwd=tmp_path, env=env, check=True,
    )


@pytest.mark.qt
@pytest.mark.parametrize("compact", [False, True])
def test_preview_renders_once_from_selection(qtbot, compact):
    from types import SimpleNamespace

    from PySide6.QtCore import QEvent, QObject, Qt
    from PySide6.QtWidgets import QLabel, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

    widget = QWidget()
    qtbot.addWidget(widget)
    layout = QVBoxLayout(widget)
    study_list = QListWidget(widget)
    title = QLabel("", widget)
    layout.addWidget(study_list)
    layout.addWidget(title)
    item = QListWidgetItem("Study", study_list)
    item.setData(Qt.ItemDataRole.UserRole, "study")
    renders = []

    def render(*_):
        renders.append("render")
        title.setText("Study")

    study_list.currentItemChanged.connect(render)
    explorer = SimpleNamespace(study_list=study_list, study_title=title, _render_selected=render)
    if compact:
        explorer.detail = SimpleNamespace(title=title)

    class Monitor(QObject):
        target = None
        painted = False

        def eventFilter(self, watched, event):  # pylint: disable=invalid-name
            if watched is self.target and event.type() == QEvent.Type.Paint:
                self.painted = True
            return False

    monitor = Monitor(widget)
    title.installEventFilter(monitor)
    with qtbot.waitExposed(widget):
        widget.show()
    select_preview(explorer, "study", monitor, lambda predicate: qtbot.waitUntil(predicate, timeout=3000))
    assert title.text() == "Study"
    assert renders == ["render"]


def observation():
    return {
        "identities": {"hero": {"count": 2, "sha256": "a" * 64}, "field": {"count": 3, "sha256": "b" * 64}},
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


EXPECTED = {
    "cash_cbet_ip": ((36, 20), (165, 112)),
    "mtt_open_depth": ((769, 121), (3450, 513)),
    "plo4_river": ((2, 0), (2, 0)),
    "favorite_search": ((1058, 160), (5333, 757)),
}


@pytest.mark.parametrize("scenario", list(EXPECTED))
@pytest.mark.parametrize("mutation", ["missing_field", "missing_hero_sha256"])
def test_incomplete_decision_identities_are_rejected(scenario, mutation):
    samples, identities = {}, {}
    for side, (n, actions) in zip(("hero", "field"), EXPECTED[scenario], strict=True):
        samples[side] = {"opportunities": n, "actions": actions}
        token = f"{scenario}/{side}".encode()
        identities[side] = {"count": n, "sha256": sha256(token).hexdigest()}
    result = {
        "identities": identities,
        "samples": samples,
        "search_sql_selects": 0,
        "stale_results": 0,
    }
    assert matches_reference(scenario, result)
    assert valid_observation(result)
    if mutation == "missing_field":
        del identities["field"]
    else:
        del identities["hero"]["sha256"]
    assert not valid_observation(result)


def complete_series():
    from tools.benchmark_study_explorer import REFERENCE_SAMPLES, SCENARIOS, SEARCH_TERMS, scenario_contract

    rows = []
    studies = {name: study for name, study, _ in SCENARIOS}
    for scenario, sides in REFERENCE_SAMPLES.items():
        for version in ("A", "B"):
            for repetition in range(2):
                result = {
                    "study": studies[scenario], "panel": scenario_contract()[scenario][1],
                    "panel_count": 2, "viewport_measured": [1440, 1000],
                    "search_term": SEARCH_TERMS[scenario],
                    "scenario": scenario,
                    "identities": {side: {"count": n, "sha256": "a" * 64} for side, (n, _) in sides.items()},
                    "samples": {side: {"opportunities": n, "actions": a} for side, (n, a) in sides.items()},
                    "search_sql_selects": 0, "stale_results": 0,
                    **dict.fromkeys(("search_ms", "preview_ms", "panel_ms", "component_init_ms",
                                     "sql_selects", "dashboard_workers", "key_events", "wheel_events",
                                     "mouse_presses"), 0),
                }
                rows.append(dict(scenario=scenario, version=version, repetition=repetition, result=result))
    return rows


def test_summary_rejects_matching_but_incomplete_identities():
    from tools.benchmark_study_explorer import summarize_series

    rows = complete_series()
    assert summarize_series(rows, ["A", "B"], 2)["comparable"]
    for row in rows:
        del row["result"]["identities"]["field"]
    report = summarize_series(rows, ["A", "B"], 2)
    assert not report["comparable"]
    assert report["errors"]
    assert not report["summary"]["plo4_river"]["comparable"]


@pytest.mark.parametrize("defect", ["missing", "duplicate", "worker", "unknown", "different_hash", "bad_metric"])
def test_summary_requires_complete_consistent_series(defect):
    from tools.benchmark_study_explorer import summarize_series

    rows = complete_series()
    if defect == "missing":
        rows.pop()
    elif defect == "duplicate":
        rows.append(rows[0])
    elif defect == "worker":
        rows[0] = {**rows[0], "error": "failed"}
    elif defect == "unknown":
        rows[0] = {**rows[0], "scenario": "unknown"}
    elif defect == "different_hash":
        rows[0]["result"]["identities"]["hero"]["sha256"] = "b" * 64
    else:
        del rows[0]["result"]["panel_ms"]
    report = summarize_series(rows, ["A", "B"], 2)
    assert not report["comparable"]
    assert report["errors"] or any(x["errors"] for x in report["summary"].values())


def test_cold_trial_uses_disposable_profile_and_one_observation(tmp_path, monkeypatch):
    import subprocess
    from pathlib import Path

    from tools.benchmark_study_explorer import cold_trial

    (tmp_path / "fpdb_3_legacy").mkdir()
    (tmp_path / "fpdb_3_legacy" / "GuiStudyExplorer.py").touch()
    monkeypatch.setenv("PRIVATE_TOKEN", "must not reach worker")
    profiles = []

    class Process:
        returncode = 0

        def __init__(self, _cmd, **kwargs):
            env = kwargs["env"]
            profiles.append(env["HOME"])
            assert "PRIVATE_TOKEN" not in env
            assert env["QT_QPA_PLATFORM"] == "offscreen"
            assert env["FPDB_BENCH_CATALOGUE_SIZE"] == "500"
            assert kwargs["cwd"] == tmp_path

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def communicate(self, data, timeout):
            assert data == '{"scenario": "plo4_river"}\n{"stop":true}\n'
            assert timeout == 180
            return '{"ready": {"qt": "test"}}\n{"result": {}}\n', None

    monkeypatch.setattr(subprocess, "Popen", Process)
    for _ in range(2):
        assert cold_trial(tmp_path, tmp_path, tmp_path / "db", tmp_path / "config", tmp_path, 500,
                          "plo4_river") == ({"qt": "test"}, {"result": {}})
    assert profiles[0] != profiles[1]
    assert all(not Path(profile).exists() for profile in profiles)


def test_cold_series_alternates_and_keeps_failed_rows(tmp_path, monkeypatch):
    import sqlite3

    from tools import benchmark_study_explorer as bench

    source = tmp_path / "source.db3"
    with sqlite3.connect(source) as db:
        db.execute("create table sample (id integer)")
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setattr(bench, "git", lambda root, *args: "" if "status" in args else "sha")
    calls = []

    def trial(root, _folder, _source, _config, _work, _size, scenario):
        calls.append((root.name, scenario))
        if len(calls) == 1:
            raise ValueError("bad worker")
        return {}, {"result": {}}

    monkeypatch.setattr(bench, "cold_trial", trial)
    metadata, rows = {}, []
    bench.cold_series({"A": str(tmp_path / "A"), "B": str(tmp_path / "B")}, source,
                      tmp_path / "config", work, 500, 2, metadata, rows)
    assert len(rows) == len(bench.SCENARIOS) * 2 * 2
    assert [r["version"] for r in rows[:2]] == ["A", "B"]
    assert [r["version"] for r in rows[len(bench.SCENARIOS) * 2:][:2]] == ["B", "A"]
    assert "bad worker" in rows[0]["error"]
    assert len((work / "raw.jsonl").read_text().splitlines()) == len(rows)


@pytest.mark.parametrize("value", [None, True, -1, 1.0, "2", [], {}])
def test_identity_counts_are_strict(value):
    result = observation()
    result["identities"]["hero"]["count"] = value
    assert not valid_observation(result)


@pytest.mark.parametrize("value", [None, True, "", "A" * 64, "g" * 64, "a" * 63, 42])
def test_identity_hashes_are_strict(value):
    result = observation()
    result["identities"]["hero"]["sha256"] = value
    assert not valid_observation(result)


@pytest.mark.parametrize("value", [None, [], {}, {"identities": None}, {"samples": []}])
def test_malformed_observations_are_rejected(value):
    assert not valid_observation(value)


def test_empty_population_is_rejected():
    result = observation()
    for side in ("hero", "field"):
        result["identities"][side]["count"] = 0
        result["samples"][side] = {"opportunities": 0, "actions": 0}
    assert not valid_observation(result)


def test_worker_timeout_kills_and_reaps():
    import threading
    from types import SimpleNamespace

    from tools.benchmark_study_explorer import read_worker_line

    released = threading.Event()
    calls = []

    class Output:
        def readline(self):
            released.wait(2)
            return ""

    process = SimpleNamespace(stdout=Output(), kill=lambda: (calls.append("kill"), released.set()),
                              wait=lambda: calls.append("wait"))
    with pytest.raises(TimeoutError):
        read_worker_line(process, timeout=0.01)
    assert calls == ["kill", "wait"]


def test_worker_rejects_empty_response():
    from types import SimpleNamespace

    from tools.benchmark_study_explorer import read_worker_line

    with pytest.raises(ValueError, match="no response"):
        read_worker_line(SimpleNamespace(stdout=SimpleNamespace(readline=lambda: "")))


@pytest.mark.parametrize("output,code", [('{"ready":{}}\n', 0), ('{"ready":{}}\n{', 0), ("", 1)])
def test_cold_worker_failure_is_reported(tmp_path, monkeypatch, output, code):
    import subprocess

    from tools.benchmark_study_explorer import cold_trial

    (tmp_path / "fpdb_3_legacy").mkdir()
    (tmp_path / "fpdb_3_legacy" / "GuiStudyExplorer.py").touch()

    class Process:
        returncode = code

        def __init__(self, _args, **kwargs):
            assert kwargs["cwd"] == tmp_path
            assert isinstance(_args, list)
            assert not kwargs.get("shell", False)

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def communicate(self, *_args, **_kwargs):
            return output, None

    monkeypatch.setattr(subprocess, "Popen", Process)
    with pytest.raises((ValueError, subprocess.CalledProcessError)):
        cold_trial(tmp_path, tmp_path, tmp_path / "db", tmp_path / "config", tmp_path, 0, "plo4_river")
