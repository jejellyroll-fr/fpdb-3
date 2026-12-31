"""The database-integration job in ci.yml runs every live-database test there is.

A test gated on ``FPDB_TEST_DATABASES`` is skipped wherever that variable is not
set, which is everywhere but in that job, and the job names its files one by one.
A file left out of the list, or narrowed to some of its tests, is therefore
skipped on all three systems without anything turning red: five files, twelve
tests, had gone unrun that way.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
GATE = re.compile(r"FPDB_TEST_DATABASES|\b_enabled_backends\b|\brequire_hh1619_disposable_backend\b|\bfx_config\b")
BOTH_BACKENDS = "          FPDB_TEST_DATABASES: postgresql,mysql\n"

#: The one file run in part: this test is all it has that needs a server.
REPLAY_FILE = "tests/test_replay_context.py"
REPLAY_NODE = f"{REPLAY_FILE}::test_stored_hand_gives_the_parsed_hand_context"
#: What pytest may be given besides files. -k, -m and --deselect would narrow the selection.
PLAIN_OPTIONS = {"-q", "-s", "-rs", "-p", "no:pytest-qt"}
SQL_CERTIFICATION_STEP = "name: Verify atomic admission on disposable SQL servers"
SQL_CERTIFICATION_ENV = (
    "          FPDB_W2_SQL_CONFIG: ${{ runner.temp }}/admission-sql.json\n",
    '          FPDB_REQUIRE_REPAIR_SQL: "1"\n',
)


def _job() -> str:
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    start = workflow.index("\n  database-integration:\n")
    return workflow[start : workflow.index("\n  release:\n", start)]


def _gated_test_files() -> set[str]:
    return {
        path.relative_to(ROOT).as_posix()
        for path in (ROOT / "tests").rglob("test_*.py")
        if path != Path(__file__).resolve() and GATE.search(path.read_text(encoding="utf-8"))
    }


def _sql_certification_problems(settings: str, arguments: str) -> list[str]:
    problems = []
    if not all(setting in settings for setting in SQL_CERTIFICATION_ENV):
        problems.append(f"{SQL_CERTIFICATION_STEP}: does not require the disposable SQL configuration")
    if "tests/test_atomic_admission_backends_2166.py" not in arguments.split():
        problems.append(f"{SQL_CERTIFICATION_STEP}: does not run the atomic admission certification")
    return problems


def _problems(job: str, gated: set[str]) -> list[str]:
    """What keeps the job from running every live test of the gated files on both backends."""
    problems = []
    selected: set[str] = set()
    for step in re.split(r"^      - ", job, flags=re.MULTILINE):
        lines = [line for line in step.splitlines(keepends=True) if not line.lstrip().startswith("#")]
        settings, command, arguments = "".join(lines).partition("python -m pytest")
        if not command:
            continue
        name = settings.splitlines()[0]
        if name == SQL_CERTIFICATION_STEP:
            problems.extend(_sql_certification_problems(settings, arguments))
        elif BOTH_BACKENDS not in settings:
            problems.append(f"{name}: does not ask for both backends")
        for argument in arguments.split():
            if argument.startswith("tests/"):
                selected.add(argument)
            elif argument not in PLAIN_OPTIONS:
                problems.append(f"{name}: {argument} may narrow the selection")
    for path in sorted(gated):
        if path not in selected and not (path == REPLAY_FILE and REPLAY_NODE in selected):
            problems.append(f"{path}: not run whole")
    return problems


def test_every_live_database_test_runs_in_the_job_on_both_backends() -> None:
    gated = _gated_test_files()

    assert {"tests/test_database_backend_integration.py", REPLAY_FILE} <= gated, "the gate pattern misses files"
    assert not _problems(_job(), gated)


def test_the_replay_file_has_one_live_test() -> None:
    """What makes running that single test enough."""
    source = (ROOT / REPLAY_FILE).read_text(encoding="utf-8")
    tests = re.split(r"^def ", source, flags=re.MULTILINE)

    assert [test.partition("(")[0] for test in tests if GATE.search(test)] == [REPLAY_NODE.partition("::")[2]]


SYNC_FILE = "tests/test_local_first_sync.py"


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        pytest.param(f"          {SYNC_FILE}\n", "", f"{SYNC_FILE}: not run whole", id="file removed"),
        pytest.param(
            f"{SYNC_FILE}\n",
            f"{SYNC_FILE}::test_server_column_quotes_rank_only_on_mysql\n",
            f"{SYNC_FILE}: not run whole",
            id="narrowed to a test that needs no server",
        ),
        pytest.param(
            f"          {SYNC_FILE}\n", f"          # {SYNC_FILE}\n", f"{SYNC_FILE}: not run whole", id="comment"
        ),
        pytest.param(
            REPLAY_NODE, f"{REPLAY_FILE}::test_prefix_invariance", f"{REPLAY_FILE}: not run whole", id="replay"
        ),
        pytest.param(f"{SYNC_FILE}\n", f"{SYNC_FILE}\n          -k quotes\n", "-k may narrow", id="keyword"),
    ],
)
def test_a_partial_selection_is_refused(old: str, new: str, problem: str) -> None:
    job = _job()
    assert job.count(old) == 1

    assert problem in "\n".join(_problems(job.replace(old, new), _gated_test_files()))


@pytest.mark.parametrize("step", range(_job().count(BOTH_BACKENDS)))
@pytest.mark.parametrize("setting", ["", "          FPDB_TEST_DATABASES: postgresql\n"], ids=["missing", "one backend"])
def test_a_step_without_both_backends_is_refused(step: int, setting: str) -> None:
    parts = _job().split(BOTH_BACKENDS)
    assert len(parts) >= 4
    seams = [BOTH_BACKENDS] * (len(parts) - 1)
    seams[step] = setting

    problems = _problems(
        "".join(part + seam for part, seam in zip(parts, seams, strict=False)) + parts[-1], _gated_test_files()
    )
    assert len(problems) == 1 and "both backends" in problems[0]


@pytest.mark.parametrize("setting", SQL_CERTIFICATION_ENV)
def test_atomic_certification_requires_its_disposable_configuration(setting: str) -> None:
    job = _job()
    assert job.count(setting) == 1
    problems = _problems(job.replace(setting, ""), _gated_test_files())
    assert any("does not require the disposable SQL configuration" in problem for problem in problems)
