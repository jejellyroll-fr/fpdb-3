"""Run registered hand-history corpora through fpdb's parsers, hand by hand (#384).

Every hand of a selected corpus goes through the parser its kind calls for: a native
room history through that room's converter, a PHH record through the PHH adapter. Each
hand ends as one case of the report:

* ``read``: the parser built a hand (its semantic digest is recorded);
* ``skipped``: the parser deliberately leaves it out (an unsupported game, a summary file);
* ``rejected``: the parser refused it, or crashed on it.

Two optional stages deepen each read case, and record their outcome on it:

* ``--import-db`` imports every file into one throwaway SQLite database through the
  real Importer and verifies each read hand is stored with the players and actions
  the parser saw (``import``: ``ok``, ``duplicate``, ``missing``, ``count-mismatch``
  or ``error``). Duplicates are detected on the (site, hand id) key across files.
* ``--round-trip`` exports each read hand to PHH, re-imports it and compares
  semantically (``roundtrip``: ``match``, ``divergence``, ``unsupported``, ``refused``
  or ``error``, with the first difference or the refusal reason in ``roundtrip_detail``).

No user database is ever opened: the import stage uses a temporary SQLite file under a
temporary directory, removed when the run ends.

A case id names exactly one hand, ``CORPUS:FILE#INDEX`` (INDEX counts from 1 in the
order the parser splits the file), and doubles as the selection that replays it:

    python -m tools.corpus.run --corpus 'fpdb-native-fixtures:tests/fixtures/hands/cake/x.txt#2'

The same input gives a byte-identical report: cases are sorted, and the report holds
neither timestamps nor absolute paths. A stored report is a baseline; ``--baseline``
compares a run with one and exits 1 on any regression. Without a baseline, a run exits 1
when a parser crashed (``rejected/crash``) or a statistical invariant is broken.

The cases of a run are kept on disk rather than in memory, so a corpus may hold more
hands than memory could (see :mod:`tools.corpus.case_store`).

With ``--pokerkit``, every read hand is also played by PokerKit, the independent
reference engine, through :mod:`fpdb_3_legacy.pokerkit_diff`: a native hand reaches
it through its own PHH export (an export refusal records ``unsupported``), a PHH
record through its own text. The case records the differential outcome (``match``,
``divergence``, ``fpdb-refused``, ``fpdb-error``, ``pokerkit-error``, ``pokerkit-missing``) and its
first difference. PokerKit is not a dependency; without it every case records
``pokerkit-missing``.

With ``--replay``, every read hand is derived (``Hand.totalPot()`` then
``DerivedStats.getStats()``, the import path's order) and run through the
Replayer's own timeline with no widget: the case records the replay outcome
(``ok`` or ``error``) and the frame counts — frames, phases and the #984
contract's diagnostics, which are recorded as data, never judged.

With ``--stats`` (which implies ``--import-db``), the run's throwaway database
also answers a curated battery of analytics queries — the bundled definitions,
every known metric, every dimension as a group-by and filtered samples, all
named from the engine's own vocabularies — executed read-only (EXPLAIN ANALYZE
inside a rolled-back transaction). The report header records the per-query
outcomes under ``stats`` only when the flag is passed; no timing is recorded.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import hashlib
import hmac
import itertools
import json
import logging
import os
import platform
import random
import re
import secrets
import shlex
import shutil
import subprocess  # nosec B404 - fixed argv, no shell
import sys
import tempfile
import time
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from tools.corpus import fetch, report_file
from tools.corpus.case_store import CaseStore, Parsed
from tools.corpus.report_file import CHECKPOINT_FORMAT, StoredRecords

# These are the persisted counters consumed by the corpus invariant registry.
# Keep the SQL projection and row mapping tied to the same tuple so adding an
# invariant column cannot silently shift positional values into the wrong key.
HANDSPLAYER_INVARIANT_PROJECTION = (
    "cnt_gp_limp",
    "cnt_gp_open_opp",
    "raiseFirstInChance",
    "raisedFirstIn",
    "stealChance",
    "stealDone",
    "street0Aggr",
    "street0AggrChance",
    "street0OpenLimp",
    "street0OpenLimpChance",
    "street0VPI",
    "street0VPIChance",
    "street0_3BChance",
    "street0_3BDone",
    "street0_4BChance",
    "street0_4BDone",
    "street0_SqueezeChance",
    "street0_SqueezeDone",
)

HUDCACHE_INVARIANT_PROJECTION = (
    "cnt_gp_limp",
    "cnt_gp_open_opp",
    "raiseFirstInChance",
    "raisedFirstIn",
    "stealChance",
    "stealDone",
    "street0Aggr",
    "street0AggrChance",
    "street0OpenLimp",
    "street0OpenLimpChance",
    "street0VPI",
    "street0VPIChance",
    "street0_3BChance",
    "street0_3BDone",
    "street0_4BChance",
    "street0_4BDone",
    "street0_SqueezeChance",
    "street0_SqueezeDone",
)

HANDSPLAYER_INVARIANT_QUERY = (
    "SELECT hp.playerId AS playerId, hp.handId AS hand_id, g.siteId AS site_id, "
    "hp.cnt_gp_limp AS cnt_gp_limp, hp.cnt_gp_open_opp AS cnt_gp_open_opp, "
    "hp.raiseFirstInChance AS raiseFirstInChance, hp.street0OpenLimpChance AS street0OpenLimpChance, "
    "hp.raisedFirstIn AS raisedFirstIn, "
    "hp.stealChance AS stealChance, hp.stealDone AS stealDone, "
    "hp.street0Aggr AS street0Aggr, hp.street0AggrChance AS street0AggrChance, "
    "hp.street0OpenLimp AS street0OpenLimp, hp.street0VPI AS street0VPI, "
    "hp.street0VPIChance AS street0VPIChance, hp.street0_3BChance AS street0_3BChance, "
    "hp.street0_3BDone AS street0_3BDone, hp.street0_4BChance AS street0_4BChance, "
    "hp.street0_4BDone AS street0_4BDone, hp.street0_SqueezeChance AS street0_SqueezeChance, "
    "hp.street0_SqueezeDone AS street0_SqueezeDone FROM HandsPlayers hp "
    "JOIN Hands h ON h.id = hp.handId JOIN Gametypes g ON g.id = h.gametypeId"
)

HUDCACHE_INVARIANT_QUERY = (
    "SELECT playerId, position, cnt_gp_limp, cnt_gp_open_opp, raiseFirstInChance, raisedFirstIn, "
    "stealChance, stealDone, street0Aggr, street0AggrChance, street0OpenLimp, street0OpenLimpChance, "
    "street0VPI, street0VPIChance, street0_3BChance, street0_3BDone, street0_4BChance, "
    "street0_4BDone, street0_SqueezeChance, street0_SqueezeDone FROM HudCache"
)


def _named_projection_rows(cursor: Any, required_columns: Sequence[str]) -> list[dict[str, Any]]:
    """Fetch projected counters by SQL column name and reject an omitted projection.

    A selected SQL NULL is valid historical data and remains ``None``. A
    column absent from the SELECT is a projection defect and must fail loudly.
    """
    description = cursor.description
    if description is None:
        raise RuntimeError("invariant query did not expose a SQL projection")
    names = tuple(str(column[0]) for column in description)
    missing = set(required_columns) - set(names)
    if missing:
        raise RuntimeError(f"invariant SQL projection missing columns: {', '.join(sorted(missing))}")
    return [dict(zip(names, values, strict=True)) for values in cursor.fetchall()]


def _fetch_handsplayer_invariant_rows(cursor: Any) -> list[dict[str, Any]]:
    """Extract HandsPlayers invariant data without positional field shifting."""
    try:
        cursor.execute(HANDSPLAYER_INVARIANT_QUERY)
    except Exception as error:  # noqa: BLE001 - DB adapters use different missing-column exception classes.
        missing_column = next(
            (column for column in ("cnt_gp_open_opp", "street0OpenLimpChance") if column in str(error)), None
        )
        if missing_column:
            raise RuntimeError(
                f"HandsPlayers schema is missing invariant projection column {missing_column}; "
                "apply the additive schema migration before certification"
            ) from error
        raise
    records = _named_projection_rows(
        cursor,
        ("playerId", "hand_id", "site_id", *HANDSPLAYER_INVARIANT_PROJECTION),
    )
    for row in records:
        row["group"] = row.pop("playerId")
    return records


#: Schema 5 adds the optional "stats" header key (the --stats battery outcome);
#: schema 4 added the optional "resumed" provenance key. Case records and the
#: compared fields are unchanged, so older reports still load and compare.
#: Schema 6 adds the optional "strata" sampling header key that --stratified
#: records; case records and the compared fields are unchanged.
#: Schema 7 adds the "stages" header key and "worktree" in "environment", which a
#: resume checks; case records and the compared fields are unchanged.
SCHEMA_VERSION = 7
#: Reports of every schema this runner can still read and compare.
REPORT_SCHEMAS = (1, 2, 3, 4, 5, 6, 7)
#: How many cases of a file are held before they go to the store and the checkpoint.
CASE_BATCH = 200
#: Tracked files whose local changes cannot affect a run: a baseline may be the very
#: --output being written, and Finder rewrites its own files at will.
WORKTREE_EXCLUDES = (":(exclude)tools/corpus/baselines", ":(exclude,glob)**/.DS_Store")
READ = "read"
SKIPPED = "skipped"
REJECTED = "rejected"
# How bad each outcome is: a case that moves up this scale is a regression.
STATUS_RANK = {READ: 0, SKIPPED: 1, REJECTED: 2}
# Import stage outcomes ("import" on a case).
IMPORT_OK = "ok"
IMPORT_DUPLICATE = "duplicate"
IMPORT_MISSING = "missing"
IMPORT_MISMATCH = "count-mismatch"
IMPORT_ERROR = "error"
# Round-trip stage outcomes ("roundtrip" on a case).
RT_MATCH = "match"
RT_DIVERGENCE = "divergence"
RT_UNSUPPORTED = "unsupported"
RT_REFUSED = "refused"
RT_ERROR = "error"
REPLAY_OK = "ok"
REPLAY_ERROR = "error"
# Stats battery per-query outcomes ("stats" in the report header, run-level).
STATS_OK = "ok"
STATS_ERROR = "error"
NATIVE_SUFFIXES = frozenset({".txt", ".xml"})
PHH_SUFFIXES = frozenset({".phh", ".phhs"})
MAX_REASON = 300
REPLAY = "python -m tools.corpus.run --corpus"

# Directory names that say which room wrote a native history, as the repository lays
# out its fixtures (tests/fixtures/hands/<room>/, regression-test-files/cash/<Site>/).
# Values are converter names for ``parser_registry.get_parser_class``.
ROOM_DIRECTORIES = {
    "absolute": "Absolute",
    "betclic": "Betclic",
    "betfair": "Betfair",
    "betonline": "BetOnline",
    "betrivers": "BetRivers",
    "boss": "Boss",
    "bovada": "Bovada",
    "cake": "Cake",
    "coinpoker": "CoinPoker",
    "enet": "Enet",
    "entraction": "Entraction",
    "everest": "Everest",
    "everleaf": "Everleaf",
    "ftp": "Fulltilt",
    "fulltilt": "Fulltilt",
    "ggpoker": "GGPoker",
    "ipoker": "iPoker",
    "kingclub": "KingsClub",
    "kingsclub": "KingsClub",
    "merge": "Merge",
    "microgaming": "Microgaming",
    "ongame": "OnGame",
    "pacific": "PacificPoker",
    "pacificpoker": "PacificPoker",
    "partypoker": "PartyPoker",
    "pkr": "Pkr",
    "pokerstars": "PokerStars",
    "pokertracker": "PokerTracker",
    "sealswithclubs": "SealsWithClubs",
    "stars": "PokerStars",
    "ultimatebet": "Absolute",
    "unibet": "Unibet",
    "winamax": "Winamax",
    "winning": "Winning",
}

log = logging.getLogger("corpus")
# Only a trailing "#INDEX" selects a hand: a "#" inside a file name is part of the path.
_CASE = re.compile(r"^(?P<corpus>[a-z0-9][a-z0-9-]*)(?::(?P<path>.*?))?(?:#(?P<index>[1-9][0-9]*))?$")
_ADDRESS = re.compile(r" at 0x[0-9a-fA-F]+")


@dataclass(frozen=True)
class Selection:
    """What one ``--corpus`` argument selects: a corpus, a file or directory in it, a hand."""

    corpus: str
    path: str = ""
    index: int | None = None

    @classmethod
    def parse(cls, text: str) -> Selection:
        match = _CASE.fullmatch(text.strip())
        if match is None:
            msg = f"Invalid corpus selection {text!r}; expected CORPUS[:PATH][#INDEX]"
            raise fetch.CorpusError(msg)
        path = (match["path"] or "").strip("/")
        if re.search(r"#[0-9]+$", path):  # "#0", "#01": an index that is not one, not a file name
            raise fetch.CorpusError(f"Invalid hand index in corpus selection {text!r}")
        if path and any(part in {"", ".", ".."} for part in path.split("/")):
            raise fetch.CorpusError(f"Invalid path in corpus selection {text!r}")
        index = int(match["index"]) if match["index"] else None
        if index is not None and not path:
            raise fetch.CorpusError(f"A hand index needs a file: {text!r}")
        return cls(match["corpus"], path, index)

    @property
    def sort_key(self) -> tuple[str, str, int]:
        return (self.corpus, self.path, self.index or 0)

    def __str__(self) -> str:
        text = self.corpus
        if self.path:
            text += f":{self.path}"
        if self.index is not None:
            text += f"#{self.index}"
        return text


@dataclass
class Case:  # pylint: disable=too-many-instance-attributes
    """The outcome of one hand (or, when no hand could be told apart, of one file)."""

    corpus: str
    file: str
    index: int | None
    status: str
    category: str = ""
    reason: str = ""
    hand: str = ""
    parser: str = ""
    digest: str = ""
    import_outcome: str = ""
    import_detail: str = ""
    roundtrip_outcome: str = ""
    roundtrip_detail: str = ""
    pokerkit_outcome: str = ""
    pokerkit_detail: str = ""
    replay_outcome: str = ""
    replay_detail: str = ""
    financial: dict[str, Any] = field(default_factory=dict)
    decisions: dict[str, Any] = field(default_factory=dict)
    # Captured at parse time for the import stage; never serialized.
    site: str = ""
    store_id: str = ""
    player_count: int = 0
    action_count: int = 0
    # PHH warnings are aggregated into the report header, never serialized per hand.
    phh_diagnostics: list[tuple[str, str]] = field(default_factory=list, repr=False)

    @property
    def id(self) -> str:
        return str(Selection(self.corpus, self.file, self.index))

    @property
    def sort_key(self) -> tuple[str, str, int]:
        return (self.corpus, self.file, self.index or 0)

    def record(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "case": self.id,
            "status": self.status,
            "category": self.category,
            "reason": self.reason,
            "hand": self.hand,
            "parser": self.parser,
            "digest": self.digest,
        }
        if self.import_outcome:
            record["import"] = self.import_outcome
            record["import_detail"] = self.import_detail
        if self.roundtrip_outcome:
            record["roundtrip"] = self.roundtrip_outcome
            record["roundtrip_detail"] = self.roundtrip_detail
        if self.pokerkit_outcome:
            record["pokerkit"] = self.pokerkit_outcome
            record["pokerkit_detail"] = self.pokerkit_detail
        if self.replay_outcome:
            record["replay"] = self.replay_outcome
            record["replay_detail"] = self.replay_detail
        if self.financial:
            record["financial"] = self.financial
        if self.decisions:
            record["decisions"] = self.decisions
        return record

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> Case:
        """Rebuild a case from its serialized record, as a checkpoint reader produces.

        The stage outcomes live under their serialized names (``import``,
        ``roundtrip``, ``pokerkit``, ``replay``); absent keys mean the stage never ran.
        Fields captured at parse time for the import stage (site, store id,
        counts) are never serialized and stay at their defaults.
        """

        def text(key: str) -> str:
            value = record.get(key)
            return "" if value is None else str(value)

        selection = Selection.parse(text("case"))
        return cls(
            corpus=selection.corpus,
            file=selection.path,
            index=selection.index,
            status=text("status"),
            category=text("category"),
            reason=text("reason"),
            hand=text("hand"),
            parser=text("parser"),
            digest=text("digest"),
            import_outcome=text("import"),
            import_detail=text("import_detail"),
            roundtrip_outcome=text("roundtrip"),
            roundtrip_detail=text("roundtrip_detail"),
            pokerkit_outcome=text("pokerkit"),
            pokerkit_detail=text("pokerkit_detail"),
            replay_outcome=text("replay"),
            replay_detail=text("replay_detail"),
            financial=dict(record.get("financial") or {}),
            decisions=dict(record.get("decisions") or {}),
            phh_diagnostics=[(str(item[0]), str(item[1])) for item in record.get("_phh_diagnostics", [])],
        )


@dataclass
class Resume:
    """A partial report loaded to continue an interrupted run (see :func:`load_checkpoint`).

    ``header`` carries the static report keys (selection, limit, sampling, stages) the
    command line re-uses when no ``--corpus`` is given, and which the resuming run must
    match (see :func:`_check_resumable`). ``records`` are the case records already
    written, read from ``source`` each time they are iterated. ``markers`` are the done
    markers of the completed (selection, file) units — completion is tracked per unit,
    never inferred from record presence, so a hand-specific selection cannot hide its
    siblings and a file interrupted mid-write is re-read whole. ``whole`` marks a
    completed report loaded as a resume source: it carries no markers, and every file it
    recorded counts as complete.
    """

    source: Path
    header: Mapping[str, Any]
    records: Iterable[Mapping[str, Any]]
    markers: frozenset[tuple[str, str]] = frozenset()
    whole: bool = False

    @property
    def recorded_files(self) -> set[tuple[str, str]]:
        """The (corpus, file) pairs with at least one record.

        Only a completed report (:attr:`whole`) treats these as complete; an
        incremental checkpoint never does — its done markers say what finished.
        """
        completed: set[tuple[str, str]] = set()
        for record in self.records:
            selection = Selection.parse(str(record.get("case", "")))
            completed.add((selection.corpus, selection.path))
        return completed


@dataclass
class _Scrubber:
    """Removes machine-specific text from reasons, so reports compare across checkouts."""

    prefixes: list[str] = field(default_factory=list)

    def add(self, path: Path) -> None:
        for form in (str(path), str(path.resolve())):
            self.prefixes.extend((form + "/", form + "\\", form))
        self.prefixes.sort(key=len, reverse=True)

    def __call__(self, text: str) -> str:
        for prefix in self.prefixes:
            text = text.replace(prefix, "")
        text = _ADDRESS.sub(" at 0x?", " ".join(text.split()))
        return text if len(text) <= MAX_REASON else text[: MAX_REASON - 3] + "..."


# -- selecting files ------------------------------------------------------------------


def _corpus_base(corpus: fetch.Corpus, repository: Path, cache: Path) -> tuple[Path, list[Path]]:
    """The directory case files are named from, and the directories that hold the corpus."""
    if not corpus.downloadable:
        sources = [repository / url.removeprefix(fetch.REPOSITORY_PREFIX) for url in corpus.source_urls]
        return repository, sources
    target = fetch.verify(corpus, cache)
    return target, [target]


def _adapter(corpus: fetch.Corpus) -> str:
    if corpus.format == "phh":
        return "phh"
    if corpus.kind == "raw-room-hh":
        return "native"
    raise fetch.CorpusError(f"{corpus.id}: no runner adapter for format {corpus.format!r}")


def _wanted(path: Path, adapter: str) -> bool:
    from fpdb_3_legacy.import_failure_cache import is_sidecar_file  # noqa: PLC0415

    suffixes = PHH_SUFFIXES if adapter == "phh" else NATIVE_SUFFIXES
    return path.suffix.lower() in suffixes and not is_sidecar_file(str(path))


def _files(base: Path, sources: Iterable[Path], selection: Selection, adapter: str) -> list[tuple[str, Path]]:
    """Every file of the selection, as (name relative to *base*, path), sorted by name."""
    found: dict[str, Path] = {}
    for source in sources:
        if source.is_file():
            candidates: Iterable[Path] = [source]
        elif source.is_dir():
            candidates = source.rglob("*")
        else:
            continue
        for path in candidates:
            if path.is_file() and not path.is_symlink() and _wanted(path, adapter):
                found[path.relative_to(base).as_posix()] = path
    prefix = selection.path
    return sorted(
        (name, path) for name, path in found.items() if not prefix or name == prefix or name.startswith(prefix + "/")
    )


_TRACKED_CACHE: dict[Path, set[str] | None] = {}


def _tracked_names(repository: Path) -> set[str] | None:
    """Repo-relative posix names of the files git tracks, or None outside a worktree.

    Local corpora are walked from the working copy, so without this filter a run
    picks up whatever happens to lie on disk — gitignored downloads included —
    and two runs of the same selection can disagree. Downloaded corpora are
    walked from the cache and never filtered: their files are not git-tracked
    by design.
    """
    if repository in _TRACKED_CACHE:
        return _TRACKED_CACHE[repository]
    try:
        git = shutil.which("git")
        if git is None:
            raise OSError("git executable not found on PATH")
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        completed = subprocess.run(  # nosec B603 - fixed argv, no shell
            [git, "ls-files", "-z"], cwd=repository, capture_output=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        tracked = None
    else:
        tracked = {name for name in completed.stdout.decode("utf-8", "surrogateescape").split("\0") if name}
    _TRACKED_CACHE[repository] = tracked
    return tracked


def room_for(name: str, corpus: fetch.Corpus) -> str | None:
    """The converter for a native file: the corpus' room, else the first room directory."""
    if corpus.site and corpus.site != "multiple":
        return ROOM_DIRECTORIES.get(corpus.site.casefold(), corpus.site)
    for part in name.split("/")[:-1]:
        room = ROOM_DIRECTORIES.get(part.casefold())
        if room:
            return room
    return None


