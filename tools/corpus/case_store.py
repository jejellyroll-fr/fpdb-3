"""The cases of a corpus run, kept on disk while it goes (#1534).

A corpus can hold millions of hands and each hand is a case of the report, so a run
never holds its cases in memory: they go to a temporary SQLite file as they are
produced, and every later step (the import checks, the totals, the report, the
baseline comparison) reads them back one at a time.

The store knows records, not what they mean: it is keyed by the case id and sorted by
the report's order. Text keys are stored as bytes, so SQLite sorts them as Python does
and a file name that is not valid Unicode is a key like any other.
"""

from __future__ import annotations

import heapq
import itertools
import json
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any

#: How many rows a pass that updates the store reads at once.
PAGE = 500

_SCHEMA = (
    "CREATE TABLE cases (seq INTEGER PRIMARY KEY, id BLOB NOT NULL UNIQUE, corpus BLOB NOT NULL, "
    "file BLOB NOT NULL, hand INTEGER NOT NULL, record TEXT NOT NULL, diagnostics TEXT NOT NULL, "
    "site BLOB, store_id BLOB, players INTEGER, actions INTEGER)",
    "CREATE INDEX report_order ON cases (corpus, file, hand)",
    "CREATE TABLE stored_hands (site BLOB, store_id BLOB, file BLOB NOT NULL, PRIMARY KEY (site, store_id)) "
    "WITHOUT ROWID",
    "CREATE TABLE baseline (id BLOB PRIMARY KEY, record TEXT NOT NULL) WITHOUT ROWID",
)


@dataclass(frozen=True)
class Parsed:
    """What the parser saw of a read hand, for the import stage to check the database against."""

    site: str
    store_id: str
    players: int
    actions: int


@dataclass(frozen=True)
class ParsedCase:
    """A stored case that awaits its import outcome."""

    seq: int
    corpus: str
    file: str
    record: dict[str, Any]
    parsed: Parsed


def _key(text: str) -> bytes:
    return text.encode("utf-8", "surrogatepass")


def _text(key: bytes) -> str:
    return key.decode("utf-8", "surrogatepass")


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True)


class CaseStore:
    """A run's cases in a throwaway SQLite file; iterating gives their records in report order."""

    def __init__(self) -> None:
        # Removed by close(), which leaving the store's own "with" calls.
        self._folder = tempfile.TemporaryDirectory(  # pylint: disable=consider-using-with
            prefix="fpdb-corpus-cases-"
        )
        self._db = sqlite3.connect(Path(self._folder.name) / "cases.sqlite", isolation_level=None)
        # Nothing here outlives the process: no journal, no sync, one open transaction whose
        # pages spill to the file once the 2 MiB cache is full.
        for statement in ("PRAGMA journal_mode = OFF", "PRAGMA synchronous = OFF", "PRAGMA cache_size = -2048"):
            self._db.execute(statement)
        for statement in _SCHEMA:
            self._db.execute(statement)
        self._db.execute("BEGIN")

    def __enter__(self) -> CaseStore:
        return self

    def __exit__(
        self, kind: type[BaseException] | None, error: BaseException | None, trace: TracebackType | None
    ) -> None:
        self.close()

    def close(self) -> None:
        # The connection first: Windows does not remove a file that is still open.
        self._db.close()
        self._folder.cleanup()

    def add(
        self,
        case_id: str,
        sort_key: tuple[str, str, int],
        record: Mapping[str, Any],
        diagnostics: Sequence[Sequence[str]] = (),
        parsed: Parsed | None = None,
    ) -> bool:
        """Store a case unless its id is known already: the first one wins. Whether it was new."""
        corpus, file, hand = sort_key
        facts: tuple[Any, ...] = (None, None, None, None)
        if parsed is not None:
            facts = (_key(parsed.site), _key(parsed.store_id), parsed.players, parsed.actions)
        cursor = self._db.execute(
            "INSERT OR IGNORE INTO cases (id, corpus, file, hand, record, diagnostics, site, store_id, players, "
            "actions) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                _key(case_id),
                _key(corpus),
                _key(file),
                hand,
                _json(record),
                _json([list(item) for item in diagnostics]) if diagnostics else "",
                *facts,
            ),
        )
        return cursor.rowcount == 1

    def __len__(self) -> int:
        return int(self._db.execute("SELECT COUNT(*) FROM cases").fetchone()[0])

    def __iter__(self) -> Iterator[dict[str, Any]]:
        for (record,) in self._db.execute("SELECT record FROM cases ORDER BY corpus, file, hand"):
            yield json.loads(record)

    def rows(self) -> Iterator[tuple[tuple[str, str], dict[str, Any], list[list[str]]]]:
        """Each case in report order: its (corpus, file), its record and its diagnostics."""
        query = "SELECT corpus, file, record, diagnostics FROM cases ORDER BY corpus, file, hand"
        for corpus, file, record, diagnostics in self._db.execute(query):
            yield (_text(corpus), _text(file)), json.loads(record), json.loads(diagnostics) if diagnostics else []

    # -- the import stage ---------------------------------------------------------------

    def parsed_cases(self) -> Iterator[ParsedCase]:
        """The cases stored with what the parser saw, in the order the run met them.

        Read page by page, so the caller may update each case as it comes.
        """
        last = 0
        while page := self._db.execute(
            "SELECT seq, corpus, file, record, site, store_id, players, actions FROM cases "
            "WHERE seq > ? AND players IS NOT NULL ORDER BY seq LIMIT ?",
            (last, PAGE),
        ).fetchall():
            for seq, corpus, file, record, site, store_id, players, actions in page:
                parsed = Parsed(_text(site), _text(store_id), players, actions)
                yield ParsedCase(seq, _text(corpus), _text(file), json.loads(record), parsed)
            last = page[-1][0]

    def update(self, seq: int, record: Mapping[str, Any]) -> None:
        self._db.execute("UPDATE cases SET record = ? WHERE seq = ?", (_json(record), seq))

    def first_file(self, site: str, store_id: str, file: str) -> str | None:
        """The file that already claimed this stored hand, or None: *file* now claims it."""
        key = (_key(site), _key(store_id))
        cursor = self._db.execute("INSERT OR IGNORE INTO stored_hands VALUES (?, ?, ?)", (*key, _key(file)))
        if cursor.rowcount == 1:
            return None
        row = self._db.execute("SELECT file FROM stored_hands WHERE site = ? AND store_id = ?", key).fetchone()
        return _text(row[0])

    # -- the baseline -------------------------------------------------------------------

    def set_baseline(self, records: Iterable[Mapping[str, Any]]) -> None:
        """Keep the records to compare with: the run may overwrite the file they come from."""
        self._db.execute("DELETE FROM baseline")
        self._db.executemany(
            "INSERT OR REPLACE INTO baseline VALUES (?, ?)",
            ((_key(record["case"]), _json(record)) for record in records),
        )

    def differing(self) -> Iterator[tuple[str, dict[str, Any] | None, dict[str, Any] | None]]:
        """The cases whose record is not the baseline's: id, baseline record, record, by id."""
        before = ((key, 0, record) for key, record in self._db.execute("SELECT id, record FROM baseline ORDER BY id"))
        after = ((key, 1, record) for key, record in self._db.execute("SELECT id, record FROM cases ORDER BY id"))
        for key, group in itertools.groupby(heapq.merge(before, after), key=lambda row: row[0]):
            sides = {side: record for _, side, record in group}
            old, new = sides.get(0), sides.get(1)
            if old != new:
                yield _text(key), json.loads(old) if old else None, json.loads(new) if new else None
