# External hand-history corpora

fpdb's canonical hand model remains independent of any exchange format. The
corpus registry lets developers opt into reproducible datasets without adding
their files to Git or downloading them during normal application startup or
CI.

## Corpus classes

| Kind | Example | What it validates |
| --- | --- | --- |
| `raw-room-hh` | PokerStars or iPoker text histories, including local checked-in fixtures | The room-specific native parser, followed by fpdb's normal hand pipeline |
| `normalized` | PHH records | The generic adapter/model/database path; it does not exercise a room parser |

Keep raw room histories and normalized datasets in separate entries. A PHH
record cannot prove that a native parser still recognizes a room's text format.
Only register external data when the source, version, checksum, attribution,
license or download terms, and known data limitations can be reviewed. If a
dataset contains material whose terms are unclear, do not mirror or register it.

The initial external entry is `phh-dataset-v4`: a 4.3 MiB version-pinned PHH
archive from [uoftcprg/phh-dataset](https://github.com/uoftcprg/phh-dataset),
whose v4 release describes the included 10,000 Pluribus hands, 83 WSOP hands,
and small historical examples. Its SHA-256 and source metadata are in
[`tools/corpus/manifest.toml`](../tools/corpus/manifest.toml). The archive
contains normalized PHH records, not native room histories. The upstream
README identifies the dataset and its sources; its repository states the MIT
license. See the [v4 release](https://github.com/uoftcprg/phh-dataset/releases/tag/v4),
[upstream README](https://github.com/uoftcprg/phh-dataset/blob/v4/README.md),
and [upstream license](https://github.com/uoftcprg/phh-dataset/blob/v4/LICENSE)
before redistributing or using the records outside local validation.

No external raw-room archive is registered yet because no redistributable source
with clear terms has been vetted. Existing native parser fixtures stay in the
repository as a local, non-downloadable `raw-room-hh` entry,
`fpdb-native-fixtures` (`tests/fixtures` and `regression-test-files`); source
terms remain attached to each fixture and its test. The PHH fixtures in
`tests/fixtures/phh` are the local `normalized` entry `fpdb-phh-fixtures`.
For local entries, empty SHA-256 and zero archive sizes mean no archive exists,
and their `source_urls` are `repository:<path>` directories; a hand count of
zero means it is not inventoried and must not be read as an empty corpus.

## Commands

Run from the repository root:

```bash
uv run python -m tools.corpus.fetch --list
uv run python -m tools.corpus.fetch --list --tag normalized
uv run python -m tools.corpus.fetch --list --site PokerStars
uv run python -m tools.corpus.fetch phh-dataset-v4
uv run python -m tools.corpus.fetch --verify phh-dataset-v4
uv run python -m tools.corpus.fetch --remove phh-dataset-v4
```

Listing reads only the checked-in manifest. It never contacts a data host.
Fetched archives and extracted files live under `.cache/fpdb-corpus/`, which is
ignored by Git. Set `FPDB_CORPUS_CACHE` or use `--cache PATH` to select another
cache location. `--remove ID` deletes only data with an fpdb cache marker.

The downloader prints compressed and extracted sizes before a large download.
An entry above 50 MiB of extracted data requires the explicit `--yes` flag,
allowing scripts to opt in deliberately. CI and application startup do not run
the downloader.

## Safety and verification

External archives are untrusted. Fetching checks the exact byte count and
SHA-256 before extraction, and writes to a staging directory before atomically
publishing the result. Extraction rejects absolute paths, `..` traversal,
platform-specific path separators, links, special files, encrypted ZIP members,
too many archive entries, and unreasonable expansion. Only poker data and
documentation suffixes such as `.phh`, `.txt`, `.json`, and `.md` are exposed;
code and executable files are skipped. The cache marker records each extracted
file's hash so `--verify` can detect missing, altered, or unexpected files.

Downloads use HTTPS and never accept a checksum mismatch. The current small
PHH source does not need resumable transfers. If a future large corpus is
registered, add range-resume support only when its source reliably supports it.

## Adding a corpus

Add a `[[corpus]]` record to `tools/corpus/manifest.toml`. Give it a stable ID,
type, format, upstream URL, immutable version or commit, SHA-256, compressed and
unpacked sizes, estimated hand count, game and cash/tournament coverage,
expected parser/adapter, license and terms, source citation, anonymization
status, extraction details, caveats, and tags. External sources must use HTTPS
and one of the supported archive formats (`zip`, `tar`, `tar.gz`, or `tar.xz`).
Use `kind = "normalized"`
for exchange records such as PHH and `kind = "raw-room-hh"` for native room
histories. Entries with `archive_format = "none"` describe checked-in test data
and are not downloadable.

Keep tiers explicit in `tags`: `tiny` and `ci` are suitable for default test
selection, while `extended`, `large`, and `manual` require deliberate opt-in.
Do not add multi-gigabyte corpora to default CI. The corpus runner below
consumes IDs from this registry; the registry itself remains available for
normal test runs.

## Running a corpus through the parsers

`tools.corpus.run` (#384) passes every hand of a registered corpus through the
parser its kind calls for — a native history through its room's converter, a
PHH record through the PHH adapter. By default it opens no database; the
`--import-db` stage below opens a throwaway one. It reads the repository's
`HUD_config.xml` from a temporary copy, never your own fpdb configuration.
Each hand becomes one *case* of the report:

| Status | Meaning | Categories |
| --- | --- | --- |
| `read` | the parser built the hand; its semantic `digest` is recorded | |
| `skipped` | the parser deliberately leaves it out | `skipped`, `unsupported`, `summary-file`, `no-hands`, `unknown-room` |
| `rejected` | the parser refused it, or crashed | `partial`, `parse-error`, `malformed`, `crash` |

`crash` is an exception the converter did not expect: an fpdb bug rather than a
bad source hand. A native converter stops at a crash, so the hands after it in
that file are not reached. The PHH adapter records it on the hand it was building
and goes on with the next one; `malformed` and `partial` are left to the hands it
refuses on purpose. `--verbose` prints the traceback.

## The import and round-trip stages

Two optional stages deepen each `read` case and record their outcome on it.
Both are off by default, so a plain run keeps its old report bytes.

`--import-db` imports every selected file into **one throwaway SQLite
database** through the real Importer — the same path Bulk Import takes — then
verifies each read hand against it. The database lives in a temporary
directory that is removed when the run ends; your own database is never
opened. Because the database is shared by the whole run, a hand present in two
files is detected as a duplicate on its (site, hand id) key. The outcome is
recorded in the case's `import` field:

| Outcome | Meaning |
| --- | --- |
| `ok` | stored with the players and actions the parser saw |
| `duplicate` | the (site, hand id) key was already stored from an earlier file |
| `missing` | no `Hands` row for the hand |
| `count-mismatch` | stored, but with other player or action counts |
| `error` | the Importer refused the file or the run crashed |

`--round-trip` exports each read hand to PHH, re-imports it and compares the
two hands semantically. The outcome is recorded in `roundtrip`, with the first
difference or the refusal reason in `roundtrip_detail`:

| Outcome | Meaning |
| --- | --- |
| `match` | the re-imported hand means the same thing |
| `divergence` | a semantic difference; `roundtrip_detail` names its field, street, player and amounts |
| `unsupported` | the exporter refuses the hand (rake, tournaments, run-it-twice, variants PHH cannot carry) |
| `refused` | the exported PHH is refused by the importer (out-of-turn actions, pot inconsistencies, blind structures) |
| `error` | the exporter or the re-importer crashed |

A native hand is compared with `compare_native_round_trip`, which normalizes
what PHH cannot carry — absolute seat numbers, the button position, the start
time's timezone, the payment order — and compares amounts numerically, so
`2` and `2.00` are the same money. A PHH hand is compared with the strict
`compare_hand_semantics`, both hands coming from the same adapter. Divergences
and refusals are findings about fpdb's own modeling, not about the source
hands: they are the cases to triage first.

Both stages are deterministic: the same input gives the same report bytes, and
the stage outcomes take part in the baseline comparison (`import`,
`roundtrip`, `roundtrip_detail` are compared fields; `import_detail` is not,
since database error text varies by platform). Reports carrying stage outcomes
are schema 2; the runner still reads schema 1 baselines.

```bash
uv run python -m tools.corpus.run --baseline tools/corpus/baselines/tiny.json --import-db --round-trip
```

## Cases and replay

A case id names one hand: `CORPUS:FILE#INDEX`, where `FILE` is relative to the
repository (local entries) or to the corpus cache (downloaded ones), and
`INDEX` counts the file's hands from 1 in the order its parser splits them.
The report also records the room's hand number, or a PHH hand's table name.
The same id is a selection, so it replays exactly that case:

```bash
uv run python -m tools.corpus.run --corpus fpdb-phh-fixtures
uv run python -m tools.corpus.run --corpus fpdb-native-fixtures:regression-test-files/cash/Stars --limit 20
uv run python -m tools.corpus.run --corpus 'fpdb-native-fixtures:tests/fixtures/hands/ipoker/cash_modern.txt#2'
uv run python -m tools.corpus.run --corpus phh-dataset-v4 --output reports/corpus/phh.json
```

For private exports outside the checkout, `--directory` scans native TXT/XML
files recursively in stable order. It reads files without modifying them and
does not follow symlinks. Reports use stable opaque file references to keep
private filenames and absolute paths out of shared output. Runs are parse-only
by default; optional stages use the disposable database and replay pipeline:

```bash
uv run python -m tools.corpus.coverage --directory "/path/to/hand-histories"
uv run python -m tools.corpus.run --directory "/path/to/hand-histories"
uv run python -m tools.corpus.run --directory "/path/to/hand-histories" --import-db --replay --stats
uv run python -m tools.corpus.run --directory "/path/to/hand-histories" --site PokerStars
```

Private runs cannot create or update a public baseline. A folder with no
supported native files fails with an explicit diagnostic. Only a manually
reviewed, minimized, redacted and rights-cleared fixture belongs in Git.

`--corpus` takes `ID`, `ID:PATH` (a file or directory of it) or `ID:FILE#INDEX`,
and repeats. `--limit N` keeps the first N files of each selection, in name
order. A downloaded corpus must be fetched first; it is verified against its
checksums before it runs. `--verbose` keeps the converters' logging, with the
traceback of a crash.

`--output` writes the JSON report: one case per line, sorted, with no timestamp
or absolute path, so the same input gives the same bytes. A stored report is a
baseline. `--baseline FILE` compares the run with it and exits 1 on a
regression — a case whose status got worse or that disappeared — or a change —
same status, but another digest, category, hand number or parser. Improvements
and new cases are listed and pass.

A run without `--baseline`, whatever its selection, exits 1 when a case is
`rejected/crash` or when `--stats` finds a broken invariant: neither needs a
baseline to be worth a look. The report is written first, and the summary lists the crashes
before the other rejected cases. Hands that are `malformed`, `partial`,
`parse-error` or skipped do not fail it, and neither do the outcomes of the
import, round-trip, PokerKit and replay stages or a statistics query that
failed: only a baseline tells whether they are new.

Without `--corpus`, a run with `--baseline` takes its selection from the baseline:

```bash
uv run python -m tools.corpus.run --baseline tools/corpus/baselines/tiny.json --import-db --round-trip
uv run python -m tools.corpus.run --baseline tools/corpus/baselines/tiny.json --import-db --round-trip --output tools/corpus/baselines/tiny.json
```

The second command refreshes the baseline after an intended change; review its
diff like any other, and keep the stage flags the stored baseline was written
with — a run without them changes every case. `tools/corpus/baselines/tiny.json`
covers `tests/fixtures/hands` and the PHH fixtures, with both stages on. The
runner is not part of the pytest suite, which only tests the runner itself on a
few fixtures. The *Corpus regression* workflow runs it on demand (Actions ▸
Corpus regression ▸ Run workflow) against a baseline and keeps the fresh report
as an artifact, and once a week runs the full committed corpora with both
stages — see the tiers below.

### Resuming an interrupted run

While a run is in flight, its `--output` file is a checkpoint: `--resume FILE`
skips the files it completed and writes the full report.

```bash
uv run python -m tools.corpus.run --corpus phh-dataset-v4 --limit 5000 --seed 42 --round-trip --output reports/corpus/phh.json
uv run python -m tools.corpus.run --resume reports/corpus/phh.json --output reports/corpus/phh.json
```

Without `--corpus`, the resumed run takes its selection, sampling and stages
from the checkpoint. With `--corpus`, repeat every option of the first run.
A `--site` or `--parser` run is recorded as the files it selected: resume it
without those options.

A resume continues the same run or is refused. The checkpoint's whole header
must match: selection, limit, sampling, stages, corpus version and checksum,
report schema, fpdb commit, Python version and platform. A mismatch exits 2
before any corpus file is read, names each difference and leaves the checkpoint
untouched. A completed report follows the same rule. So does a file from a
runner older than schema 7: it does not record its stages and cannot be resumed.

A checked-in corpus has no checksum and the parsers run from the working copy,
so `environment.worktree` also records a digest of the uncommitted changes to
tracked files (`null` when there are none, `unknown` when git cannot tell).
Changing, committing or reverting them between the two runs is a mismatch.
The run's own `--output` and `--resume` files, `tools/corpus/baselines` and
`.DS_Store` files are left out. Untracked files, installed package versions, and
runs where git cannot tell are not checked.

`--import-db` and `--stats` runs cannot be resumed: their import stage is one
batch over all the files.

### Memory use on large corpora

The cases of a run live in a temporary SQLite file, never in memory: they are
stored in small batches as they are parsed, then the totals, the report and the
baseline comparison read them back one at a time. `--resume` and `--baseline`
files are streamed too, as long as they keep the one-case-per-line layout the
runner writes; a report reformatted by another tool still loads, but whole.
Plan for disk space instead: the temporary directory holds the cases, those of
the baseline, and one more copy while the report is written. Point `TMPDIR` at a
real disk where `/tmp` is kept in memory, as on some Linux systems.

`peak_memory_bytes` in the report's `metrics` is measured after the cases are
serialized, so it covers that step. The report then replaces the checkpoint in
one step, so a failed write leaves the checkpoint resumable.

What still grows:

- the list of files, about 1 KB per file;
- the hand names of a `.phhs` file, about 100 bytes per hand: the PHH reader
  remembers them to refuse a name declared twice;
- a native history, which its converter loads whole: the bound is the largest
  file, not the corpus;
- `--import-db`, `--replay` and `--stats`: they derive each hand's statistics, and
  the native evaluator (pypoker-eval 1.3.6) leaks a little on every call, about
  100 KB per hand measured on a hold'em import. `--stats` also loads every
  `HandsPlayers` row. Split very large corpora when using these stages.

## Test tiers

The #384 CI strategy separates three tiers. This section records what each one
validates and what it does not; the policy status is decided in the
stabilization sequence and tracked on #384.

| Tier | Trigger | Selection | Stages | Gate |
| --- | --- | --- | --- | --- |
| 1 — tiny fixtures | pull_request — **deferred** | the `tiny.json` baseline selection | import + round-trip | baseline comparison |
| 2 — sampled external | manual workflow dispatch, optional | 500 seeded, stratified PHH hands | import + round-trip + replay + stats | sample baseline |
| 3 — full committed corpora | schedule, weekly | every file of both committed corpora | import + round-trip + replay + stats | no parser crash, no broken invariant, report artifact |

**Tier 1 — tiny committed fixtures in normal CI — deferred.** Would validate
every hand of `tests/fixtures/hands` and the PHH fixtures through the parser,
the throwaway-database import and the PHH round-trip, compared against the
stored `tiny.json` baseline: regressions and changes fail the run. Does not
validate anything outside that selection — no `regression-test-files` cash or
tournament directories, no downloaded corpora, no stats or replayer. Deferred
under the #1068 pull-request CI budget policy; the deferral and its rationale
are recorded on #384, to be revisited when runner provisioning stabilizes.

**Tier 2 — sampled external corpus — available on manual dispatch.** Select
*Also run the tier-2 seeded external PHH sample* in the *Corpus regression*
workflow. It fetches `phh-dataset-v4`, then checks its committed 500-hand
seeded and stratified baseline through import, PHH round-trip, replay and stats.
It gates regressions in that sample and does not validate the unsampled hands.
The selection and seed are recorded in
`tools/corpus/baselines/phh-sample.json`.

**Tier 3 — full committed corpora, weekly — this workflow.** Validates every
hand of `fpdb-native-fixtures` and `fpdb-phh-fixtures` through the parser, the
throwaway-database import, PHH round-trip, replay and stats, once a week, keeping
the report as an artifact, also when it fails. It fails on a parser crash
(`rejected/crash`) or a broken statistical invariant only: no baseline covers the
full selection yet, so divergences, refusals and stage errors are recorded, not
failed — triage them from the artifact. Does not validate downloaded external corpora
(the job uses no network), or apply regression gating until a full-corpus
baseline exists.

## Parser coverage matrix

`tools.corpus.coverage` (#386) inventories what the registered local
`raw-room-hh` corpora actually exercise. It parses every hand with its room's
converter — the same selection, file-walking and error classification as the
runner — and aggregates a per-parser matrix: files, hands, accepted and
rejected counts, variants, bases, limits, ring/tournament kinds, currencies,
and the first and last hand dates, plus a per-year histogram. Registered
parsers with no fixture at all are listed separately.

```bash
uv run python -m tools.corpus.coverage --output reports/coverage.json
uv run python -m tools.corpus.coverage --markdown docs/parser-coverage.md
uv run python -m tools.corpus.coverage --site iPoker --limit 50
uv run python -m tools.corpus.coverage --parser PokerStarsToFpdb
```

`--parser` accepts the converter's class name (`PokerStars`) or its module
name (`PokerStarsToFpdb`). `--min-hands N` sets the threshold below which a
parser is reported as weak (default 20). The gap report answers the coverage
questions of #386: parsers with no local fixture, weak coverage, no tournament
hand, Hold'em only. Files whose path names no known room directory are listed
as unattributed — currently the televised `TheBigGame` hands and the
`unsupported-sites` samples, which no parser claims.

The generated [parser coverage matrix](parser-coverage.md) is committed and
must be regenerated whenever fixtures change; its header carries the exact
command. The JSON output is the machine-readable form of the same matrix.

The per-category view of the same evidence — PHH import/export/round-trip,
PokerKit oracle, native corpus, replay and stats support for each of the 29
canonical game categories — is the [capability matrix](capability-matrix.md)
generated by `tools.capability_matrix` (#380).

## Selecting corpus data by site or parser

The coverage tool can emit runner selections for one site or parser. The
runner also accepts those selectors directly:

```bash
uv run python -m tools.corpus.run --site iPoker
uv run python -m tools.corpus.run --parser PokerStarsToFpdb
uv run python -m tools.corpus.run --corpus fpdb-native-fixtures --site iPoker --round-trip
uv run python -m tools.corpus.coverage --emit-selections --parser PokerStarsToFpdb
uv run python -m tools.corpus.coverage --emit-selections --site iPoker
```

The selectors accept a site name or parser class/module name. They resolve to
explicit `CORPUS:PATH` entries in the report, so each run remains reproducible
and can be compared with its stored baseline. They scan all local raw room
corpora by default; repeat `--corpus ID` to restrict the search. Sampling flags
are not combined with site/parser selectors; pass an explicit corpus selection
to the normal sampling options when sampling is needed.

## Format eras and parser mapping (manifest schema v2)

Schema v2 of `tools/corpus/manifest.toml` adds three optional fields to a
`[[corpus]]` entry; schema v1 entries keep loading unchanged.

- `expected_parser` names the converter class a raw archive feeds, for
  example `PokerStarsToFpdb`. Multi-site local entries describe their mapping
  in the coverage matrix instead.
- `languages` lists the languages the histories are written in.
- `eras` models a room's historical format eras independently, each with an
  `id`, a `label`, an optional `date_range` and `notes`:

```toml
[[corpus.eras]]
id = "legacy-2008-2012"
label = "Legacy client"
date_range = "2008-2012"
notes = "pre-rebrand format; summary lines differ"
```

Era boundaries must follow observed format changes of the room's client, not
arbitrary dates. Era ids are unique within an entry and match
`[a-z0-9][a-z0-9-]*`. The coverage matrix reports the observed hand-date range
and per-year histogram per parser, which is the evidence for where era
boundaries actually lie and which eras are untested.

## Promoting a corpus failure into a regression fixture

When a corpus run discovers a genuine fpdb bug:

1. Reproduce the specific failing hand with its case id
   (`--corpus 'CORPUS:FILE#INDEX'`).
2. Determine whether the source hand is valid; a malformed source is not an
   fpdb bug.
3. Minimize and redact the hand where appropriate — remove player names and
   identifying details the parser does not need.
4. Add a focused regression fixture if redistribution and project policy
   permit, under the room's fixture directory.
5. Reference the source corpus id and the bug or PR in the fixture metadata or
   nearby documentation, so the fixture's provenance stays traceable.

Large or player-identifiable archives are never committed to the repository
blindly: external archives stay registry entries downloaded on demand, and
only small reviewed fixtures enter Git.