# -- parsing --------------------------------------------------------------------------


def _stable_cards(value: Any) -> Any:
    """Hole cards as plain, ordered JSON data (street -> player -> cards)."""
    if isinstance(value, dict):
        return {str(key): _stable_cards(item) for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple, set)):
        return [_stable_cards(item) for item in value]
    return value


def hand_digest(hand: Any) -> str:
    """A digest of what a hand means, without its id (PHH ids hash the file's location)."""
    from tests.helpers.parser_regression import hand_fingerprint, snapshot_digest  # noqa: PLC0415

    fingerprint = hand_fingerprint(hand)
    fingerprint.pop("handid", None)
    # The shared fingerprint leaves private cards out; a regression that changes them must still move the digest.
    fingerprint["holecards"] = _stable_cards(getattr(hand, "holecards", None))
    return snapshot_digest([fingerprint])[:16]


def _native_error(error: BaseException) -> tuple[str, str]:
    from fpdb_3_legacy.Exceptions import (  # noqa: PLC0415
        FpdbHandPartialError,
        FpdbHandSkippedError,
        FpdbParseError,
    )

    if isinstance(error, FpdbHandSkippedError):
        return SKIPPED, "skipped"
    if isinstance(error, FpdbHandPartialError):
        return REJECTED, "partial"
    if isinstance(error, FpdbParseError):
        return REJECTED, "parse-error"
    return REJECTED, "crash"


def _reason(error: BaseException) -> str:
    text = str(error)
    return text if text else type(error).__name__


def _capture(case: Case, hand: Any) -> None:
    """Record what the import stage will verify the stored hand against."""
    case.site = str(getattr(hand, "sitename", "") or "")
    case.store_id = str(getattr(hand, "handid", "") or "")
    case.player_count = len(getattr(hand, "players", []) or [])
    case.action_count = sum(len(rows) for rows in getattr(hand, "actions", {}).values())


def _reimport_export(exported: str, path: Path, scrub: _Scrubber) -> tuple[Any, str, str]:
    """Re-import an exported PHH hand; (hand or None, outcome, detail)."""
    from fpdb_3_legacy import phh_import  # noqa: PLC0415

    path.write_text(exported, encoding="utf-8")
    try:
        items = list(phh_import.iter_documents(path))
        document = next((item for item in items if isinstance(item, phh_import.PHHDocument)), None)
        if document is None:
            error = next(item for item in items if isinstance(item, phh_import.PHHImportError))
            return None, RT_REFUSED, scrub(f"{error.kind}: {error.reason}")
        return phh_import.build_hand(document), "", ""
    except phh_import.PHHImportError as error:
        return None, RT_REFUSED, scrub(f"{error.kind}: {error.reason}")
    except Exception as error:  # noqa: BLE001 - a re-importer crash is a finding
        log.error("the PHH re-import crashed", exc_info=error)
        return None, RT_ERROR, scrub(_reason(error))


def _round_trip(hand: Any, adapter: str, path: Path, scrub: _Scrubber) -> tuple[str, str]:
    """Export one read hand to PHH, re-import it and compare; outcome and detail.

    A native hand is compared with the representation-aware comparison (seats,
    button, timezone and payment order are PHH representation); a PHH hand with
    the strict one, both hands coming from the same adapter.
    """
    from fpdb_3_legacy import phh_export, phh_import  # noqa: PLC0415

    try:
        exported = phh_export.export_hand_to_phh(hand)
    except phh_import.PHHImportError as error:
        return RT_UNSUPPORTED, scrub(error.reason)
    except Exception as error:  # noqa: BLE001 - an exporter crash is a finding
        log.error("the PHH export crashed", exc_info=error)
        return RT_ERROR, scrub(_reason(error))
    rebuilt, outcome, detail = _reimport_export(exported, path, scrub)
    if rebuilt is None:
        return outcome, detail
    compare = phh_export.compare_hand_semantics if adapter == "phh" else phh_export.compare_native_round_trip
    difference = compare(hand, rebuilt)
    if difference is None:
        return RT_MATCH, ""
    return RT_DIVERGENCE, scrub(json.dumps(difference, sort_keys=True, default=str))


