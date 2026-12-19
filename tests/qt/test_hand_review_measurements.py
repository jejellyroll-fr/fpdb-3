"""Real-viewer hard gates for the Hand Review certification harness (#976)."""

from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication

from tools.hand_review_certification.fixture import build_fixture, sha256_file
from tools.hand_review_certification.harness import no_dialogs, no_empty_state
from tools.hand_review_certification.measure import run_edits, run_full_loads
from tools.hand_review_certification.operations import (
    FILTER_SPECS,
    Runner,
    ViewerSession,
    metadata_call,
    refresh_edit,
    set_filter,
)
from tools.hand_review_certification.report import result_key

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]
REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def fixture_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out_dir = tmp_path_factory.mktemp("hand-review-qt-fixture")
    build_fixture(REPO, out_dir, cash_hands=60, tournament_hands=10, seed=976)
    return out_dir


@pytest.fixture
def runner(fixture_dir: Path, tmp_path: Path) -> Iterator[Runner]:
    measured = Runner(REPO, fixture_dir / "fixture.sqlite3", tmp_path / "artifacts", "test", 1)
    yield measured
    shutil.rmtree(measured.work_root, ignore_errors=True)


@pytest.fixture
def session(runner: Runner) -> Iterator[ViewerSession]:
    opened = runner.session("cash", 5)
    with no_dialogs(opened.module), no_empty_state(opened.module):
        yield opened
    opened.close(runner.app)


def test_painting_is_query_free_and_metadata_is_bounded(session: ViewerSession) -> None:
    viewer = session.viewer
    ids = [int(hand_id) for hand_id in viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())][:10]
    viewer.reload_hands(ids)
    session.recorder.reset()
    with session.recorder.scope("paint"):
        viewer.annotation_column.repaint_page()
        viewer.view.repaint()
        QApplication.processEvents()
    assert not session.recorder.statements

    counts = []
    all_ids = [int(hand_id) for hand_id in viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())]
    assert all_ids
    for page_size in (1, 5, 10):
        viewer.page_size = page_size
        for page in (0, 1):
            page_ids = all_ids[page * page_size : (page + 1) * page_size]
            session.recorder.reset()
            assert metadata_call(session, page_ids)
            statements = session.recorder.statements
            counts.append(len(statements))
            assert 1 <= len(statements) <= 2
            assert all(statement.phase == "metadata" for statement in statements)
            assert len({statement.label for statement in statements}) == len(statements)
    # Pages without a bookmark need only the first read; pages with bookmarks need
    # the tag read too. Neither case may grow with the number of rows or the page.
    assert 2 in counts
    assert max(counts) == 2


def test_tournament_painting_is_also_query_free(runner: Runner) -> None:
    session = runner.session("tournament", 5)
    try:
        with no_dialogs(session.module), no_empty_state(session.module):
            ids = [
                int(hand_id)
                for hand_id in session.viewer.get_hand_ids_from_date_range(*session.viewer.filters.getDates())
            ][:5]
            session.viewer.reload_hands(ids)
            session.recorder.reset()
            with session.recorder.scope("paint"):
                session.viewer.annotation_column.repaint_page()
                session.viewer.view.repaint()
                runner.app.processEvents()
        assert not session.recorder.statements
    finally:
        session.close(runner.app)


def test_load_matrix_never_repeats_a_workload_cell(fixture_dir: Path, tmp_path: Path) -> None:
    for kind in ("cash", "tournament"):
        measured = Runner(REPO, fixture_dir / "fixture.sqlite3", tmp_path / kind, f"matrix-{kind}", 1)
        try:
            run_full_loads(measured, kind, [100])
            keys = [result_key(result) for result in measured.results]
            assert len(keys) == len(set(keys)), f"{kind} measured one workload cell twice"
        finally:
            shutil.rmtree(measured.work_root, ignore_errors=True)


