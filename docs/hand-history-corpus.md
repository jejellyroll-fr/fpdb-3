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
that file are not reached.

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
and new cases are listed and pass. Without `--corpus`, the run takes its
selection from the baseline:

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

## Test tiers

The #384 CI strategy separates three tiers. This section records what each one
validates and what it does not; the policy status is decided in the
stabilization sequence and tracked on #384.

| Tier | Trigger | Selection | Stages | Gate |
| --- | --- | --- | --- | --- |
| 1 — tiny fixtures | pull_request — **deferred** | the `tiny.json` baseline selection | import + round-trip | baseline comparison |
| 2 — sampled external | extended CI — **not built** | a seeded sample of downloaded corpora | import + round-trip | sample baseline |
| 3 — full committed corpora | schedule, weekly | every file of both committed corpora | import + round-trip | crash-free completion, report artifact |

**Tier 1 — tiny committed fixtures in normal CI — deferred.** Would validate
every hand of `tests/fixtures/hands` and the PHH fixtures through the parser,
the throwaway-database import and the PHH round-trip, compared against the
stored `tiny.json` baseline: regressions and changes fail the run. Does not
validate anything outside that selection — no `regression-test-files` cash or
tournament directories, no downloaded corpora, no stats or replayer. Deferred
under the #1068 pull-request CI budget policy; the deferral and its rationale
are recorded on #384, to be revisited when runner provisioning stabilizes.

**Tier 2 — sampled external corpora in extended CI — not built.** Would
validate a seeded, reproducible sample of a downloaded corpus (`phh-dataset-v4`
today), so external data gets regression-gated without full-corpus cost. Does
not validate the unsampled remainder. Blocked on the stratified-sampling-with-
seed runner feature (phase 2), a sample baseline, and network fetch in CI.

**Tier 3 — full committed corpora, weekly — this workflow.** Validates every
hand of `fpdb-native-fixtures` and `fpdb-phh-fixtures` through the parser, the
throwaway-database import and the PHH round-trip, once a week, keeping the
report as an artifact. Gates on crash-free completion only: no baseline covers
the full selection yet, so divergences and refusals are recorded, not failed —
triage them from the artifact. Does not validate downloaded external corpora
(the job uses no network), stats or replayer stages, and regression gating
until a full-corpus baseline exists (phase 2).