def _run_native(  # noqa: C901 - the recording closure carries the per-hand outcomes
    config: Any,
    corpus: str,
    name: str,
    path: Path,
    room: str,
    scrub: _Scrubber,
    round_trip_path: Path | None = None,
    pokerkit: bool = False,
    replay: bool = False,
) -> list[Case]:
    from fpdb_3_legacy.iPoker.dispatcher import get_parser_class_for_path  # noqa: PLC0415
    from fpdb_3_legacy.parser_registry import get_parser_class  # noqa: PLC0415
    from tools.corpus.financial_invariants import financial_checks  # noqa: PLC0415
    from tools.corpus.preflop_reference import check_hand  # noqa: PLC0415

    # The iPoker skin is told by the file's path: its corpus name, never where the corpus lies.
    parser_class = get_parser_class_for_path(name) if room == "iPoker" else get_parser_class(room)
    cases: list[Case] = []

    def case(index: int | None, status: str, category: str = "", reason: str = "", hand: Any = "") -> Case:
        return Case(corpus, name, index, status, category, scrub(reason), str(hand or ""), parser_class.__name__)

    try:
        parser = parser_class(config=config, in_path=str(path), autostart=False)
    except Exception as error:  # noqa: BLE001 - a converter that cannot open a file is a finding
        log.error("%s:%s crashed the converter", corpus, name, exc_info=error)
        return [case(None, REJECTED, "crash", _reason(error))]
    split = parser.processHand

    def recording(hand_text: str) -> Any:
        index = len(cases) + 1
        try:
            hand = split(hand_text)
        except Exception as error:
            status, category = _native_error(error)
            if category == "crash":
                log.error("%s:%s#%d crashed the converter", corpus, name, index, exc_info=error)
            cases.append(case(index, status, category, _reason(error), getattr(error, "handid", "")))
            raise
        read = case(index, READ, hand=getattr(hand, "handid", ""))
        read.digest = hand_digest(hand)
        read.financial = financial_checks(hand, hand_text)
        _capture(read, hand)
        if round_trip_path is not None:
            read.roundtrip_outcome, read.roundtrip_detail = _round_trip(hand, "native", round_trip_path, scrub)
        if pokerkit:
            read.pokerkit_outcome, read.pokerkit_detail = _pokerkit_native(hand, scrub)
        if replay:
            read.replay_outcome, read.replay_detail = _replay(hand, scrub)
        read.decisions = check_hand(hand, hand_text)
        cases.append(read)
        return hand

    # The converter's own loop decides what a hand is, what it catches and what it
    # skips; only the outcome of each hand is recorded on the way.
    parser.processHand = recording  # type: ignore[method-assign]
    try:
        parser.start()
    except Exception as error:  # noqa: BLE001 - anything the converter lets escape is a crash
        if not cases or cases[-1].category != "crash":
            log.error("%s:%s crashed the converter", corpus, name, exc_info=error)
            cases.append(case(None, REJECTED, "crash", _reason(error)))
        return cases
    if getattr(parser, "parsedObjectType", "HH") == "Summary":
        return [case(None, SKIPPED, "summary-file", "a tournament summary, not hands")]
    if not cases:
        return [case(None, SKIPPED, "no-hands", "the converter found no hand in the file")]
    return cases


def _pokerkit_native(hand: Any, scrub: _Scrubber) -> tuple[str, str]:
    """The differential outcome of a native hand, through its own PHH export.

    A native hand reaches PokerKit only through PHH, so an export refusal is
    the same unsupported class the round-trip stage records.
    """
    from fpdb_3_legacy import phh_export, phh_import  # noqa: PLC0415

    try:
        exported = phh_export.export_hand_to_phh(hand)
    except phh_import.PHHImportError as error:
        return "unsupported", scrub(error.reason)
    except Exception as error:  # noqa: BLE001 - an exporter crash is a finding
        log.error("the PHH export crashed", exc_info=error)
        return "fpdb-error", scrub(_reason(error))
    return _pokerkit(exported, scrub)


def _pokerkit(text: str, scrub: _Scrubber, tournament: Any = None) -> tuple[str, str]:
    """Play one PHH text with both engines and classify the outcome for a case.

    *tournament* is the sidecar context the read stage loaded for the file,
    passed through so the fpdb side of the comparison is built with the same
    input context the reader used -- a tournament hand whose identity lives
    in the sidecar rather than in the text is refused without it.
    """
    from fpdb_3_legacy import pokerkit_diff  # noqa: PLC0415

    result = pokerkit_diff.diff_hand(text, tournament=tournament)
    detail = result["detail"]
    if isinstance(detail, dict):
        detail = json.dumps(detail, sort_keys=True, default=str)
    return result["outcome"], scrub(str(detail))


def _replay(hand: Any, scrub: _Scrubber) -> tuple[str, str]:
    """The replay-context outcome of one read hand, per the #984 contract.

    The hand is derived first — ``Hand.totalPot()`` then ``DerivedStats.getStats()``,
    the same order the import path uses (``import_fpdb_hand`` calls ``totalPot()``
    before ``assembleHand()``; the #1322 guard enforces it) — then the Replayer's
    own timeline is built with no widget and every frame's context is assembled.
    What the contract cannot establish is reported in the frame diagnostics and
    recorded here as data, never judged: unknowns are reported, not guessed.
    A crash anywhere in the build is a finding, not a bad hand.
    """
    from fpdb_3_legacy.GuiReplayer import GuiReplayer  # noqa: PLC0415
    from fpdb_3_legacy.replay_context import ReplayContexts, replay_handsplayers  # noqa: PLC0415

    try:
        hand.totalPot()
        hand.stats.getStats(hand)
        replayer = GuiReplayer.__new__(GuiReplayer)  # pylint: disable=no-value-for-parameter
        replayer._format_hand_info = lambda hand: ""  # type: ignore[method-assign]  # noqa: ARG005, SLF001
        model = GuiReplayer._build_replay_model(replayer, hand)  # noqa: SLF001
        contexts = ReplayContexts(hand, model.states, model.steps, replay_handsplayers(hand), None).all()
    except Exception as error:  # noqa: BLE001 - a replay-build crash is a finding
        return REPLAY_ERROR, scrub(_reason(error))
    phases = Counter(context.phase for context in contexts)
    diagnostics = Counter(diagnostic for context in contexts for diagnostic in context.diagnostics)
    detail = {
        "frames": len(contexts),
        "phases": dict(sorted(phases.items())),
        "diagnostics": dict(sorted(diagnostics.items())),
    }
    return REPLAY_OK, scrub(json.dumps(detail, sort_keys=True))


def _document_text(path: Path, item: Any) -> str:
    """The PHH text of one document, for the differential stage.

    A ``.phh`` file is one hand, so its raw text is fed to both engines --
    the most independent input there is. A ``.phhs`` table is re-rendered
    from its parsed data, the same path the exporter's PHH-to-PHH cycle
    uses: TOML-level reading cancels between the engines, while the action
    strings and the play stay independent.
    """
    if path.suffix.lower() == ".phhs":
        from fpdb_3_legacy import phh_export  # noqa: PLC0415

        return phh_export._render_document(item.data)  # noqa: SLF001 # pylint: disable=protected-access
    return path.read_bytes().decode("utf-8")


def _read_phh_hand(
    corpus: str,
    name: str,
    path: Path,
    index: int,
    item: Any,
    tournament: Any,
    scrub: _Scrubber,
    round_trip_path: Path | None,
    pokerkit: bool,
    replay: bool,
) -> Case:
    """Build one PHH hand and run the stages on it; raises when it is refused or fpdb crashes."""
    from fpdb_3_legacy import phh_import  # noqa: PLC0415

    hand = phh_import.build_hand(item, None, None, tournament)
    read = Case(corpus, name, index, READ, hand=item.label, parser="PHH", digest=hand_digest(hand))
    read.phh_diagnostics = [
        (str(diagnostic.get("code", "unknown")), str(diagnostic.get("severity", "unknown")))
        for diagnostic in getattr(hand, "_phh_diagnostics", [])
    ]
    _capture(read, hand)
    if round_trip_path is not None:
        read.roundtrip_outcome, read.roundtrip_detail = _round_trip(hand, "phh", round_trip_path, scrub)
    if pokerkit:
        read.pokerkit_outcome, read.pokerkit_detail = _pokerkit(_document_text(path, item), scrub, tournament)
    if replay:
        read.replay_outcome, read.replay_detail = _replay(hand, scrub)
    return read


def _run_phh(
    corpus: str,
    name: str,
    path: Path,
    scrub: _Scrubber,
    round_trip_path: Path | None = None,
    pokerkit: bool = False,
    replay: bool = False,
) -> Iterator[Case]:
    """The cases of a PHH file, one at a time: a ``.phhs`` can hold a whole dataset."""
    from fpdb_3_legacy import phh_import  # noqa: PLC0415

    parser = "PHH"
    status_of = {phh_import.UNSUPPORTED: SKIPPED, phh_import.PARTIAL: REJECTED, phh_import.MALFORMED: REJECTED}
    try:
        # The same sidecar rule Bulk Import applies: a tournament hand needs its context.
        tournament = phh_import._tournament_sidecar(path)  # noqa: SLF001 # pylint: disable=protected-access
    except phh_import.PHHImportError as error:
        yield Case(corpus, name, None, status_of[error.kind], error.kind, scrub(error.reason), parser=parser)
        return
    empty = True
    try:
        for index, item in enumerate(phh_import.iter_documents(path), start=1):
            empty = False
            if isinstance(item, phh_import.PHHImportError):
                yield Case(corpus, name, index, status_of[item.kind], item.kind, scrub(item.reason), item.hand, parser)
                continue
            try:
                yield _read_phh_hand(
                    corpus, name, path, index, item, tournament, scrub, round_trip_path, pokerkit, replay
                )
            except phh_import.PHHImportError as error:
                status = status_of[error.kind]
                yield Case(corpus, name, index, status, error.kind, scrub(error.reason), item.label, parser)
            except Exception as error:  # noqa: BLE001 - a crash on one hand leaves the others to read
                log.error("%s:%s#%d crashed the PHH adapter", corpus, name, index, exc_info=error)
                yield Case(corpus, name, index, REJECTED, "crash", scrub(_reason(error)), item.label, parser)
    except Exception as error:  # noqa: BLE001 - the reader itself failing is a crash, not a bad hand
        log.error("%s:%s crashed the PHH reader", corpus, name, exc_info=error)
        empty = False
        yield Case(corpus, name, None, REJECTED, "crash", scrub(_reason(error)), parser=parser)
    if empty:
        yield Case(corpus, name, None, SKIPPED, "no-hands", "the file holds no hand", parser=parser)


@contextlib.contextmanager
def parser_config(repository: Path) -> Iterator[Any]:
    """The repository's own configuration, read from a throwaway copy.

    Never the user's ``~/.fpdb`` configuration: its rooms, heroes and options differ from
    one machine to the next, and a run must not touch it.
    """
    from fpdb_3_legacy.Configuration import Config  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="fpdb-corpus-config-") as folder:
        copy = Path(folder) / "HUD_config.xml"
        shutil.copyfile(repository / "HUD_config.xml", copy)
        yield Config(file=str(copy))


@contextlib.contextmanager
def import_database(repository: Path) -> Iterator[tuple[Any, Any, Path]]:
    """A throwaway SQLite database, its configuration and its temporary directory.

    The configuration is the repository's own, copied like :func:`parser_config`
    does, with its database parameters pointed at a temporary SQLite file. The
    user's database is never opened, and the directory is removed on exit.
    """
    from fpdb_3_legacy.Configuration import Config  # noqa: PLC0415
    from fpdb_3_legacy.Database import Database  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="fpdb-corpus-db-") as folder:
        copy = Path(folder) / "HUD_config.xml"
        shutil.copyfile(repository / "HUD_config.xml", copy)
        config = Config(file=str(copy))
        params = config.get_db_parameters()
        params.update(
            {
                "db-host": "localhost",
                "db-server": "sqlite",
                "db-port": 5432,
                "db-user": "corpus",
                "db-password": "corpus",
                "db-backend": 4,
                "db-databaseName": str(Path(folder) / "corpus.sqlite3"),
                "db-path": "",
            }
        )
        config.get_db_parameters = lambda: params  # type: ignore[method-assign]
        db = Database(config)
        db.recreate_tables()
        try:
            yield config, db, Path(folder)
        finally:
            # Windows refuses to remove the directory while the SQLite file is
            # still open (WinError 32), where POSIX unlinks it happily.
            db.close_connection()


@contextlib.contextmanager
def _quiet(enabled: bool) -> Iterator[None]:
    """Silence the converters' logging, which reports every refusal at length."""
    if not enabled:
        yield
        return
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


@dataclass
class _Plan:
    """One selection, resolved to its corpus and files."""

    selection: Selection
    corpus: fetch.Corpus
    adapter: str
    base: Path
    files: list[tuple[str, Path]]
    #: Per-stratum {"files": total, "sampled": taken} counts, only when the
    #: selection was sampled with --stratified; None otherwise.
    strata: dict[str, dict[str, int]] | None = None
    rooms: dict[str, str] = field(default_factory=dict)


