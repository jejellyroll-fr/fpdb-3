"""Bounded Draw Research analysis with request-scoped, immutable detail snapshots."""

from __future__ import annotations

import hashlib
import json
import pickle
import sqlite3
import sys
import tempfile
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .analytics_query import Query, _backend_name, _placeholder, compile_decision_ids, for_database
from .draw_advantage import estimate_draw_rate
from .research_draw_advantage import (
    _DRAW_EVIDENCE_FILTERS,
    DRAW_GAME_CATEGORIES,
    DRAW_METRICS,
    DrawAdvantageResearchReport,
    DrawResearchRate,
    _default_hand_loader,
    _LoadedHands,
    analyze_draw_advantage_hands,
)


def _selection_pages(db: Any, filters: Mapping[str, Any], size: int) -> Iterator[dict[int, set[tuple[str, int]]]]:
    """Page by database hand key, then read all selected actions for those hands."""
    action_filters = {k: v for k, v in filters.items() if k not in _DRAW_EVIDENCE_FILTERS}
    marker = _placeholder(db)
    compiled = for_database(db, compile_decision_ids(
        Query(metric="opportunities", filters=action_filters), marker, _backend_name(db)
    ))
    last = -1
    while True:
        cursor = db.get_cursor()
        try:
            cursor.execute(
                f"SELECT DISTINCT handId FROM ({compiled.sql}) selected WHERE handId > {marker} "
                f"ORDER BY handId LIMIT {marker}",  # nosec B608 - compiled SQL and bound values
                (*compiled.params, last, size),
            )
            ids = [int(row[0]) for row in cursor.fetchall()]
            if not ids:
                return
            cursor.execute(
                f"SELECT handId, playerName, actionNo FROM ({compiled.sql}) selected "
                f"WHERE handId > {marker} AND handId <= {marker} ORDER BY handId, playerName, actionNo",
                (*compiled.params, last, ids[-1]),  # nosec B608 - bound hand keys
            )
            selected: dict[int, set[tuple[str, int]]] = {hid: set() for hid in ids}
            for hid, player, action in cursor.fetchall():
                key = (str(player), int(action))
                if int(hid) not in selected:
                    raise ValueError("Draw Research selection changed during paging; restart the study")
                if key in selected[int(hid)]:
                    raise ValueError("duplicate selected decision identity")
                selected[int(hid)].add(key)
            if any(not actions for actions in selected.values()):
                raise ValueError("Draw Research selection changed during paging; restart the study")
        finally:
            cursor.close()
        yield selected
        last = ids[-1]


@dataclass(frozen=True)
class DrawPageCursor:
    snapshot: str
    kind: str
    offset: int
    selection: str = ""
    after: tuple[str, str, int, int, int] | None = None


@dataclass(frozen=True)
class DrawDetailPage:
    rows: tuple[dict[str, Any], ...]
    next_cursor: DrawPageCursor | None