def test_delete_repeats_start_with_the_same_assignment_population(
    fixture_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

    original_delete = HandBookmarkRepository.delete_tag
    populations: list[int] = []

    def checked_delete(repo: Any, name: str) -> bool:
        if name == "follow up":
            cursor = repo.db.get_cursor()
            row = cursor.execute(
                "SELECT COUNT(*) FROM HandBookmarkTags bt JOIN HandTags t ON t.id = bt.tagId WHERE t.name = ?",
                (name,),
            ).fetchone()
            populations.append(int(row[0]))
        return original_delete(repo, name)

    monkeypatch.setattr(HandBookmarkRepository, "delete_tag", checked_delete)
    measured = Runner(REPO, fixture_dir / "fixture.sqlite3", tmp_path / "delete-population", "delete-test", 3)
    try:
        run_edits(measured)
    finally:
        shutil.rmtree(measured.work_root, ignore_errors=True)

    assert len(populations) == 3
    assert populations[0] > 1
    assert len(set(populations)) == 1, populations


def test_recorder_detects_a_hand_that_did_not_render(
    runner: Runner, session: ViewerSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer = session.viewer
    ids = [int(hand_id) for hand_id in viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())][:5]
    viewer.reload_hands(ids)

    def render() -> dict[str, Any]:
        viewer.render_page(0)
        return {"ids": ids, "page_ids": ids}

    def record(repeat: int) -> dict[str, Any]:
        return runner.record(
            session,
            "cash_cached_page",
            render,
            repeat=repeat,
            spec=FILTER_SPECS[0],
            connection="warm",
            cache="primed",
            page_size=5,
            page="first",
        )

    assert record(0)["rendered_ids_match"] is True
    original_add = viewer.addHandRow

    def skip_second(hand_id: Any, hand: Any) -> Any:
        if int(hand_id) == ids[1]:
            return None
        return original_add(hand_id, hand)

    monkeypatch.setattr(viewer, "addHandRow", skip_second)
    assert record(1)["rendered_ids_match"] is False


def test_an_edit_session_never_modifies_the_source_fixture(runner: Runner, fixture_dir: Path) -> None:
    source = fixture_dir / "fixture.sqlite3"
    before = sha256_file(source)
    session = runner.session("cash", 1)
    try:
        from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

        with no_dialogs(session.module), no_empty_state(session.module):
            session.viewer.reload_hands([1])
            HandBookmarkRepository(session.database).mark(1)
            refresh_edit(session, 1)
        assert session.clone_method
    finally:
        session.close(runner.app)
    assert sha256_file(source) == before


def _expected_population(database: Path, spec: dict[str, Any]) -> set[int]:
    connection = sqlite3.connect(database)
    try:
        cash = {int(row[0]) for row in connection.execute("SELECT id FROM Hands WHERE tourneyId IS NULL")}
        bookmarks = {
            int(hand_id): str(status)
            for hand_id, status in connection.execute("SELECT handId, reviewStatus FROM HandBookmarks")
        }
        links: dict[int, set[int]] = {}
        for hand_id, tag_id in connection.execute(
            "SELECT b.handId, bt.tagId FROM HandBookmarkTags bt JOIN HandBookmarks b ON b.id = bt.bookmarkId"
        ):
            links.setdefault(int(hand_id), set()).add(int(tag_id))
    finally:
        connection.close()
    expected = set(cash)
    if spec["state"] == "favorites":
        expected &= set(bookmarks)
    elif spec["state"] == "to_review":
        expected &= {hand_id for hand_id, status in bookmarks.items() if status == "unreviewed"}
    elif spec["state"] == "reviewed":
        expected &= {hand_id for hand_id, status in bookmarks.items() if status == "reviewed"}
    wanted = set(spec["tags"])
    if wanted:
        if spec["mode"] == "all":
            expected &= {hand_id for hand_id in expected if wanted <= links.get(hand_id, set())}
        else:
            expected &= {hand_id for hand_id in expected if wanted & links.get(hand_id, set())}
    return expected


def test_filter_ids_match_an_independent_relational_calculation(
    session: ViewerSession,
    fixture_dir: Path,
) -> None:
    viewer = session.viewer
    for spec in FILTER_SPECS:
        set_filter(viewer, spec)
        actual = [int(hand_id) for hand_id in viewer.get_hand_ids_from_date_range(*viewer.filters.getDates())]
        expected = _expected_population(fixture_dir / "fixture.sqlite3", spec)
        assert len(actual) == len(set(actual)), f"{spec['name']} duplicated a hand"
        assert set(actual) == expected, spec["name"]