def _plan(
    selection: Selection,
    registry: Mapping[str, fetch.Corpus],
    repository: Path,
    cache: Path,
    limit: int | None,
    seed: int | None = None,
    stratified: bool = False,
) -> _Plan:
    try:
        corpus = registry[selection.corpus]
    except KeyError as exc:
        msg = f"Unknown corpus id {selection.corpus!r}; use python -m tools.corpus.fetch --list"
        raise fetch.CorpusError(msg) from exc
    adapter = _adapter(corpus)
    base, sources = _corpus_base(corpus, repository, cache)
    files = _files(base, sources, selection, adapter)
    if base == repository:
        # A local corpus is walked from the working copy: keep only what git
        # tracks, so gitignored local downloads cannot change a run's cases.
        tracked = _tracked_names(repository)
        if tracked is not None:
            files = [(name, path) for name, path in files if name in tracked]
    if selection.path and not files:
        raise fetch.CorpusError(f"{selection} selects no {adapter} file")
    strata = None
    if limit:
        if stratified:
            files, strata = _stratified_sample(files, limit, seed)
        elif seed is not None:
            # A seeded sample is drawn from the name-ordered files and kept in
            # name order, so the selection is deterministic and independent of
            # the walk; the same seed applies to every selection of the run.
            rng = random.Random(seed)  # nosec B311 - seeded sampling for reproducible reports, not security
            files = sorted(rng.sample(files, min(limit, len(files))))
        else:
            files = files[:limit]
    return _Plan(selection, corpus, adapter, base, files, strata)


def _private_case_key(cache: Path) -> bytes:
    """Keep a local-only HMAC key outside the scanned directory."""
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / ".private-case-key"
    try:
        descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        key = path.read_bytes()
    else:
        key = secrets.token_bytes(32)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(key)
    if len(key) != 32:
        raise fetch.CorpusError("the local private-case key is invalid; remove it and rerun")
    return key


def _private_reference(
    relative: str, root_name: str, suffix: str, corpus: fetch.Corpus, key: bytes
) -> tuple[str, str | None]:
    token = hmac.new(key, relative.encode("utf-8", "surrogateescape"), hashlib.sha256).hexdigest()[:20]
    name = f"case-{token}{suffix.lower()}"
    room = room_for(relative, corpus) or ROOM_DIRECTORIES.get(root_name.casefold())
    if room == "iPoker":
        from fpdb_3_legacy.iPoker.dispatcher import DEFAULT_DISPATCHER  # noqa: PLC0415

        # detect() logs the supplied path; private plans preserve only the
        # recognized skin marker and must never log the original filename.
        path_lower = relative.lower()
        skin = next((candidate for candidate in DEFAULT_DISPATCHER.skins if candidate.matches(path_lower)), None)
        if skin is not None:
            name = f"iPoker/{skin.indicators[0]}/{name}"
    return name, room


def private_directory_plan(
    directory: Path, limit: int | None = None, seed: int | None = None, cache: Path | None = None
) -> _Plan:
    """Build an anonymous, read-only plan for native files outside the registry."""
    try:
        root = directory.expanduser().resolve(strict=True)
    except OSError as exc:
        raise fetch.CorpusError("--directory does not exist or cannot be read") from exc
    if not root.is_dir():
        raise fetch.CorpusError("--directory must name a directory")
    key = _private_case_key(fetch.cache_root() if cache is None else cache)
    corpus = fetch.Corpus(
        id="local-private",
        title="Local private histories",
        kind="raw-room-hh",
        format="native-room-hand-history",
        source_urls=(),
        upstream="local",
        version="local",
        sha256="",
        compressed_size=0,
        unpacked_size=0,
        approximate_hand_count=0,
        cash_tournament_coverage="unknown",
        games=(),
        expected_adapter="native",
        site="multiple",
        anonymized=True,
        license="private",
        terms="local only",
        citation="local",
        extract="none",
        caveats="private local input",
        tags=("private",),
        archive_format="none",
    )
    files: list[tuple[str, Path]] = []
    rooms: dict[str, str] = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        dirs[:] = sorted(name for name in dirs if not (Path(folder) / name).is_symlink())
        for filename in sorted(names):
            path = Path(folder) / filename
            if path.is_symlink() or not path.is_file() or not _wanted(path, "native"):
                continue
            try:
                relative = path.relative_to(root).as_posix()
            except ValueError:
                continue
            name, room = _private_reference(relative, root.name, path.suffix, corpus, key)
            files.append((name, path))
            if room:
                rooms[name] = room
    files.sort()
    if not files:
        raise fetch.CorpusError("--directory contains no supported TXT/XML hand-history files")
    if limit is not None:
        rng = random.Random(seed) if seed is not None else None  # nosec B311 - reproducible local sampling
        files = sorted(rng.sample(files, min(limit, len(files)))) if rng else files[:limit]
    return _Plan(Selection(corpus.id), corpus, "native", root, files, rooms=rooms)


def _common_prefix(names: list[str]) -> list[str]:
    """The longest leading path-component prefix shared by every name."""
    if not names:
        return []
    common = names[0].split("/")
    for name in names[1:]:
        parts = name.split("/")
        index = 0
        while index < len(common) and index < len(parts) and common[index] == parts[index]:
            index += 1
        del common[index:]
    return common


def _stratified_sample(
    files: list[tuple[str, Path]], limit: int, seed: int | None
) -> tuple[list[tuple[str, Path]], dict[str, dict[str, int]]]:
    """Sample ``limit`` files proportionally to their stratum.

    The stratum is the first path component below the longest leading prefix
    common to every file of the selection: archive wrapper directories (a
    dataset's ``name/data/`` root, say) would otherwise absorb the whole corpus
    into one stratum and hide the minorities a sample must stay comparable to.
    Files sitting directly at the common prefix form the "(root)" stratum; with
    no common prefix the rule reduces to the first component. The allocation
    mirrors the corpus composition — largest remainder, capped at each
    stratum's size, ties broken by stratum name. With a seed, one Random stream
    draws within each stratum in sorted stratum order; without one, the first
    files of each stratum are kept. The result stays name-ordered, and the
    per-stratum counts go to the report header.
    """
    total = len(files)
    count = min(limit, total)
    common = _common_prefix([name for name, _ in files])
    groups: dict[str, list[tuple[str, Path]]] = {}
    for name, path in files:
        rest = name.split("/")[len(common) :]
        stratum = rest[0] if len(rest) > 1 else "(root)"
        groups.setdefault(stratum, []).append((name, path))
    ideal = {stratum: count * len(members) / total for stratum, members in groups.items()}
    allocated = {stratum: min(int(ideal[stratum]), len(members)) for stratum, members in groups.items()}
    remaining = count - sum(allocated.values())
    while remaining:
        # The largest unmet demand first; ties broken by stratum name.
        neediest = min(
            (stratum for stratum, members in groups.items() if allocated[stratum] < len(members)),
            key=lambda stratum: (allocated[stratum] - ideal[stratum], stratum),
        )
        allocated[neediest] += 1
        remaining -= 1
    rng = (
        random.Random(seed)  # nosec B311 - seeded sampling for reproducible reports, not security
        if seed is not None
        else None
    )
    sampled: list[tuple[str, Path]] = []
    for stratum in sorted(groups):
        members = groups[stratum]
        if rng is not None:
            sampled.extend(rng.sample(members, allocated[stratum]))
        else:
            sampled.extend(members[: allocated[stratum]])
    counts = {stratum: {"files": len(groups[stratum]), "sampled": allocated[stratum]} for stratum in sorted(groups)}
    return sorted(sampled), counts


def _plan_strata(plans: Sequence[_Plan]) -> dict[str, dict[str, dict[str, int]]] | None:
    """The header's per-selection stratum counts, or None when the run is not stratified."""
    strata = {str(plan.selection): plan.strata for plan in plans if plan.strata is not None}
    return strata or None


def _run_file(
    plan: _Plan,
    name: str,
    path: Path,
    scrub: _Scrubber,
    config: Any,
    round_trip_path: Path | None = None,
    pokerkit: bool = False,
    replay: bool = False,
    room_override: str = "",
) -> Iterable[Case]:
    if plan.adapter == "phh":
        return _run_phh(
            plan.corpus.id, name, path, scrub, round_trip_path=round_trip_path, pokerkit=pokerkit, replay=replay
        )
    room = room_override or room_for(name, plan.corpus)
    if room is None:
        return [Case(plan.corpus.id, name, None, SKIPPED, "unknown-room", "no room directory in its path")]
    return _run_native(
        config(),
        plan.corpus.id,
        name,
        path,
        room,
        scrub,
        round_trip_path=round_trip_path,
        pokerkit=pokerkit,
        replay=replay,
    )


def _verify_import(cursor: Any, case: Case, store: CaseStore) -> None:
    """Set the import outcome of one read case against the throwaway database.

    The store remembers which file first stored each (site, hand id) key, so a
    hand present in two files of the run is a duplicate.
    """
    earlier = store.first_file(case.site, case.store_id, case.file)
    if earlier is not None:
        case.import_outcome, case.import_detail = IMPORT_DUPLICATE, f"already stored from {earlier}"
        return
    store_id: Any = int(case.store_id) if case.store_id.isdigit() else case.store_id
    join = (
        "SELECT H.id, S.name FROM Hands H JOIN Gametypes G ON H.gametypeId = G.id "
        "JOIN Sites S ON G.siteId = S.id WHERE H.siteHandNo = ?"
    )
    # Both SQL fragments are static literals and every value stays bound through
    # the ? placeholders, so the concatenation cannot carry untrusted input.
    cursor.execute(join + " AND S.name = ?", (store_id, case.site))  # nosec B608  # nosemgrep
    row = cursor.fetchone()
    site_note = ""
    if row is None:
        # The Importer detects the site from the content and may file the hand
        # under another name than the parser declared; that is worth noting.
        cursor.execute(join, (store_id,))
        rows = cursor.fetchall()
        if not rows:
            case.import_outcome, case.import_detail = IMPORT_MISSING, f"no Hands row for hand {case.store_id}"
            return
        row = rows[0]
        site_note = f"stored under {row[1]}"
    hand_id = row[0]
    cursor.execute("SELECT COUNT(*) FROM HandsPlayers WHERE handId = ?", (hand_id,))
    players = cursor.fetchone()[0]
    cursor.execute("SELECT COUNT(*) FROM HandsActions WHERE handId = ?", (hand_id,))
    actions = cursor.fetchone()[0]
    if players != case.player_count or actions != case.action_count:
        case.import_outcome = IMPORT_MISMATCH
        case.import_detail = (
            f"stored {players} players and {actions} actions, parser saw {case.player_count} and {case.action_count}"
        )
        if site_note:
            case.import_detail += f"; {site_note}"
    else:
        case.import_outcome, case.import_detail = IMPORT_OK, site_note


def _open_importer(stack: contextlib.ExitStack, repository: Path) -> tuple[Any, Any, Path]:
    """The run's shared Importer on a throwaway database, its configuration and directory.

    One Importer for the whole run, as Bulk Import does: a shared database is what
    makes duplicates across files detectable. CLI_NO_PROGRESS keeps its progress
    bar out of the report output.
    """
    from fpdb_3_legacy.Importer import Importer  # noqa: PLC0415

    db_config, db, db_folder = stack.enter_context(import_database(repository))
    importer = Importer(
        caller=None,
        settings={"testData": False, "threads": 1},
        config=db_config,
        sql=None,
        parent="CLI_NO_PROGRESS",
    )
    # The constructor opened its own connection on the same file; the run
    # shares `db` instead, so release the constructor's before replacing it.
    importer.database.close_connection()
    importer.database = db
    # LIFO: this runs before import_database's exit, so every connection is
    # closed before the temporary directory is removed (WinError 32 otherwise).
    stack.callback(importer.close)
    return importer, db_config, db_folder


def _parsed_cases(store: CaseStore, private: bool) -> Iterator[Case]:
    """Each read case of the import stage, in run order; what is set on it is stored back."""
    for row in store.parsed_cases():
        case = Case.from_record(row.record)
        case.site, case.store_id = row.parsed.site, row.parsed.store_id
        case.player_count, case.action_count = row.parsed.players, row.parsed.actions
        yield case
        if private:
            _redact_private_cases([case])
        store.update(row.seq, case.record())