class DrawResearchSnapshot:
    """A snapshot remains readable until its context exits, even if source data changes."""

    def __init__(self, path: Path, filters: Mapping[str, Any], min_sample: int):
        self.path = path
        self.filters = deepcopy(dict(filters))
        self.min_sample = max(1, min_sample)
        self.connection = sqlite3.connect(path, check_same_thread=False)
        # A regular sequence column lets SQLite seek through the entire
        # composite index, including ties. An INTEGER PRIMARY KEY is a rowid
        # alias and SQLite may omit it from the row-value range search.
        self.connection.execute(
            "CREATE TABLE details (seq INTEGER NOT NULL, kind TEXT, variant TEXT, version TEXT, "
            "draw INTEGER, position INTEGER, metric TEXT, state TEXT, numerator INTEGER, player TEXT, "
            "filter_variant TEXT, filter_version TEXT, filter_draw INTEGER, filter_position INTEGER, "
            "sort_position INTEGER NOT NULL, payload BLOB)"
        )
        self.connection.execute("CREATE INDEX detail_order ON details(kind, variant, version, draw, sort_position, seq)")
        self._sequence = 0
        self.identity = uuid.uuid4().hex
        self.source_revision: str | None = None
        self.digest = hashlib.sha256(json.dumps(self.filters, sort_keys=True, default=str).encode())
        self.instrumentation = {
            "peak_buffered_hands": 0, "peak_hand_decisions": 0, "peak_hand_detail_rows": 0,
            "peak_rss_bytes": None, "spool_bytes": 0,
        }
        self._rates: dict[tuple[Any, ...], Counter[str]] = {}
        self._matrices: dict[tuple[Any, ...], dict[str, Any]] = {}
        self._opening_rates: dict[tuple[Any, ...], dict[str, Counter[str]]] = {}
        self._opening_exclusions: dict[tuple[Any, ...], Counter[str]] = {}
        self._transitions: dict[tuple[Any, ...], Counter[str]] = {}
        self._breakdown: dict[tuple[Any, ...], Counter[str]] = {}
        self._coverage: Counter[str] = Counter(candidate_hands=0, selected_hands=0, selected_action_ids=0)
        self._excluded: Counter[str] = Counter()
        self._invalid: Counter[str] = Counter()
        self._versions: set[str] = set()
        self._summary: DrawAdvantageResearchReport | None = None

    def _append(self, kind: str, row: Mapping[str, Any], group: tuple[Any, ...] = ("", "", 0, -1)) -> None:
        # Only locally produced values enter this private, temporary database.
        payload = pickle.dumps(dict(row), protocol=5)
        self._sequence += 1
        self.digest.update(kind.encode() + len(payload).to_bytes(8, "big") + payload)
        self.connection.execute(
            "INSERT INTO details(seq, kind, variant, version, draw, position, metric, state, numerator, player, "
            "filter_variant, filter_version, filter_draw, filter_position, sort_position, payload) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (self._sequence, kind, *group, row.get("metric"), row.get("state"), row.get("numerator"), row.get("player_id"),
             row.get("variant", group[0]), row.get("rule_version", group[1]),
             row.get("draw_number", group[2]), row.get("position", group[3]),
             # Match SQLite's ascending NULL-first ordering without nullable
             # components in the keyset comparison.
             group[3] if group[3] is not None else -(2**63), payload),
        )

    def _merge_coverage(self, report: DrawAdvantageResearchReport) -> None:
        coverage = dict(report.coverage)
        self._versions.update(coverage.pop("rule_versions", ()))
        self._excluded.update(coverage.pop("exclusions", {}))
        self._invalid.update(coverage.pop("invalid_exchange_counts", {}))
        for key in ("opening_advantage_known", "opening_advantage_unknown", "opening_advantage_unsupported"):
            coverage.pop(key, None)
        for kind, field in (("coverage_unreconciled", "unreconciled_decisions"),
                            ("transition_errors", "transition_unreconciled_hands")):
            for row in coverage.pop(field, ()):
                self._append(kind, row)
                self._coverage[kind] += 1
        self._coverage.update({k: v for k, v in coverage.items() if isinstance(v, int)})

    def _merge_matrix(self, report: DrawAdvantageResearchReport) -> None:
        for row in report.draw_matrix:
            key = (row["variant"], row["rule_version"], row["draw_number"], row["position"])
            target = self._matrices.setdefault(key, {
                "decision_count": 0, "multiway_counts": Counter(), "pairwise_cell_counts": Counter(),
                "pairwise_cell_count": 0,
            })
            target["decision_count"] += row["decision_count"]
            target["pairwise_cell_count"] += row["pairwise_cell_count"]
            target["multiway_counts"].update(row["multiway_counts"])
            target["pairwise_cell_counts"].update(row["pairwise_cell_counts"])
            rates = self._opening_rates.setdefault(key, {})
            for outcome, counts in row["multiway_opening_rates"].items():
                rates.setdefault(outcome, Counter()).update(
                    {field: counts[field] for field in ("numerator", "denominator", "unknown", "unsupported")}
                )
            self._opening_exclusions.setdefault(key, Counter()).update(row["multiway_opening_exclusions"])
            for cell in row["pairwise_cells"]:
                self._append("pairs", cell, key)
            for decision in row["multiway_opening_decisions"]:
                self._append("multiway_opening", decision, key)

    def _merge(self, report: DrawAdvantageResearchReport) -> None:
        self._merge_coverage(report)
        for rate in report.rates:
            key = (rate.variant, rate.rule_version, rate.draw_number, rate.metric)
            self._rates.setdefault(key, Counter()).update({
                "numerator": rate.numerator, "denominator": rate.denominator,
                "unknown": rate.unknown, "unsupported": rate.unsupported,
            })
        for row in report.decision_ledger:
            self._append("decisions", row, (row["variant"], row["rule_version"], row["draw_number"], -1))
        self._merge_matrix(report)
        for kind, rows in (("transitions", report.transition_ledger), ("transition_details", report.transition_details)):
            for row in rows:
                self._append(kind, row)
        for row in report.transition_rates:
            fields = ("variant", "rule_version", "metric", "draw_number", "facing_kind")
            key = tuple(row[k] for k in fields)
            self._transitions.setdefault(key, Counter()).update({k: v for k, v in row.items() if k not in fields})
        for row in report.transition_breakdown:
            breakdown_fields = ("variant", "rule_version", "draw_number", "facing_kind", "previous_count",
                                "bettor_next_count", "bettor_final_action")
            key = tuple(row[k] for k in breakdown_fields)
            self._breakdown.setdefault(key, Counter()).update({k: v for k, v in row.items() if k not in breakdown_fields})

    def _finish(self) -> None:
        rates = tuple(DrawResearchRate.from_counts(key[0], key[1], key[2], key[3], counts, self.min_sample)
                      for key, counts in sorted(self._rates.items(), key=lambda item: (
                          *item[0][:3], DRAW_METRICS.index(item[0][3])
                      )))
        matrices: list[dict[str, Any]] = []
        for key, counts in sorted(self._matrices.items(), key=lambda item: (
            *item[0][:3], item[0][3] is not None, item[0][3] or 0
        )):
            opening_rates = {}
            for outcome, values in sorted(self._opening_rates.get(key, {}).items()):
                estimate = estimate_draw_rate(values, min_sample=self.min_sample)
                opening_rates[outcome] = {
                    "numerator": estimate.numerator, "denominator": estimate.denominator,
                    "unknown": estimate.unknown, "unsupported": estimate.unsupported,
                    "state": estimate.state, "rate": estimate.rate,
                }
            matrices.append(dict(zip(("variant", "rule_version", "draw_number", "position"), key, strict=True))
                            | counts | {"pairwise_cells": [], "multiway_opening_rates": opening_rates,
                                        "multiway_opening_exclusions": dict(self._opening_exclusions.get(key, {})),
                                        "multiway_opening_decisions": []})
        transitions = tuple(
            dict(zip(("variant", "rule_version", "metric", "draw_number", "facing_kind"), key, strict=True)) | counts
            for key, counts in sorted(self._transitions.items())
        )
        fields = ("variant", "rule_version", "draw_number", "facing_kind", "previous_count", "bettor_next_count",
                  "bettor_final_action")
        breakdown = tuple(dict(zip(fields, key, strict=True)) | counts for key, counts in
                          sorted(self._breakdown.items(), key=lambda item: tuple(str(v) for v in item[0])))
        coverage: dict[str, Any] = dict(self._coverage)
        coverage.pop("coverage_unreconciled", None)
        coverage.pop("transition_errors", None)
        coverage.update({
            "rule_versions": sorted(self._versions), "exclusions": dict(sorted(self._excluded.items())),
            "invalid_exchange_counts": dict(sorted(self._invalid.items())),
        })
        for field in ("coverage_unreconciled", "transition_errors"):
            if self._coverage[field]:
                coverage[field + "_count"] = self._coverage[field]
        for field, attr in (("opening_advantage_known", "denominator"), ("opening_advantage_unknown", "unknown"),
                            ("opening_advantage_unsupported", "unsupported")):
            coverage[field] = sum(getattr(rate, attr) for rate in rates if rate.metric == "bet_draw_advantage")
        self.connection.commit()
        self.digest.update(pickle.dumps((rates, coverage, matrices, transitions, breakdown), protocol=5))
        self.source_revision = self.digest.hexdigest()
        self.identity += ":" + self.source_revision
        self.instrumentation["spool_bytes"] = self.path.stat().st_size
        self.instrumentation["peak_rss_bytes"] = _process_peak_rss()
        self._summary = DrawAdvantageResearchReport(
            self.filters, self.min_sample, rates, coverage, draw_matrix=tuple(matrices),
            transition_rates=transitions, transition_breakdown=breakdown,
        )

    @property
    def summary(self) -> DrawAdvantageResearchReport:
        if self._summary is None:
            raise RuntimeError("snapshot is not ready")
        return self._summary

    def page(
        self, kind: str, size: int = 127, cursor: DrawPageCursor | None = None,
        *, selection: Mapping[str, Any] | None = None,
    ) -> DrawDetailPage:
        """Read a complete page of decisions, pairs, transitions, or transition_details."""
        if kind not in {"decisions", "pairs", "multiway_opening", "transitions", "transition_details",
                        "coverage_unreconciled", "transition_errors"} or size < 1:
            raise ValueError("invalid detail kind or page size")
        columns = {"variant", "rule_version", "draw_number", "position",
                   "metric", "state", "numerator", "player_id"}
        selection = dict(selection or {})
        if not selection.keys() <= columns:
            raise ValueError("unsupported detail selection")
        selection_key = json.dumps(selection, sort_keys=True)
        if cursor and (cursor.snapshot != self.identity or cursor.kind != kind or cursor.offset < 0
                       or cursor.selection != selection_key or cursor.after is None):
            raise ValueError("stale or mismatched Draw Research cursor")
        offset = cursor.offset if cursor else 0
        # A fixed query keeps all selection values bound as parameters. The
        # initial key sorts before every generated detail key.
        after = cursor.after if cursor and cursor.after is not None else ("", "", -(2**63), -(2**63), -(2**63))
        filters = tuple(value for key in ("variant", "rule_version", "draw_number", "position",
                                           "metric", "state", "numerator", "player_id")
                        for value in (int(key in selection), selection.get(key)))
        rows = self.connection.execute(
            """SELECT payload, variant, version, draw, position, sort_position, seq
               FROM details WHERE kind = ?
               AND (variant, version, draw, sort_position, seq) > (?, ?, ?, ?, ?)
               AND (? = 0 OR filter_variant IS ?) AND (? = 0 OR filter_version IS ?)
               AND (? = 0 OR filter_draw IS ?) AND (? = 0 OR filter_position IS ?)
               AND (? = 0 OR metric IS ?) AND (? = 0 OR state IS ?)
               AND (? = 0 OR numerator IS ?) AND (? = 0 OR player IS ?)
               ORDER BY variant, version, draw, sort_position, seq LIMIT ?""",
            (kind, *after, *filters, size + 1),
        ).fetchall()
        more = len(rows) > size
        result = []
        for payload, variant, version, draw, position, _sort_position, _seq in rows[:size]:
            row = pickle.loads(payload)  # nosec B301 - private local spool
            if kind == "pairs":
                row.update(variant=variant, rule_version=version, draw_number=draw, position=position)
            result.append(row)
        next_cursor = None
        if more:
            _, variant, version, draw, _, sort_position, seq = rows[size - 1]
            next_cursor = DrawPageCursor(self.identity, kind, offset + size, selection_key,
                                         (variant, version, draw, sort_position, seq))
        return DrawDetailPage(tuple(result), next_cursor)

    def iter_details(
        self, kind: str, size: int = 127, *, selection: Mapping[str, Any] | None = None,
    ) -> Iterator[dict[str, Any]]:
        # A caller may change its selection while consuming the iterator.
        selection = deepcopy(dict(selection)) if selection is not None else None
        cursor = None
        while True:
            page = self.page(kind, size, cursor, selection=selection)
            yield from page.rows
            if page.next_cursor is None:
                return
            cursor = page.next_cursor

    def export_jsonl(self, kind: str, output: Any, *, selection: Mapping[str, Any] | None = None) -> int:
        """Write every matching row, including rows beyond the current page."""
        count = 0
        for row in self.iter_details(kind, selection=selection):
            output.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            count += 1
        return count

    def materialize(self) -> DrawAdvantageResearchReport:
        """Explicitly collect every detail row for legacy callers and exports."""
        summary = self.summary
        coverage = dict(summary.coverage)
        coverage.pop("coverage_unreconciled_count", None)
        coverage.pop("transition_errors_count", None)
        for kind, field in (("coverage_unreconciled", "unreconciled_decisions"),
                            ("transition_errors", "transition_unreconciled_hands")):
            rows = list(self.iter_details(kind))
            if rows or field == "transition_unreconciled_hands":
                coverage[field] = rows
        cells: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for variant, version, draw, position, payload in self.connection.execute(
            "SELECT variant, version, draw, position, payload FROM details WHERE kind = 'pairs' "
            "ORDER BY variant, version, draw, sort_position, seq"
        ):
            cells.setdefault((variant, version, draw, position), []).append(
                pickle.loads(payload)  # nosec B301 - private local spool
            )
        opening: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for variant, version, draw, position, payload in self.connection.execute(
            "SELECT variant, version, draw, position, payload FROM details WHERE kind = 'multiway_opening' "
            "ORDER BY variant, version, draw, sort_position, seq"
        ):
            opening.setdefault((variant, version, draw, position), []).append(
                pickle.loads(payload)  # nosec B301 - private local spool
            )
        matrices = []
        for row in summary.draw_matrix:
            key = tuple(row[k] for k in ("variant", "rule_version", "draw_number", "position"))
            matrices.append(dict(row) | {"pairwise_cells": cells.get(key, []),
                                        "multiway_opening_decisions": opening.get(key, [])})
        return DrawAdvantageResearchReport(
            summary.filters, summary.min_sample, summary.rates, coverage,
            tuple(self.iter_details("decisions")), tuple(matrices), tuple(self.iter_details("transitions")),
            summary.transition_rates, summary.transition_breakdown, tuple(self.iter_details("transition_details")),
        )


