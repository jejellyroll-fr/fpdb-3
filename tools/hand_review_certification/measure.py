"""Workload matrix for the Hand Review certification measurements (#976)."""

# Runner.record invokes each nested operation synchronously in the same loop
# iteration, before any closed-over workload variable can change.
# pylint: disable=cell-var-from-loop

from __future__ import annotations

from pathlib import Path
from typing import Any

from tools.hand_review_certification.operations import (
    FILTER_SPECS,
    Runner,
    ViewerSession,
    metadata_call,
    refresh_edit,
    set_filter,
)


def _page_count(ids: list[int], page_size: int) -> int:
    return max(1, (len(ids) + page_size - 1) // page_size)


def _page_index(ids: list[int], page_size: int, position: str) -> int:
    last = _page_count(ids, page_size) - 1
    return {"first": 0, "middle": last // 2, "last": last}[position]


def _page_ids(ids: list[int], page_size: int, position: str) -> tuple[int, list[int]]:
    page = _page_index(ids, page_size, position)
    return page, ids[page * page_size : (page + 1) * page_size]


def _specs_for(session: ViewerSession) -> tuple[dict[str, Any], ...]:
    if session.kind == "cash" or getattr(session.viewer, "review_filter", None) is not None:
        return FILTER_SPECS
    return FILTER_SPECS[:1]


def run_population_metadata(runner: Runner, kind: str, page_sizes: list[int]) -> None:
    """Measure population plus metadata without paying for hand construction."""
    probe = runner.session(kind)
    specs = _specs_for(probe)
    probe.close(runner.app)
    for spec in specs:
        session = runner.session(kind)
        try:
            for page_size in page_sizes:
                positions = ("first", "middle", "last") if spec["name"] == "all" else ("first",)
                for position in positions:
                    for repeat in range(runner.repeats):
                        set_filter(session.viewer, spec)

                        def operation() -> dict[str, Any]:
                            ids = [
                                int(hand_id)
                                for hand_id in session.viewer.get_hand_ids_from_date_range(
                                    *session.viewer.filters.getDates()
                                )
                            ]
                            page, page_ids = _page_ids(ids, page_size, position)
                            supported = metadata_call(session, page_ids)
                            return {
                                "ids": ids,
                                "page_ids": page_ids,
                                "page_index": page,
                                "metadata_supported": supported,
                            }

                        runner.record(
                            session,
                            f"{kind}_population_metadata",
                            operation,
                            repeat=repeat,
                            spec=spec,
                            connection="warm",
                            cache="not_applicable",
                            page_size=page_size,
                            page=position,
                        )
        finally:
            session.close(runner.app)


def _load_operation(session: ViewerSession) -> dict[str, Any]:
    session.viewer.loadHands(None)
    ids = [int(hand_id) for hand_id in getattr(session.viewer, "all_handids", [])]
    if not ids:
        ids = [int(hand_id) for hand_id in session.viewer.displayed_hand_ids()]
    page_size = int(getattr(session.viewer, "page_size", len(ids)))
    return {"ids": ids, "page_ids": ids[:page_size]}


def run_full_loads(  # pylint: disable=too-many-nested-blocks  # cold/warm session ownership stays explicit
    runner: Runner, kind: str, page_sizes: list[int]
) -> None:
    """Measure real loadHands for cash and explicitly capped tournament reloads."""
    if kind == "tournament":
        run_tournament_reloads(runner, page_sizes)
        return
    # The page matrix below owns the unfiltered all-hands cells exactly once.
    for spec in FILTER_SPECS[1:]:
        session = runner.session("cash", 100)
        try:
            for repeat in range(runner.repeats):
                set_filter(session.viewer, spec)
                runner.record(
                    session,
                    "cash_full_load",
                    lambda: _load_operation(session),
                    repeat=repeat,
                    spec=spec,
                    connection="warm",
                    cache="fresh",
                    page_size=100,
                    page="first",
                )
        finally:
            session.close(runner.app)
    all_hands = FILTER_SPECS[0]
    for page_size in page_sizes:
        for connection in ("cold", "warm"):
            warm_session = runner.session("cash", page_size) if connection == "warm" else None
            try:
                for repeat in range(runner.repeats):
                    session = warm_session or runner.session("cash", page_size)
                    try:
                        set_filter(session.viewer, all_hands)
                        runner.record(
                            session,
                            "cash_full_load",
                            lambda: _load_operation(session),
                            repeat=repeat,
                            spec=all_hands,
                            connection=connection,
                            cache="fresh",
                            page_size=page_size,
                            page="first",
                        )
                    finally:
                        if warm_session is None:
                            session.close(runner.app)
            finally:
                if warm_session is not None:
                    warm_session.close(runner.app)


def run_tournament_reloads(runner: Runner, page_sizes: list[int]) -> None:
    """Measure the actual whole-supplied-population tournament reload path."""
    runner.notes.append(
        "GuiTourHandViewer has no paging API; tournament reloads are capped by the harness and are not page measurements.",
    )
    probe = runner.session("tournament")
    specs = _specs_for(probe)
    probe.close(runner.app)
    # The capped page-size matrix below owns the unfiltered all-hands cells.
    for spec in specs[1:]:
        session = runner.session("tournament")
        try:
            set_filter(session.viewer, spec)
            ids = [
                int(hand_id)
                for hand_id in session.viewer.get_hand_ids_from_date_range(*session.viewer.filters.getDates())
            ]
            for repeat in range(runner.repeats):
                capped = ids[:100]

                def operation() -> dict[str, Any]:
                    render_ok = session.viewer.reload_hands(capped)
                    return {"ids": ids, "page_ids": capped, "paging_available": False, "render_ok": render_ok}

                runner.record(
                    session,
                    "tournament_capped_reload",
                    operation,
                    repeat=repeat,
                    spec=spec,
                    connection="warm",
                    cache="fresh",
                    page_size=100,
                    page="cap",
                )
        finally:
            session.close(runner.app)
    all_hands = FILTER_SPECS[0]
    for page_size in page_sizes:
        connections = ("cold", "warm") if page_size == 100 else ("warm",)
        for connection in connections:
            warm_session = runner.session("tournament") if connection == "warm" else None
            try:
                for repeat in range(runner.repeats):
                    session = warm_session or runner.session("tournament")
                    try:
                        set_filter(session.viewer, all_hands)
                        ids = [
                            int(hand_id)
                            for hand_id in session.viewer.get_hand_ids_from_date_range(
                                *session.viewer.filters.getDates()
                            )
                        ]
                        capped = ids[:page_size]

                        def capped_operation() -> dict[str, Any]:
                            render_ok = session.viewer.reload_hands(capped)
                            return {"ids": ids, "page_ids": capped, "paging_available": False, "render_ok": render_ok}

                        runner.record(
                            session,
                            "tournament_capped_reload",
                            capped_operation,
                            repeat=repeat,
                            spec=all_hands,
                            connection=connection,
                            cache="fresh",
                            page_size=page_size,
                            page="cap",
                        )
                    finally:
                        if warm_session is None:
                            session.close(runner.app)
            finally:
                if warm_session is not None:
                    warm_session.close(runner.app)


def run_cached_pages(runner: Runner, page_sizes: list[int]) -> None:
    """Measure first/middle/last cash pages after their hands are cached."""
    spec = FILTER_SPECS[0]
    for page_size in page_sizes:
        session = runner.session("cash", page_size)
        try:
            set_filter(session.viewer, spec)
            ids = [
                int(hand_id)
                for hand_id in session.viewer.get_hand_ids_from_date_range(*session.viewer.filters.getDates())
            ]
            session.viewer.reload_hands(ids)
            for position in ("first", "middle", "last"):
                page, page_ids = _page_ids(ids, page_size, position)
                session.viewer.render_page(page)
                for repeat in range(runner.repeats):

                    def operation() -> dict[str, Any]:
                        render_ok = session.viewer.render_page(page)
                        return {"ids": ids, "page_ids": page_ids, "page_index": page, "render_ok": render_ok}

                    runner.record(
                        session,
                        "cash_cached_page",
                        operation,
                        repeat=repeat,
                        spec=spec,
                        connection="warm",
                        cache="primed",
                        page_size=page_size,
                        page=position,
                    )
        finally:
            session.close(runner.app)


def _render_operation(session: ViewerSession, ids: list[int]) -> dict[str, Any]:
    render_ok = session.viewer.render_page(0)
    return {"ids": ids, "page_ids": ids, "render_ok": render_ok}


def run_exports_and_columns(runner: Runner) -> None:
    """Measure column rendering and default CSV/TSV privacy on a real page."""
    from fpdb_3_legacy.table_export import table_text

    spec = FILTER_SPECS[0]
    session = runner.session("cash", 100)
    try:
        set_filter(session.viewer, spec)
        ids = [
            int(hand_id) for hand_id in session.viewer.get_hand_ids_from_date_range(*session.viewer.filters.getDates())
        ][:100]
        session.viewer.reload_hands(ids)
        states = ("visible", "hidden") if hasattr(session.viewer, "annotation_column") else ("legacy",)
        for state in states:
            if state != "legacy":
                session.viewer._set_column_visible("Annotations", state == "visible")  # pylint: disable=protected-access
            for repeat in range(runner.repeats):
                runner.record(
                    session,
                    f"column_{state}",
                    lambda: _render_operation(session, ids),
                    repeat=repeat,
                    spec=spec,
                    connection="warm",
                    cache="primed",
                    page_size=100,
                    page="first",
                )
            for name, delimiter in (("csv", ","), ("tsv", "\t")):
                for repeat in range(runner.repeats):

                    def operation() -> dict[str, Any]:
                        text = table_text(
                            session.viewer.view, whole_table=True, include_headers=True, delimiter=delimiter
                        )
                        return {"ids": ids, "page_ids": ids, "text": text, "delimiter": name}

                    runner.record(
                        session,
                        f"export_{name}_{state}",
                        operation,
                        repeat=repeat,
                        spec=spec,
                        connection="warm",
                        cache="primed",
                        page_size=100,
                        page="first",
                    )
    finally:
        session.close(runner.app)


def _apply_edit(name: str, session: ViewerSession, repo: Any, hand_id: int, state: dict[str, bool]) -> None:
    """Apply one alternating edit so repeated samples do not drift in setup."""
    if name == "favorite":
        if state["value"]:
            repo.unmark(hand_id)
        else:
            repo.mark(hand_id)
        refresh_edit(session, hand_id)
    elif name == "note":
        repo.set_note(hand_id, "private synthetic edit" if not state["value"] else "")
        refresh_edit(session, hand_id)
    elif name == "review":
        repo.set_review_status(hand_id, "reviewed" if not state["value"] else "unreviewed")
        refresh_edit(session, hand_id)
    elif name == "tag":
        if state["value"]:
            repo.unassign_tag(hand_id, "review")
        else:
            repo.assign_tag(hand_id, "review")
        refresh_edit(session, hand_id)
    elif name == "rename":
        old, new = ("review", "review renamed") if not state["value"] else ("review renamed", "review")
        repo.rename_tag(old, new)
        session.viewer._reload_page_annotations()  # pylint: disable=protected-access
    else:
        raise ValueError(f"Unknown alternating edit: {name}")
    state["value"] = not state["value"]


def run_delete_edits(runner: Runner) -> None:
    """Delete the same original assignment population from a fresh clone each time."""
    from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

    spec = FILTER_SPECS[0]
    hand_id = 5
    for repeat in range(runner.repeats):
        session = runner.session("cash", 1)
        try:
            repo = HandBookmarkRepository(session.database)
            repo.mark(hand_id)
            repo.assign_tag(hand_id, "review")
            repo.assign_tag(hand_id, "follow up")
            session.viewer.reload_hands([hand_id])

            def operation() -> dict[str, Any]:
                with session.recorder.scope("edit"):
                    repo.delete_tag("follow up")
                    session.viewer._reload_page_annotations()  # pylint: disable=protected-access
                return {"ids": [hand_id], "page_ids": [hand_id], "edit": "delete"}

            runner.record(
                session,
                "edit_delete",
                operation,
                repeat=repeat,
                spec=spec,
                connection="warm",
                cache="primed",
                page_size=1,
                page="first",
            )
        finally:
            session.close(runner.app)


def run_edits(runner: Runner) -> None:
    """Measure repository edits plus the revision's own visible-row refresh."""
    from fpdb_3_legacy.hand_bookmarks import HandBookmarkRepository

    probe = runner.session("cash", 1)
    extended = hasattr(probe.viewer, "annotation_column")
    probe.close(runner.app)
    names = ("favorite", "note", "review", "tag", "rename") if extended else ("favorite",)
    spec = FILTER_SPECS[0]
    for name in names:
        session = runner.session("cash", 1)
        try:
            repo = HandBookmarkRepository(session.database)
            hand_id = 1 if name == "favorite" else 5
            if name != "favorite":
                repo.mark(hand_id)
                repo.assign_tag(hand_id, "review")
                repo.assign_tag(hand_id, "follow up")
            session.viewer.reload_hands([hand_id])
            state = {"value": name == "tag"}
            for repeat in range(runner.repeats):

                def operation() -> dict[str, Any]:
                    with session.recorder.scope("edit"):
                        _apply_edit(name, session, repo, hand_id, state)
                    return {"ids": [hand_id], "page_ids": [hand_id], "edit": name}

                runner.record(
                    session,
                    f"edit_{name}",
                    operation,
                    repeat=repeat,
                    spec=spec,
                    connection="warm",
                    cache="primed",
                    page_size=1,
                    page="first",
                )
        finally:
            session.close(runner.app)
    if extended:
        run_delete_edits(runner)


SUITES = frozenset({"full", "core", "cash_population", "cash_loads", "cash_pages", "tournament"})


def measure_revision(
    repo: Path,
    fixture: Path,
    out_dir: Path,
    label: str,
    *,
    repeats: int = 20,
    page_sizes: list[int] | None = None,
    suite: str = "full",
) -> Runner:
    """Run the complete matrix, the parent core, or one restart-safe section.

    Sections keep all repeats of a workload in one process. Splitting by repeat
    count instead would reset warm connections and alternating edit state at every
    chunk boundary, making the combined samples describe a different workload.
    """
    if suite not in SUITES:
        raise ValueError(f"Unknown measurement suite: {suite}")
    sizes = page_sizes or [100, 500, 1000]
    runner = Runner(repo, fixture, out_dir, label, repeats)
    runner.suite = suite
    runner.page_sizes = sizes
    if suite in {"full", "core", "cash_population"}:
        run_population_metadata(runner, "cash", sizes)
    if suite in {"full", "core", "cash_loads"}:
        run_full_loads(runner, "cash", sizes)
    if suite in {"full", "cash_pages"}:
        run_cached_pages(runner, sizes)
        run_exports_and_columns(runner)
        run_edits(runner)
    if suite in {"full", "core", "tournament"}:
        run_population_metadata(runner, "tournament", sizes)
        run_full_loads(runner, "tournament", sizes)
    return runner