def _finish_import(
    importer: Any, db_config: Any, store: CaseStore, refused: set[tuple[str, str]], private: bool
) -> None:
    """Run the collected files through the Importer, then verify every read case.

    One ``runImport`` for the whole run. The verification reads through a fresh
    Database, closed before the temporary directory goes away: Windows refuses
    to remove the SQLite file while a connection holds it open. A file the
    Importer refused (*refused*), or a run that crashed, marks its read cases
    as errors.
    """
    from fpdb_3_legacy.Database import Database  # noqa: PLC0415

    try:
        importer.runImport()
    except Exception as error:  # noqa: BLE001 - anything escaping the Importer is a finding
        log.error("the corpus import crashed", exc_info=error)
        for case in _parsed_cases(store, private):
            case.import_outcome, case.import_detail = IMPORT_ERROR, _reason(error)
        return
    reader = Database(db_config)
    try:
        cursor = reader.get_cursor()
        for case in _parsed_cases(store, private):
            if (case.corpus, case.file) in refused:
                case.import_outcome, case.import_detail = IMPORT_ERROR, "the importer refused the file"
            else:
                _verify_import(cursor, case, store)
    finally:
        reader.close_connection()


#: The metric the dimension group-by queries count, drawn from the engine's
#: vocabulary like every other name in the battery (guarded by test).
STATS_COUNT_METRIC = "hands"

#: Curated filtered samples: (name, metric, filters). Every metric and filter
#: name is asserted to exist in the engine's vocabularies by test, so the
#: samples cannot drift from what the engine supports.
STATS_FILTERED_SAMPLES = (
    ("filtered:fold-frequency:flop", "fold_frequency", {"street": "flop"}),
    ("filtered:fold-frequency:button", "fold_frequency", {"position": "BTN"}),
    ("filtered:bet-frequency:postflop", "bet_frequency", {"street": ["flop", "turn", "river"]}),
    ("filtered:hands:holdem", "hands", {"game_base": "hold"}),
    ("filtered:hands:srp", "hands", {"primary_situation": "SRP"}),
)


def _stats_battery(db: Any, scrub: _Scrubber) -> Mapping[str, Any]:  # noqa: PLR0915
    """Run the curated analytics-query battery over the run's throwaway database.

    Every name is drawn from the engine's own vocabularies — KNOWN_METRICS,
    FILTERS, DIMENSIONS — so the battery grows with the engine instead of
    drifting from it; the curated filtered samples are guarded by a test that
    asserts their names exist in those vocabularies. Execution is read-only:
    the profiling helper runs each query as EXPLAIN ANALYZE inside a
    transaction that is rolled back. A query that fails is recorded as a
    finding with its reason, never raised, and no timing is recorded — elapsed
    belongs to the human summary only.
    """
    from fpdb_3_legacy import analytics_definitions as definitions  # noqa: PLC0415
    from fpdb_3_legacy import analytics_profiling as profiling  # noqa: PLC0415
    from fpdb_3_legacy.analytics_query import Query  # noqa: PLC0415
    from tools.corpus.invariants import (  # noqa: PLC0415
        ATTRIBUTION_INVARIANTS,
        HANDSPLAYER_INVARIANTS,
        INVARIANTS,
        Invariant,
        compare_attribution,
        validate_rows,
    )

    # Bundled definitions only: get_registry() would also read the user's
    # installed stat packs from their config directory, making the report
    # bytes machine-dependent — the runner's determinism contract forbids that.
    registry = definitions.load_default_registry(include_packs=False)
    queries: list[tuple[str, Any]] = [
        (f"definition:{definition.name}", definitions.resolve_query(definition, fragments=registry.fragments))
        for definition in registry.all()
    ]
    queries.extend((f"metric:{metric}", Query(metric=metric)) for metric in sorted(definitions.KNOWN_METRICS))
    queries.extend(
        (f"group-by:{dimension}", Query(metric=STATS_COUNT_METRIC, group_by=(dimension,)))
        for dimension in sorted(definitions.DIMENSIONS)
    )
    queries.extend((name, Query(metric=metric, filters=filters)) for name, metric, filters in STATS_FILTERED_SAMPLES)

    results: list[Mapping[str, Any]] = []
    for name, query in queries:
        try:
            profile = profiling.profile_analytics_query(db, query, name=name)
            results.append({"name": name, "outcome": STATS_OK, "rows": profile.rows_returned})
        except Exception as error:  # noqa: BLE001 - a failing query is a finding, not a bad run
            results.append({"name": name, "outcome": STATS_ERROR, "detail": scrub(_reason(error))})
    ok = sum(1 for result in results if result["outcome"] == STATS_OK)
    cursor = db.get_cursor()
    try:
        cursor.execute(HUDCACHE_INVARIANT_QUERY)
        cache_before = _named_projection_rows(cursor, ("playerId", "position", *HUDCACHE_INVARIANT_PROJECTION))
        for row in cache_before:
            row["group"] = row["playerId"]
            del row["playerId"]
        detail_rows = _fetch_handsplayer_invariant_rows(cursor)
        for ordinal, row in enumerate(detail_rows, 1):
            row["id"] = str(ordinal)
    finally:
        cursor.close()

    # The import writes HudCache incrementally. Audit both its initial state
    # and the canonical aggregate rebuilt from HandsPlayers in this isolated DB.
    db.rebuild_cache(None, None, "HudCache")
    cursor = db.get_cursor()
    try:
        cursor.execute(HUDCACHE_INVARIANT_QUERY)
        cache_after_attribution = _named_projection_rows(
            cursor,
            ("playerId", "position", *HUDCACHE_INVARIANT_PROJECTION),
        )
        for ordinal, row in enumerate(cache_after_attribution, 1):
            row["id"] = str(ordinal)
            row["group"] = row.pop("playerId")
    finally:
        cursor.close()

    cache_before_attribution = [
        {"id": str(ordinal), "group": row.get("group"), **row} for ordinal, row in enumerate(cache_before, 1)
    ]
    cache_after = [{key: value for key, value in row.items() if key != "group"} for row in cache_after_attribution]
    attribution_details = _hud_attribution_rows(detail_rows, set(db.hero_hands_only_user_ids()))
    detail_rules = tuple(Invariant(name, done, eligible) for name, done, eligible in HANDSPLAYER_INVARIANTS)
    cache_before_findings = validate_rows(cache_before)
    detail_findings = validate_rows(detail_rows, detail_rules)
    attribution_before = compare_attribution(attribution_details, cache_before_attribution, ATTRIBUTION_INVARIANTS)
    cache_after_findings = validate_rows(cache_after)
    attribution_after = compare_attribution(attribution_details, cache_after_attribution, ATTRIBUTION_INVARIANTS)
    findings = (
        [{"stage": "before_rebuild", "source": "hud_cache", **item.as_dict()} for item in cache_before_findings]
        + [{"stage": "both", "source": "hands_players", **item.as_dict()} for item in detail_findings]
        + [{"stage": "before_rebuild", "source": "attribution", **item.as_dict()} for item in attribution_before]
        + [{"stage": "after_rebuild", "source": "hud_cache", **item.as_dict()} for item in cache_after_findings]
        + [{"stage": "after_rebuild", "source": "attribution", **item.as_dict()} for item in attribution_after]
    )
    # Row IDs are ordinals within the local cache result; no player names or
    # hand identifiers enter a shared corpus report.
    return {
        "queries": results,
        "totals": {"queries": len(results), "ok": ok, "error": len(results) - ok},
        "invariants": {
            "checked_rows": len(cache_before),
            "checked_hand_player_rows": len(detail_rows),
            "rules": [rule.name for rule in INVARIANTS],
            "before_rebuild_findings": len(cache_before_findings) + len(detail_findings) + len(attribution_before),
            "after_rebuild_findings": len(cache_after_findings) + len(detail_findings) + len(attribution_after),
            "by_position_before_rebuild": _position_totals(cache_before, INVARIANTS),
            "by_position_after_rebuild": _position_totals(cache_after_attribution, INVARIANTS),
            "findings": findings,
        },
    }


def _position_totals(rows: Sequence[Mapping[str, Any]], rules: Sequence[Any]) -> dict[str, Any]:
    """Aggregate valid integer counters without hiding validation findings.

    Malformed values are reported by ``validate_rows``. They must not make
    this supplementary diagnostic fail and replace the completed stats run.
    """
    totals_by_position: dict[str, Any] = {}
    for row in rows:
        position = str(row.get("position") or "unknown")
        totals = totals_by_position.setdefault(position, {})
        for rule in rules:
            bucket = totals.setdefault(rule.name, {"done": 0, "eligible": 0})
            for key, column in (("done", rule.done), ("eligible", rule.eligible)):
                value = row.get(column)
                if value is None:
                    continue
                if isinstance(value, int) and not isinstance(value, bool):
                    bucket[key] += value
    return totals_by_position


def _hud_attribution_rows(rows: Sequence[Mapping[str, Any]], hero_ids: set[int]) -> list[Mapping[str, Any]]:
    """Apply the WPN hero-only cache policy to rows used only for attribution."""
    from fpdb_3_legacy.hud_room_policy import WPN_SITE_IDS  # noqa: PLC0415

    hero_hands = {row["hand_id"] for row in rows if row.get("group") in hero_ids}
    return [row for row in rows if row.get("site_id") not in WPN_SITE_IDS or row.get("hand_id") in hero_hands]


def _run_stats(importer: Any, stats: bool, repository: Path, db_folder: Path | None) -> Mapping[str, Any] | None:
    """The battery outcome for the report header, or None when --stats is off.

    A crash of the battery itself (engine drift, a broken helper) is recorded
    as a finding at the header level rather than escaping the run.
    """
    if not stats or importer is None:
        return None
    scrub = _Scrubber()
    scrub.add(repository)
    if db_folder is not None:
        scrub.add(db_folder)
    try:
        return _stats_battery(importer.database, scrub)
    except Exception as error:  # noqa: BLE001 - a battery crash is a finding
        return {"error": scrub(_reason(error))}


def _finish_import_and_stats(
    importer: Any,
    db_config: Any,
    store: CaseStore,
    refused: set[tuple[str, str]],
    private: bool,
    stats: bool,
    repository: Path,
    db_folder: Path | None,
) -> Mapping[str, Any] | None:
    """Finish the import stage, then run the analytics battery when --stats is on.

    Returns the battery outcome for the report header — None without --stats or
    without an import database. Both steps live in one call so run() stays
    inside its statement cap.
    """
    if importer is None:
        return None
    _finish_import(importer, db_config, store, refused, private)
    return _run_stats(importer, stats, repository, db_folder)


def _redact_private_cases(cases: Iterable[Case]) -> None:
    """Strip parsed hand IDs and error details before private reports are shared."""
    redacted = "private input failed; details are redacted from shared reports"
    detail_fields = ("import_detail", "roundtrip_detail", "pokerkit_detail", "replay_detail")
    for case in cases:
        case.hand = ""
        if case.status == REJECTED:
            case.reason = redacted
        for field_name in detail_fields:
            if getattr(case, field_name):
                setattr(case, field_name, redacted)


def _store_case(store: CaseStore, case: Case, *, importing: bool = False) -> bool:
    """Put a case in the store; False when its id is there already, the first one winning."""
    parsed = None
    if importing and case.status == READ:
        parsed = Parsed(case.site, case.store_id, case.player_count, case.action_count)
    return store.add(case.id, case.sort_key, case.record(), case.phh_diagnostics, parsed)


def _seed_cases(store: CaseStore, resume: Resume | None) -> None:
    """Carry a partial report's cases into the run.

    The first object of a case wins, as in the file loop, so a file re-processed
    after a mid-write crash cannot duplicate the cases already recorded.
    """
    if resume is not None:
        for record in resume.records:
            _store_case(store, Case.from_record(record))


def _unit_complete(resume: Resume, recorded: Collection[tuple[str, str]], plan: _Plan, name: str) -> bool:
    """Whether one (selection, file) unit is already recorded in the partial report.

    Completion comes from the unit's done marker, written only after all of its
    records are flushed — so a hand-specific selection never marks its sibling
    selections complete, and a file interrupted mid-write (records without a
    marker) is re-read whole, the first-wins dedupe keeping the earlier records.
    A completed report carries no markers: every file it recorded (*recorded*)
    counts as complete, as before.
    """
    if (str(plan.selection), name) in resume.markers:
        return True
    return (plan.corpus.id, name) in recorded


def _filter_plans(plans: Sequence[_Plan], site: str, wanted_parser: str) -> None:
    """Keep only files matching the requested room and parser, if specified."""
    if not site and not wanted_parser:
        return

    from tools.corpus import coverage  # noqa: PLC0415

    wanted_parser = coverage.parser_aliases().get(wanted_parser, wanted_parser)
    for plan in plans:
        kept: list[tuple[str, Path]] = []
        for name, path in plan.files:
            room = plan.rooms.get(name, "") or room_for(name, plan.corpus)
            if not room or (site and room.casefold() != site.casefold()):
                continue
            if wanted_parser:
                try:
                    parser_name = coverage._parser_class_for(room, name).__name__  # pylint: disable=protected-access
                except KeyError:
                    continue
                if parser_name != wanted_parser:
                    continue
            kept.append((name, path))
        plan.files = kept
    if not any(plan.files for plan in plans):
        raise fetch.CorpusError("--site/--parser matched no private hand-history files")