@contextmanager
def _consistent_draw_read(db: Any, *, custom_loader: bool) -> Iterator[Any]:
    """Pin reads during construction without ending a caller's SQLite transaction.

    Server studies use a dedicated worker connection. A custom loader must
    already read from the same connection as its selection.
    """
    from .research_worker_db import WorkerDatabase, worker_database

    backend = _backend_name(db)
    with ExitStack() as stack:
        if backend != "sqlite" and not isinstance(db, WorkerDatabase):
            if custom_loader:
                raise ValueError("A server Draw Research loader requires a dedicated snapshot connection")
            db = stack.enter_context(worker_database(db))
            if not isinstance(db, WorkerDatabase):
                raise ValueError("A dedicated Draw Research connection is required")
        cursor = db.get_cursor()
        stack.callback(cursor.close)
        if backend == "sqlite":
            cursor.execute("SAVEPOINT draw_research_snapshot")
            stack.callback(cursor.execute, "RELEASE SAVEPOINT draw_research_snapshot")
        else:
            stack.callback(db._connection.rollback)
            if backend == "postgresql":
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            else:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
                cursor.execute("START TRANSACTION WITH CONSISTENT SNAPSHOT, READ ONLY")
        yield db


@contextmanager
def open_draw_research(
    db: Any, filters: Mapping[str, Any], *, batch_size: int = 128, min_sample: int = 1,
    rule_profile_for_hand: Callable[[Any], Any | None] | None = None,
    load_hand: Callable[[int], Any] | None = None, cancelled: Callable[[], bool] | None = None,
) -> Iterator[DrawResearchSnapshot]:
    """Build a bounded summary and disk-backed details. Close the snapshot on every exit."""
    if batch_size < 1 or min_sample < 0:
        raise ValueError("invalid batch size or minimum sample")
    if rule_profile_for_hand is None:
        from .fixed_limit_profiles import resolve_fixed_limit_profile

        rule_profile_for_hand = resolve_fixed_limit_profile
    # Keep query selection and evidence filtering on the same input even if
    # the caller changes a nested filter while the snapshot is being built.
    effective = deepcopy(dict(filters))
    effective.setdefault("game", DRAW_GAME_CATEGORIES)
    with tempfile.TemporaryDirectory(prefix="fpdb-draw-") as directory:
        snapshot = DrawResearchSnapshot(Path(directory) / "details.sqlite3", effective, min_sample)
        try:
            with _consistent_draw_read(db, custom_loader=load_hand is not None) as pinned:
                _build_snapshot(snapshot, pinned, effective, batch_size, min_sample, rule_profile_for_hand, load_hand, cancelled)
            db = None
            yield snapshot
        finally:
            snapshot.connection.close()


