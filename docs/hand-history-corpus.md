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
repository as a local, non-downloadable `raw-room-hh` entry; source terms remain
attached to each fixture and its test.
For this local entry, empty SHA-256 and zero archive sizes mean no archive exists;
its hand count is not inventoried and must not be read as an empty corpus.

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
Do not add multi-gigabyte corpora to default CI. The regression runner in #384
will consume IDs and tags from this registry; the registry itself remains
available for normal test runs.