def _prepare_plans(
    selections: Sequence[Selection],
    registry: Mapping[str, fetch.Corpus],
    repository: Path,
    cache: Path,
    limit: int | None,
    seed: int | None,
    stratified: bool,
    directory: Path | None,
    case_ref: str,
    site: str,
    wanted_parser: str,
) -> list[_Plan]:
    """Resolve public or private inputs and apply the requested file filters."""
    if not selections and directory is None:
        raise fetch.CorpusError("Select at least one corpus with --corpus")
    if case_ref and directory is None:
        raise fetch.CorpusError("--case-ref requires --directory")
    if directory is not None and stratified:
        raise fetch.CorpusError("--stratified is not supported with --directory; use --limit and optionally --seed")
    plans = (
        [private_directory_plan(directory, limit=limit, seed=seed, cache=cache)]
        if directory is not None
        else [_plan(selection, registry, repository, cache, limit, seed, stratified) for selection in selections]
    )
    if case_ref:
        selected_name, separator, selected_index = case_ref.removeprefix("local-private:").rpartition("#")
        if not separator:
            selected_name = case_ref.removeprefix("local-private:")
        elif not selected_index.isdigit() or int(selected_index) < 1:
            raise fetch.CorpusError("--case-ref must be a case from the private run report")
        for plan in plans:
            plan.files = [(name, path) for name, path in plan.files if name == selected_name]
            if selected_index.isdigit() and plan.files:
                plan.selection = Selection(plan.selection.corpus, selected_name, int(selected_index))
        if not any(plan.files for plan in plans):
            raise fetch.CorpusError("--case-ref did not match a file in the selected private directory")
    _filter_plans(plans, site, wanted_parser)
    return plans


def _process_plan_file(
    plan: _Plan,
    name: str,
    path: Path,
    scrub: _Scrubber,
    native_config: Callable[[], Any],
    store: CaseStore,
    importer: Any,
    checkpoint_handle: Any,
    *,
    private: bool,
    round_trip_path: Path | None,
    pokerkit: bool,
    replay: bool,
) -> bool:
    """Process a planned file into the store; False when the importer refuses it."""
    found = iter(
        _run_file(
            plan,
            name,
            path,
            scrub,
            native_config,
            round_trip_path=round_trip_path,
            pokerkit=pokerkit,
            replay=replay,
            room_override=plan.rooms.get(name, ""),
        )
    )
    wanted = plan.selection.index
    selected = read = False
    while batch := list(itertools.islice(found, CASE_BATCH)):
        if private:
            _redact_private_cases(batch)
        if wanted is not None:
            batch = [case for case in batch if case.index == wanted]
        selected = selected or bool(batch)
        # Keep the first object of a case: duplicate selections are parsed twice,
        # and the first pass is the one the import stage verifies.
        fresh = [case for case in batch if _store_case(store, case, importing=importer is not None)]
        read = read or any(case.status == READ for case in fresh)
        _write_records(checkpoint_handle, fresh)
    if wanted is not None and not selected:
        raise fetch.CorpusError(f"{plan.selection}: the file has no hand {wanted}")
    _write_done(checkpoint_handle, plan, name)
    if importer is None or not read:
        return True
    return bool(str(path) in importer.filelist or importer.addImportFile(str(path), "auto"))


def _stages(*, import_db: bool, round_trip: bool, pokerkit: bool, replay: bool, stats: bool) -> list[str]:
    """The optional stages of a run, named as their command-line flags."""
    enabled = {
        "import-db": import_db or stats,  # --stats implies the import stage
        "pokerkit": pokerkit,
        "replay": replay,
        "round-trip": round_trip,
        "stats": stats,
    }
    return [name for name, on in enabled.items() if on]


def _header_differences(recorded: Any, current: Any, name: str = "") -> list[str]:
    """Every value that differs between two report headers, by its dotted name."""
    if isinstance(recorded, Mapping) and isinstance(current, Mapping):
        return [
            line
            for key in sorted(recorded.keys() | current.keys())
            for line in _header_differences(
                recorded.get(key, "not recorded"), current.get(key, "not recorded"), f"{name}.{key}" if name else key
            )
        ]
    return [] if recorded == current else [f"{name}: {recorded} -> {current}"]


def _check_resumable(resume: Resume | None, header: Mapping[str, Any]) -> None:
    """Refuse to continue a run whose cases would not all come from one configuration.

    The whole header must match, not a list of chosen keys: whatever a report states
    about its run has to hold for the cases carried over too, and a key added to the
    header later is checked without being named here.
    """
    if resume is None:
        return
    differences = _header_differences(resume.header, header)
    if differences:
        raise fetch.CorpusError(
            f"cannot resume {resume.source}: it was written by a different run (recorded -> now):\n  "
            + "\n  ".join(differences)
            + "\nRepeat the recorded options, or start again without --resume"
        )


def _open_checkpoint(
    stack: contextlib.ExitStack,
    checkpoint: Path | None,
    header: Mapping[str, Any],
    store: CaseStore,
    resume: Resume | None = None,
) -> Any:
    """Open the incremental checkpoint file and write its header line, or None.

    The header line carries the static report keys, so a partial report's
    header matches the final report the completed run will rewrite. When
    resuming, the records already stored are written back first, so the
    checkpoint always mirrors every case the run knows about — an in-place
    resume that is interrupted again still leaves the full history.
    """
    if checkpoint is None:
        return None
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    handle = stack.enter_context(checkpoint.open("w", encoding="utf-8"))
    handle.write(json.dumps({"format": CHECKPOINT_FORMAT, "header": header}, sort_keys=True) + "\n")
    if resume is not None:
        # From the store: resuming in place has just emptied the file they came from.
        for _, record, diagnostics in store.rows():
            _write_record(handle, record, diagnostics)
        for selection, name in sorted(resume.markers):
            handle.write(json.dumps({"done": selection, "file": name}, sort_keys=True) + "\n")
    handle.flush()
    return handle


def _write_record(handle: Any, record: Mapping[str, Any], diagnostics: Sequence[Sequence[str]]) -> None:
    extra = {"_phh_diagnostics": [list(item) for item in diagnostics]} if diagnostics else {}
    handle.write(json.dumps({**record, **extra}, sort_keys=True) + "\n")


def _write_records(handle: Any, cases: Iterable[Case]) -> None:
    """Write and flush a batch of a file's cases to the checkpoint.

    They count for nothing until the file's done marker follows: a file
    interrupted between two batches is re-read whole on resume, never silently
    accepted as completed.
    """
    if handle is None:
        return
    for case in cases:
        _write_record(handle, case.record(), case.phh_diagnostics)
    handle.flush()


def _write_done(handle: Any, plan: _Plan, name: str) -> None:
    """Mark a (selection, file) unit complete, once all of its records are flushed."""
    if handle is None:
        return
    handle.write(json.dumps({"done": str(plan.selection), "file": name}, sort_keys=True) + "\n")
    handle.flush()


def run(  # noqa: C901 - orchestration of selections, stages and files
    selections: Sequence[Selection],
    *,
    registry: Mapping[str, fetch.Corpus] | None = None,
    repository: Path = fetch.ROOT,
    cache: Path | None = None,
    limit: int | None = None,
    seed: int | None = None,
    stratified: bool = False,
    config: Any = None,
    quiet: bool = True,
    import_db: bool = False,
    round_trip: bool = False,
    pokerkit: bool = False,
    replay: bool = False,
    stats: bool = False,
    checkpoint: Path | None = None,
    resume: Resume | None = None,
    directory: Path | None = None,
    site: str = "",
    wanted_parser: str = "",
    case_ref: str = "",
    store: CaseStore | None = None,
) -> dict[str, Any]:
    """Run the selected corpora and return the report (see :func:`dumps`).

    With ``pokerkit``, every read hand is also played by PokerKit through
    :mod:`fpdb_3_legacy.pokerkit_diff` and the case records its outcome.
    With ``replay``, every read hand is derived and run through the Replayer's
    timeline (no widget) and the case records the frame contexts.
    With ``stats`` (which implies the import stage), the throwaway database
    also answers a curated analytics-query battery and the report header
    records the per-query outcomes under ``stats``.
    With ``limit`` and ``seed``, each selection samples that many files
    deterministically instead of taking the first ones. With ``stratified``,
    the sample is allocated proportionally to each stratum below the
    selection's common leading directory (drawn with ``seed`` when given) and
    the per-stratum counts are recorded in the report header.
    With ``checkpoint``, the file is written incrementally — a header line,
    then one case record per line as each file completes, then a done marker
    per completed (selection, file) unit — so an interrupted run leaves a
    partial report :func:`load_checkpoint` can continue. With ``resume``,
    units whose done marker is present are skipped and their cases carried
    into the report; units without one are re-processed whole. A ``resume``
    written by a run with another header is refused before any corpus file is
    read or anything is written.
    With ``store``, the report's ``cases`` are that store, to read before it is
    closed; without one they are a list, held in memory whole.
    """
    registry = fetch.load_registry() if registry is None else registry
    cache = fetch.cache_root() if cache is None else cache
    selections = sorted(set(selections), key=lambda selection: selection.sort_key)
    # Its own report is not an input: writing it must not look like a changed working copy.
    reports = [path for path in (checkpoint, resume.source if resume is not None else None) if path is not None]
    build_header = functools.partial(
        _static_header,
        limit=limit,
        seed=seed,
        commit=_git_commit(repository),
        worktree=_git_worktree(repository, reports),
        stages=_stages(import_db=import_db, round_trip=round_trip, pokerkit=pokerkit, replay=replay, stats=stats),
    )
    if resume is not None and directory is None:
        # Planning verifies a downloaded corpus, which reads all of it, so refuse first. The strata
        # are only known once the files are listed: they are compared with the rest below.
        recorded_strata = (resume.header.get("sampling") or {}).get("strata") or {}
        known = {item.corpus: registry[item.corpus] for item in selections if item.corpus in registry}
        _check_resumable(
            resume, build_header(selections, corpora=known, strata=recorded_strata if stratified else None)
        )
    plans = _prepare_plans(
        selections,
        registry,
        repository,
        cache,
        limit,
        seed,
        stratified,
        directory,
        case_ref,
        site,
        wanted_parser,
    )
    header = build_header(
        [plan.selection for plan in plans],
        corpora={plan.corpus.id: plan.corpus for plan in plans},
        strata=_plan_strata(plans),
    )
    _check_resumable(resume, header)

    skipped_files = 0
    with contextlib.ExitStack() as stack:
        cases = stack.enter_context(CaseStore()) if store is None else store
        _seed_cases(cases, resume)
        # Read before the checkpoint opens: resuming in place empties the file it comes from.
        recorded = resume.recorded_files if resume is not None and resume.whole else frozenset()
        # A parser exception can include a private filename or hand identifier.
        # Private-directory runs stay quiet even when --verbose was requested.
        stack.enter_context(_quiet(quiet or directory is not None))
        loaded = [config]

        def native_config() -> Any:
            # Read only when a native file comes: a PHH-only run needs no configuration.
            if loaded[0] is None:
                loaded[0] = stack.enter_context(parser_config(repository))
            return loaded[0]

        round_trip_path = None
        if round_trip:
            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="fpdb-corpus-roundtrip-"))
            round_trip_path = Path(folder) / "hand.phh"

        importer = None
        db_config = None
        db_folder = None
        refused: set[tuple[str, str]] = set()
        if import_db or stats:  # --stats implies the import stage: the battery needs its database
            importer, db_config, db_folder = _open_importer(stack, repository)

        checkpoint_handle = _open_checkpoint(stack, checkpoint, header, cases, resume)

        for plan in plans:
            scrub = _Scrubber()
            scrub.add(plan.base)
            scrub.add(repository)
            if round_trip_path is not None:
                scrub.add(round_trip_path.parent)
            if db_folder is not None:
                scrub.add(db_folder)
            for name, path in plan.files:
                if resume is not None and _unit_complete(resume, recorded, plan, name):
                    skipped_files += 1
                    continue
                accepted = _process_plan_file(
                    plan,
                    name,
                    path,
                    scrub,
                    native_config,
                    cases,
                    importer,
                    checkpoint_handle,
                    private=directory is not None,
                    round_trip_path=round_trip_path,
                    pokerkit=pokerkit,
                    replay=replay,
                )
                if not accepted:
                    refused.add((plan.corpus.id, name))

        stats_outcome = _finish_import_and_stats(
            importer, db_config, cases, refused, directory is not None, stats, repository, db_folder
        )
        return _report(
            header,
            cases.rows(),
            list(cases) if store is None else store,
            resumed={"from": str(resume.source), "skipped_files": skipped_files} if resume is not None else None,
            stats=stats_outcome,
        )