def _build_snapshot(
    snapshot: DrawResearchSnapshot,
    db: Any,
    effective: Mapping[str, Any],
    batch_size: int,
    min_sample: int,
    profile_for_hand: Callable[[Any], Any | None],
    load_hand: Callable[[int], Any] | None,
    cancelled: Callable[[], bool] | None,
) -> None:
    for selected in _selection_pages(db, effective, batch_size):
        if cancelled and cancelled():
            raise InterruptedError("Draw Research cancelled")
        ids = tuple(selected)
        snapshot._coverage["selected_hands"] += len(ids)
        snapshot._coverage["selected_action_ids"] += sum(map(len, selected.values()))
        loader = load_hand or _default_hand_loader(db, ids)
        snapshot.instrumentation["peak_buffered_hands"] = max(snapshot.instrumentation["peak_buffered_hands"] or 0, len(ids))
        for hid in ids:
            if cancelled and cancelled():
                raise InterruptedError("Draw Research cancelled")
            snapshot.digest.update(pickle.dumps((hid, sorted(selected[hid])), protocol=5))
            report = analyze_draw_advantage_hands(
                _LoadedHands((hid,), loader), filters=effective, rule_profile_for_hand=profile_for_hand,
                selected_decisions={hid: selected[hid]}, min_sample=min_sample,
            )
            snapshot.instrumentation["peak_hand_decisions"] = max(
                snapshot.instrumentation["peak_hand_decisions"] or 0, len(selected[hid])
            )
            detail_rows = (len(report.decision_ledger) + len(report.transition_ledger)
                           + len(report.transition_details)
                           + sum(len(row["pairwise_cells"]) + len(row["multiway_opening_decisions"])
                                 for row in report.draw_matrix))
            snapshot.instrumentation["peak_hand_detail_rows"] = max(
                snapshot.instrumentation["peak_hand_detail_rows"] or 0, detail_rows
            )
            snapshot._merge(report)
    snapshot._finish()


def _process_peak_rss() -> int | None:
    """Process lifetime high-water RSS, where the platform exposes it."""
    try:
        import resource
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(rss if sys.platform == "darwin" else rss * 1024)


class DrawResearchHandle:
    """Own a snapshot across the worker and UI lifetime. Close it when replacing the study."""

    def __init__(self, db: Any, filters: Mapping[str, Any], **kwargs: Any) -> None:
        self._context = open_draw_research(db, filters, **kwargs)
        self.snapshot = self._context.__enter__()
        self._closed = False

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            self._context.__exit__(None, None, None)

    def __del__(self) -> None:
        if hasattr(self, "_closed"):
            self.close()