def _git(repository: Path, *arguments: str) -> bytes | None:
    """What a git command prints in the repository, or None when it cannot run there."""
    try:
        git = shutil.which("git")
        if git is None:
            raise OSError("git executable not found on PATH")
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit.dangerous-subprocess-use-audit
        completed = subprocess.run(  # nosec B603 - fixed argv, no shell
            [git, "-C", str(repository), *arguments],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return completed.stdout if completed.returncode == 0 else None


def _git_commit(repository: Path) -> str | None:
    """The HEAD commit of the repository the run reads from, or None outside a git checkout."""
    output = _git(repository, "rev-parse", "HEAD")
    return None if output is None else output.decode("ascii", "replace").strip() or None


def _git_worktree(repository: Path, reports: Iterable[Path] = ()) -> str | None:
    """A digest of the uncommitted changes to tracked files, or None when there are none.

    A checked-in corpus has no checksum and the parsers run from the working copy, so
    the commit alone does not say what a run read. ``unknown`` when git cannot tell,
    never to be mistaken for an unchanged working copy. *reports* are the files the run
    itself writes or resumes from, left out when they are tracked.
    """
    root = repository.resolve()
    targets = [path.resolve() for path in reports]
    excludes = [
        *WORKTREE_EXCLUDES,
        *(f":(exclude,literal){path.relative_to(root).as_posix()}" for path in targets if path.is_relative_to(root)),
    ]
    changes = _git(repository, "diff", "--binary", "--no-ext-diff", "--no-textconv", "HEAD", "--", ":/", *excludes)
    if changes is None:
        return "unknown"
    return hashlib.sha256(changes).hexdigest()[:16] if changes else None


def _static_header(
    selections: Iterable[Selection],
    limit: int | None,
    corpora: Mapping[str, fetch.Corpus],
    *,
    seed: int | None = None,
    commit: str | None = None,
    worktree: str | None = None,
    strata: Mapping[str, Any] | None = None,
    stages: Sequence[str] = (),
) -> dict[str, Any]:
    """The report header keys that do not depend on the run's cases.

    Shared by :func:`build_report` and the incremental checkpoint writer, so a
    partial report's header line carries the same static keys the final report
    will have.
    """
    return {
        "schema": SCHEMA_VERSION,
        "selection": [str(selection) for selection in sorted(selections, key=lambda selection: selection.sort_key)],
        "limit": limit,
        "sampling": {
            "method": "stratified"
            if strata is not None
            else ("seeded" if seed is not None else ("first-n" if limit else "all")),
            "seed": seed,
            **({"strata": strata} if strata is not None else {}),
        },
        "stages": list(stages),
        "environment": {
            "fpdb_commit": commit,
            "worktree": worktree,
            "python": platform.python_version(),
            "platform": sys.platform,
        },
        "corpora": {
            corpus_id: {
                "kind": corpus.kind,
                "format": corpus.format,
                "version": corpus.version,
                "sha256": corpus.sha256,
            }
            for corpus_id, corpus in sorted(corpora.items())
        },
    }


def build_report(
    selections: Iterable[Selection],
    limit: int | None,
    corpora: Mapping[str, fetch.Corpus],
    cases: Iterable[Case],
    *,
    seed: int | None = None,
    commit: str | None = None,
    strata: Mapping[str, Any] | None = None,
    resumed: Mapping[str, Any] | None = None,
    stats: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    header = _static_header(selections, limit, corpora, seed=seed, commit=commit, strata=strata)
    ordered = sorted(cases, key=lambda case: case.sort_key)
    rows = (((case.corpus, case.file), case.record(), case.phh_diagnostics) for case in ordered)
    return _report(header, rows, [case.record() for case in ordered], resumed=resumed, stats=stats)


def _report(
    header: Mapping[str, Any],
    rows: Iterable[tuple[tuple[str, str], Mapping[str, Any], Sequence[Sequence[str]]]],
    cases: Iterable[Mapping[str, Any]],
    *,
    resumed: Mapping[str, Any] | None = None,
    stats: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """The report of *cases* under an already built header (see :func:`_static_header`).

    *rows* are the same cases, in the same order, with their file and their PHH
    diagnostics; they are counted in one pass.
    """
    statuses: Counter[str] = Counter()
    categories: Counter[str] = Counter()
    diagnostics: Counter[tuple[str, str]] = Counter()
    files = warned = 0
    from tools.corpus.source_partition import PartitionSummary

    partition_summary = PartitionSummary()
    previous = None
    for file, record, found in rows:
        files += file != previous  # the rows of a file follow each other
        previous = file
        statuses[record["status"]] += 1
        opportunities = (record.get("decisions") or {}).get("opportunities") or {}
        partition = opportunities.get("partition")
        if partition is not None:
            partition_summary.add(partition)
        if record["category"]:
            categories[f"{record['status']}/{record['category']}"] += 1
        warned += bool(found)
        diagnostics.update((code, severity) for code, severity in found)
    report = dict(header)
    if resumed is not None:
        # Provenance only: a resumed report is distinguishable from an
        # uninterrupted one, while its cases and every other header key stay
        # byte-identical to what an uninterrupted run would have produced.
        report["resumed"] = dict(resumed)
    if stats is not None:
        # Flag-gated: the battery outcome appears only when --stats ran, so
        # reports without the flag keep their exact bytes (bar the schema digit).
        report["stats"] = dict(stats)
    report["totals"] = {
        "files": files,
        "cases": statuses.total(),
        **{status: statuses.get(status, 0) for status in STATUS_RANK},
    }
    report["categories"] = dict(sorted(categories.items()))
    if warned:
        report["phh_validation"] = {
            "accepted_with_warnings": warned,
            "diagnostics": {
                code: {
                    severity: count
                    for (found_code, severity), count in sorted(diagnostics.items())
                    if found_code == code
                }
                for code in sorted({code for code, _ in diagnostics})
            },
        }
    if partition_summary.identified_hands or partition_summary.unavailable:
        report["decision_partition"] = partition_summary.report()
    report["cases"] = cases
    return report


#: The report's text, as :func:`report_file.write_report` lays it out.
dumps = report_file.dumps


def load_report(path: Path) -> dict[str, Any]:
    """A stored report. Its cases stay in the file (see :class:`StoredRecords`) when its layout allows it."""
    try:
        report = report_file.read_report(path)
    except OSError as exc:
        raise fetch.CorpusError(f"Cannot read corpus report {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        # A checkpoint file is line-delimited, not one JSON document: say so
        # instead of reporting a confusing parse error.
        if report_file.is_checkpoint(report_file.first_line(path)):
            raise fetch.CorpusError(
                f"{path} is an interrupted run's checkpoint; continue it with --resume {path}"
            ) from exc
        raise fetch.CorpusError(f"Cannot read corpus report {path}: {exc}") from exc
    if (
        not isinstance(report, dict)
        or report.get("schema") not in REPORT_SCHEMAS
        or not isinstance(report.get("cases"), (list, StoredRecords))
    ):
        raise fetch.CorpusError(f"{path} is not a schema {' or '.join(map(str, REPORT_SCHEMAS))} corpus report")
    return report


def load_checkpoint(path: Path) -> Resume:
    """Load a file to continue an interrupted run from.

    Accepts both the incremental checkpoint format (a header line, then case
    record lines and done-marker lines) and a completed report (every file it
    recorded counts as complete, so resuming one simply rewrites it with
    provenance). A crash can tear only the line being written, so a final line
    that does not parse is dropped; a torn line anywhere else is corruption
    and refused. The records stay in the file until the run reads them.
    """
    try:
        first = report_file.first_line(path)
        if not first:
            raise fetch.CorpusError(f"{path} is empty")
        if report_file.is_checkpoint(first):
            header = json.loads(first).get("header")
            if not isinstance(header, dict):
                raise fetch.CorpusError(f"{path} checkpoint header line carries no header object")
            records, markers = report_file.read_checkpoint(path)
            return Resume(source=path, header=header, records=records, markers=markers)
        whole = report_file.read_report(path)
    except OSError as exc:
        raise fetch.CorpusError(f"Cannot read checkpoint {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise fetch.CorpusError(f"{path} is not a corpus checkpoint or report: {exc}") from exc
    if not isinstance(whole, dict) or not isinstance(whole.get("cases"), (list, StoredRecords)):
        raise fetch.CorpusError(f"{path} is not a corpus checkpoint or report")
    header = {
        key: whole[key]
        for key in ("schema", "selection", "limit", "sampling", "stages", "environment", "corpora")
        if key in whole
    }
    return Resume(source=path, header=header, records=whole["cases"], whole=True)


# -- comparing with a baseline ----------------------------------------------------------

COMPARED_FIELDS = (
    "status",
    "category",
    "hand",
    "parser",
    "digest",
    "import",
    "roundtrip",
    "roundtrip_detail",
    "pokerkit",
    "pokerkit_detail",
    "replay",
    "replay_detail",
)


#: How a comparison's output names each of its lists, in the order it prints them.
COMPARISON_LABELS = {"REGRESSION": "regressions", "CHANGED": "changes", "IMPROVED": "improvements", "NEW": "new"}


def _comparison_lines(counts: Mapping[str, int], entries: Callable[[str], Iterable[str]]) -> Iterator[str]:
    """The printed comparison: how many differences of each label, then each of them."""
    yield (
        f"Baseline: {counts['REGRESSION']} regressions, {counts['CHANGED']} changes, "
        f"{counts['IMPROVED']} improvements, {counts['NEW']} new cases"
    )
    for label in COMPARISON_LABELS:
        yield from (f"{label} {entry}" for entry in entries(label))


@dataclass
class Comparison:
    """How a run differs from its baseline, case by case.

    *regressions* moved to a worse status or disappeared; *changes* kept their status but
    not their meaning (another digest, category, hand number or parser). Both fail a check.
    *improvements* and *new* cases pass, and call for a refreshed baseline.
    """

    regressions: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    improvements: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return bool(self.regressions or self.changes)

    def lines(self) -> list[str]:
        found = {label: getattr(self, name) for label, name in COMPARISON_LABELS.items()}
        return list(_comparison_lines({label: len(found[label]) for label in found}, found.__getitem__))


def _describe(record: Mapping[str, Any] | None) -> str:
    if record is None:
        return "absent"
    text = str(record["status"])
    if record.get("category"):
        text += f"/{record['category']}"
    return text


def _compare_stats(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> list[str]:  # noqa: C901
    expected_stats = baseline.get("stats")
    if expected_stats is None:
        return []
    actual_stats = current.get("stats")
    if actual_stats is None:
        return ["stats: expected analytics battery is missing"]
    expected_queries = {query["name"]: query for query in expected_stats.get("queries", [])}
    actual_queries = {query["name"]: query for query in actual_stats.get("queries", [])}
    regressions = []
    for name, old in sorted(expected_queries.items()):
        new = actual_queries.get(name)
        if new is None:
            regressions.append(f"stats {name}: query missing from current report")
        elif old.get("outcome") == STATS_OK and new.get("outcome") != STATS_OK:
            regressions.append(f"stats {name}: {new.get('outcome', 'missing')} (was ok)")
    expected_names = expected_queries.keys()
    for name, new in sorted(actual_queries.items()):
        if name not in expected_names and new.get("outcome") != STATS_OK:
            regressions.append(f"stats {name}: new query failed")
    new_errors = actual_stats.get("totals", {}).get("error", 0)
    if new_errors and not any(line.startswith("stats ") for line in regressions):
        regressions.append(f"stats: {new_errors} failed queries")

    def finding_counts(stats):
        counts: dict[tuple[str, ...], int] = {}
        for finding in stats.get("invariants", {}).get("findings", []):
            key = tuple(finding.get(field, "") for field in ("stage", "source", "invariant", "reason"))
            counts[key] = counts.get(key, 0) + 1
        return counts

    old_findings = finding_counts(expected_stats)
    new_findings = finding_counts(actual_stats)
    for key, count in sorted(new_findings.items()):
        added = count - old_findings.get(key, 0)
        if added > 0:
            stage, source, metric, reason = key
            regressions.append(f"stats invariant {stage}/{source}/{metric}: {reason} (+{added})")
    return regressions


def _difference(case_id: str, old: Mapping[str, Any] | None, new: Mapping[str, Any] | None) -> tuple[str, str] | None:
    """The label and text of one case that is not its baseline's, or None when nothing compared differs."""
    line = f"{case_id}: {_describe(old)} -> {_describe(new)}"
    if new is None:
        return "REGRESSION", line
    if old is None:
        return "NEW", line
    if STATUS_RANK[new["status"]] > STATUS_RANK[old["status"]]:
        return "REGRESSION", f"{line} ({new['reason']})" if new["reason"] else line
    if STATUS_RANK[new["status"]] < STATUS_RANK[old["status"]]:
        return "IMPROVED", line
    fields = (*COMPARED_FIELDS, *(name for name in ("financial", "decisions") if name in old and name in new))
    differing = [name for name in fields if old.get(name) != new.get(name)]
    return ("CHANGED", f"{line}: {', '.join(differing)} differ") if differing else None


def compare(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> Comparison:
    """Compare two reports held in memory (:func:`_compare_stored` does it from the store)."""
    before = {record["case"]: record for record in baseline["cases"]}
    after = {record["case"]: record for record in current["cases"]}
    result = Comparison()
    for case_id in sorted(before.keys() | after.keys()):
        old, new = before.get(case_id), after.get(case_id)
        found = None if old == new else _difference(case_id, old, new)
        if found is not None:
            getattr(result, COMPARISON_LABELS[found[0]]).append(found[1])
    result.regressions.extend(_compare_stats(baseline, current))
    return result


def _compare_stored(store: CaseStore, baseline: Mapping[str, Any], current: Mapping[str, Any]) -> bool:
    """Print how the store's cases differ from its baseline, as :meth:`Comparison.lines`; whether they fail it.

    The differences are found again for each label rather than collected: a
    changed parser can move every hand of a corpus.
    """
    stats = _compare_stats(baseline, current)

    def differences() -> Iterator[tuple[str, str]]:
        yield from filter(None, (_difference(*case) for case in store.differing()))
        yield from (("REGRESSION", line) for line in stats)

    counts = Counter(label for label, _ in differences())
    for line in _comparison_lines(counts, lambda wanted: (text for label, text in differences() if label == wanted)):
        print(line)
    return bool(counts["REGRESSION"] or counts["CHANGED"])


# -- command line ---------------------------------------------------------------------


def replay_command(case_id: str) -> str:
    return f"{REPLAY} {shlex.quote(case_id)}"


def summary_lines(report: Mapping[str, Any], *, shown: int = 20) -> list[str]:
    totals = report["totals"]
    lines = [
        f"{totals['files']} files, {totals['cases']} cases: "
        f"{totals[READ]} read, {totals[SKIPPED]} skipped, {totals[REJECTED]} rejected"
    ]
    resumed = report.get("resumed")
    if resumed:
        lines.append(f"  resumed from {resumed['from']} ({resumed['skipped_files']} files already recorded)")
    lines.extend(f"  {category}: {count}" for category, count in report["categories"].items())
    stages = {"import": "import", "roundtrip": "round-trip", "pokerkit": "pokerkit", "replay": "replay"}
    outcomes: dict[str, Counter[str]] = {key: Counter() for key in stages}
    crashed: list[Mapping[str, Any]] = []
    rejected: list[Mapping[str, Any]] = []
    for record in report["cases"]:
        for key, counter in outcomes.items():
            if record.get(key):
                counter[record[key]] += 1
        if record["status"] == REJECTED:
            listed = crashed if record["category"] == "crash" else rejected
            if len(listed) < shown:
                listed.append(record)
    lines.extend(
        f"  {stages[key]}: " + ", ".join(f"{outcome} {count}" for outcome, count in sorted(counter.items()))
        for key, counter in outcomes.items()
        if counter
    )
    for record in (crashed + rejected)[:shown]:  # the crashes first: they are fpdb's own
        lines.append(f"REJECTED {record['case']} [{record['category']}] {record['reason']}")
        if str(record["case"]).startswith("local-private:"):
            lines.append(
                "  replay: python -m tools.corpus.run --directory <private-directory> --case-ref "
                + shlex.quote(str(record["case"]))
            )
        else:
            lines.append(f"  replay: {replay_command(record['case'])}")
    if totals[REJECTED] > shown:
        lines.append(f"... and {totals[REJECTED] - shown} more rejected cases in the report")
    return lines


def _failures(report: Mapping[str, Any]) -> list[str]:
    """What is wrong with a run whatever its corpus, so with no baseline to compare it with.

    A hand the parser refuses is not: only a baseline tells whether it was read before.
    """
    failures = []
    crashes = report.get("categories", {}).get(f"{REJECTED}/crash", 0)
    if crashes:
        failures.append(f"parsers: {crashes} crashes")
    findings = (report.get("stats") or {}).get("invariants", {}).get("findings", [])
    if findings:
        failures.append(f"stats: {len(findings)} statistical invariant findings")
    financial = sum(case.get("financial", {}).get("status") == "fail" for case in report.get("cases", ()))
    if financial:
        failures.append(f"financial: {financial} contradictory hands")
    decisions = sum(case.get("decisions", {}).get("status") == "fail" for case in report.get("cases", ()))
    if decisions:
        failures.append(f"decisions: {decisions} contradictory hands")
    return failures


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--corpus",
        action="append",
        default=[],
        metavar="ID[:PATH][#INDEX]",
        help="a registry corpus, optionally one file or directory of it, optionally one hand; repeatable",
    )
    parser.add_argument(
        "--directory", type=Path, help="read native histories from this private local folder (read-only)"
    )
    parser.add_argument("--case-ref", help="select one private file by its report case reference; requires --directory")
    parser.add_argument("--site", help="run only native room histories for this site (for example PokerStars)")
    parser.add_argument(
        "--parser", dest="wanted_parser", help="run only native histories handled by this parser class or module"
    )
    parser.add_argument("--limit", type=int, help="only the first N files of each selection, in name order")
    parser.add_argument(
        "--seed",
        type=int,
        help="with --limit, sample that many files of each selection deterministically with this seed "
        "instead of taking the first ones; the method and seed are recorded in every report",
    )
    parser.add_argument(
        "--stratified",
        action="store_true",
        help="with --limit, allocate the sample proportionally to each stratum below the selection's "
        "common leading directory (drawn with --seed, first files otherwise); the per-stratum counts "
        "are recorded in every report",
    )
    parser.add_argument(
        "--resume",
        type=Path,
        metavar="PATH",
        help="continue a partial report left by an interrupted run: the --output file is written "
        "incrementally (a header line, then one case record per line as each file completes), and "
        "--resume loads it, skips the files already recorded and rewrites the full report; "
        "without --corpus it re-uses the recorded selection, sampling and stages, and it is refused when "
        "any of them, the fpdb revision or the corpus version differs; "
        "cannot be combined with --import-db (the import stage is one batch run over all files)",
    )
    parser.add_argument("--output", type=Path, help="write the JSON report there")
    parser.add_argument(
        "--baseline",
        type=Path,
        help="compare with this stored report and exit 1 on a regression; without --corpus, rerun its selection",
    )
    parser.add_argument("--cache", type=Path, default=fetch.cache_root(), help="the corpus cache of tools.corpus.fetch")
    parser.add_argument(
        "--import-db",
        action="store_true",
        help="import every file into one throwaway SQLite database and verify each read hand is stored "
        "with the players and actions the parser saw; duplicates across files are detected",
    )
    parser.add_argument(
        "--round-trip",
        action="store_true",
        help="export each read hand to PHH, re-import it and compare semantically",
    )
    parser.add_argument(
        "--pokerkit",
        action="store_true",
        help="also play every read hand with PokerKit and record the differential outcome (needs pokerkit installed)",
    )
    parser.add_argument(
        "--replay",
        action="store_true",
        help="derive every read hand and build its replay timeline (no widget); records frames, phases and diagnostics",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="run a curated analytics-query battery over the throwaway import database (implies --import-db); "
        "records per-query outcomes in the report header",
    )
    parser.add_argument("--verbose", action="store_true", help="keep the converters' logging")
    return parser


def _peak_memory_bytes() -> int | None:
    """Return process peak RSS in bytes, or None when this platform lacks it."""
    try:
        import resource  # noqa: PLC0415
    except ImportError:
        return None
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(rss if sys.platform == "darwin" else rss * 1024)


def _peak_memory_text() -> str:
    """The process peak RSS for the human summary, normalized to MiB."""
    rss = _peak_memory_bytes()
    if rss is None:
        return "unavailable on this platform"
    mib = rss / (1024 * 1024)
    return f"{mib:.1f} MiB ({sys.platform} ru_maxrss)"


def _native_filtered_specs(args: argparse.Namespace) -> list[str] | None:
    """Resolve direct site/parser CLI selectors to reproducible file specs."""
    if not (args.site or args.wanted_parser):
        return None
    if args.limit is not None or args.seed is not None or args.stratified:
        raise fetch.CorpusError("--site/--parser cannot be combined with --limit, --seed or --stratified")
    if args.resume is not None:
        raise fetch.CorpusError("--site/--parser cannot be combined with --resume; resume the recorded file selection")
    if args.corpus and any(":" in spec or "#" in spec for spec in args.corpus):
        raise fetch.CorpusError("--site/--parser can be combined only with bare --corpus IDs")
    from tools.corpus import coverage  # noqa: PLC0415

    registry = fetch.load_registry()
    corpus_ids = (
        [Selection.parse(spec).corpus for spec in args.corpus]
        if args.corpus
        else [corpus.id for corpus in registry.values() if corpus.kind == "raw-room-hh" and not corpus.downloadable]
    )
    specs = coverage.runner_selections(
        corpus_ids, site=args.site or "", parser=args.wanted_parser or "", registry=registry, cache=args.cache
    )
    if not specs:
        raise fetch.CorpusError("--site/--parser matched no registered native hand-history files")
    return specs


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    with CaseStore() as store:
        return _main(args, store)


def _baseline_failed(store: CaseStore, baseline: Mapping[str, Any], report: Mapping[str, Any]) -> bool:
    changed = _compare_stored(store, baseline, report)
    # Older baselines may predate the financial and decision checks.
    contradictions = [failure for failure in _failures(report) if failure.startswith(("financial:", "decisions:"))]
    for failure in contradictions:
        print(failure, file=sys.stderr)
    return bool(changed or contradictions)


def _main(args: argparse.Namespace, store: CaseStore) -> int:  # noqa: C901
    try:
        if args.directory is not None and (args.corpus or args.baseline or args.resume):
            raise fetch.CorpusError("--directory cannot be combined with --corpus, --baseline or --resume")
        if args.resume is not None and args.import_db:
            raise fetch.CorpusError(
                "--resume cannot be combined with --import-db: the import stage is one batch run over "
                "all files, so a partial import cannot be resumed honestly — re-run the import whole"
            )
        if args.resume is not None and args.stats:
            raise fetch.CorpusError(
                "--resume cannot be combined with --stats: the stats battery runs over the import stage's one "
                "batch database, so a partial run cannot be resumed honestly — re-run the import whole"
            )
        baseline = load_report(args.baseline) if args.baseline else None
        resumed = load_checkpoint(args.resume) if args.resume is not None else None
        # The stored header a bare invocation re-uses: the resumed run's own
        # header wins (you are continuing that run), else the baseline's.
        stored = resumed.header if resumed is not None else baseline
        native_specs = None if args.directory is not None else _native_filtered_specs(args)
        specs = native_specs or args.corpus or (stored["selection"] if stored else [])
        has_native_filter = bool(args.site or args.wanted_parser)
        limit = (
            None
            if has_native_filter
            else (args.limit if args.limit is not None or stored is None or args.corpus else stored.get("limit"))
        )
        seed = (
            None
            if has_native_filter
            else args.seed
            if args.seed is not None or stored is None or args.corpus
            else (stored.get("sampling") or {}).get("seed")
        )
        stratified = (
            False
            if has_native_filter
            else args.stratified
            if args.stratified or stored is None or args.corpus
            else (stored.get("sampling") or {}).get("method") == "stratified"
        )
        # Like the selection, the stages of a bare --resume are those of the run it continues.
        recorded_stages = resumed.header.get("stages") or [] if resumed is not None and not args.corpus else []
        if resumed is not None and "import-db" in (resumed.header.get("stages") or []):
            raise fetch.CorpusError(
                f"{args.resume} was written with --import-db or --stats, which cannot be resumed: "
                "the import stage is one batch run over all files — start again without --resume"
            )
        if limit is not None and limit < 1:
            raise fetch.CorpusError("--limit must be at least 1")
        if seed is not None and limit is None:
            raise fetch.CorpusError("--seed requires --limit (the sample size)")
        if stratified and limit is None:
            raise fetch.CorpusError("--stratified requires --limit (the sample size)")
        if baseline is not None:
            store.set_baseline(baseline["cases"])  # now: --output may be the very file they are read from
        started = time.monotonic()
        report = run(
            [Selection.parse(spec) for spec in specs],
            cache=args.cache,
            limit=limit,
            seed=seed,
            stratified=stratified,
            quiet=not args.verbose,
            import_db=args.import_db,
            round_trip=args.round_trip or "round-trip" in recorded_stages,
            pokerkit=args.pokerkit or "pokerkit" in recorded_stages,
            replay=args.replay or "replay" in recorded_stages,
            stats=args.stats,
            checkpoint=args.output,
            resume=resumed,
            directory=args.directory,
            site=args.site or "",
            wanted_parser=args.wanted_parser or "",
            case_ref=args.case_ref or "",
            store=store,
        )
        elapsed = time.monotonic() - started
    except fetch.CorpusError as exc:
        print(f"corpus: error: {exc}", file=sys.stderr)
        return 2
    cases = report["totals"]["cases"]
    rate = cases / elapsed if elapsed > 0 else 0.0
    if args.output:
        report_file.write_report(
            args.output,
            report,
            lambda: {
                "elapsed_seconds": round(elapsed, 3),
                "cases_per_second": round(rate, 3),
                "peak_memory_bytes": _peak_memory_bytes(),
            },
        )
    print("\n".join(summary_lines(report)))
    print(f"elapsed {elapsed:.1f}s, {cases} cases, {rate:.1f} cases/s")
    print(f"peak memory {_peak_memory_text()}")
    if baseline is None:
        failures = _failures(report)
        for failure in failures:
            print(failure, file=sys.stderr)
        return 1 if failures else 0
    return int(_baseline_failed(store, baseline, report))


if __name__ == "__main__":
    raise SystemExit(main())
