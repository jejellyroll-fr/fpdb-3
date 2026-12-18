# #977 certification harness

The scripts that produced every measurement cited in
`docs/issues-977-ux-acceptance-certification.md`, so the certification can be
re-run from a fresh checkout instead of trusted.

The committed screenshots in `docs/issues-977-captures/` are a **curated subset**.
This directory is what makes the rest reproducible: run the scripts and you get the
full matrix, the geometry manifest, the keyboard walk and the text-fit numbers.

## Revisions

Each script measures the worktree named by `QA977_TREE`: it puts that tree on
`sys.path` **and changes into it**, so that tree's code, config and `locale/` are
used no matter which directory the script is run from. (The chdir matters:
`Configuration.Config(file="HUD_config.xml")` resolves the file against the current
working directory and silently falls back to defaults when it is absent.) Three
revisions were compared:

| label | revision | how to obtain |
| --- | --- | --- |
| before | `fb3f3af27` | `git worktree add <dir> fb3f3af27` — first parent of the #1170 merge, the pre-#1170 layout |
| merge | `3c1f0dd61` | `git worktree add <dir> 3c1f0dd61` — the #1170 merge commit, so the A/B isolates #1170 |
| current | `1727fb302` | `git worktree add <dir> origin/development` |

`before` and `merge` are adjacent commits, so `before → merge` is exactly #1170.

In every worktree, first:

```
python tools/compile_translations.py
```

Without it the French runs have no catalogue and every audit reports NOT VERIFIED.

## Environment

| variable | meaning | default |
| --- | --- | --- |
| `QA977_TREE` | repository/worktree path to measure | `.` (the current directory) |
| `QA977_THEME` | qt-material theme | `dark_teal.xml` (also `light_blue.xml`) |
| `QA977_LOCALE` | UI language | `en` (also `fr_FR`) |
| `QT_SCALE_FACTOR` | device pixel ratio; `2` is the HiDPI run | unset (1) |
| `QA977_HANDS` | comma-separated subset of `nlhe6max,plo,mtt,mixed` | all four |
| `QA977_HUD` | `1` enables the dynamic HUD before capturing | unset |
| `QA977_EXPAND` | `1` expands the pre-#1170 form (no-op on the icon cluster) | unset |
| `QT_QPA_PLATFORM` | must be `offscreen` | — |

`QA977_TREE` defaults to the current directory, and every script changes into it, so
no absolute path is baked into any script and the scripts can be run from anywhere.
Output directories are always an argument, never a fixed path; a relative output
directory is resolved against the directory the caller ran from, not against the
tree. Run the scripts from this directory (or any other) with `QA977_TREE` pointing
at the worktree under test:

## Scripts

### `capture.py` — the capture matrix and geometry manifest

```
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen \
QA977_THEME=dark_teal.xml QA977_LOCALE=en \
  python docs/issues-977-harness/capture.py <outdir>
```

Writes `<case>.png` (whole window), `<case>--controls.png` (the review controls at
native resolution) and `manifest.json` — one record per case with window, canvas,
pane and control geometry, `control_sizes`, `same_row_as_streets` and `overflow_px`.
Appends to an existing manifest, so variants accumulate in one directory.

Cases are `<hand>-<size>-tags<N>-<inspector>`, with `-formopen` / `-hud` suffixes
when those flags are set. 48 cases per variant with all four hands.

### `keyboard.py` — Tab order and keyboard activation

```
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen QA977_LOCALE=en \
  python docs/issues-977-harness/keyboard.py
```

Walks focus with Tab alone from the window and prints every stop, then activates
each review control with the keyboard only and reports the effect (bookmark marked,
review status, editor visible, list open). It marks the hand first: note and
reviewed are disabled until the hand carries a bookmark, by design.

Sends a full press **and** release. `QAbstractButton` fires Space on the release and
Return on the press, so a press-only probe reports false negatives.

### `footprint.py` — editor footprints

```
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen \
  python docs/issues-977-harness/footprint.py
```

Prints the canvas at rest, with the tag picker open, with the note editor open
(including its geometry) and after each closes; on the pre-#1170 tree also with the
form expanded and folded again. This is the "opening tag picker never persistently
reduces canvas size" measurement.

### `textfit.py` — text fit and row overflow

```
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen QA977_LOCALE=fr_FR \
  python docs/issues-977-harness/textfit.py
```

For every visible button, prints the text, the width it has, the width its text
needs, and whether it is clipped; then the rightmost control edge against the window
width. It also asks for widths below the window minimum and prints what the window
actually did, which is how the 900×620 minimum was established.

## `measurements.json`

The manifest the report cites, for the core variant (dark_teal, English, dpr 1, all
four hands) on all three revisions: 144 records with `canvas`, `pane`,
`control_sizes`, `same_row_as_streets`, `overflow_px`, `window`, `dpr` and `png_size`.
Regenerate it by running `capture.py` into three directories and trimming each
`manifest.json` to these fields; the full per-case manifests are produced by the
script itself.

## Lint scope

These scripts are **not** in CI's lint or type-check scope, and that is deliberate:

- `ruff` runs as `ruff check fpdb_3_legacy fpdb tests tools` (`.github/workflows/ci.yml`,
  quality job) plus a named list of modernized modules — `docs/` is in neither.
- `pyright` includes only `fpdb`, `tools/prepare_briefcase_resources.py` and
  `tools/todo_inventory.py` (`pyproject.toml` `[tool.pyright] include`).
- `mypy` is run on `fpdb_3_legacy fpdb` only.

They were therefore linted by hand with the pinned version and pass clean:

```
uvx ruff@0.17.8 check docs/issues-977-harness/     # All checks passed
uvx ruff@0.17.8 format --check docs/issues-977-harness/
uvx pylint@3.3.9 --rcfile=.pylintrc docs/issues-977-harness/*.py   # no findings
uvx bandit@1.8.6 -r docs/issues-977-harness/                        # no issues
```

(Pylint's `import-error` on `PySide6`/`fpdb_3_legacy` appears only when it is run
outside the project environment, as `uvx` does; Codacy resolves them and does not
count them.)

Three structural rules are exempted inline with reasons rather than refactored away:
`PLR0915` on `capture.main` and `C901`/`PLR0915` on `keyboard.main` — both are linear
probes with one block per measurement step; and `wrong-import-position` at module
level in all four scripts, because the Qt and `fpdb_3_legacy` imports must follow the
`sys.path`/`os.chdir` setup that selects the tree under test. The `importers` list in
three scripts is load-bearing, not unused: `Importer.__del__` closes the database
connection it was given, so the importer must stay referenced while the database is
in use.

## What is deliberately not committed

The 1.4 GB of raw captures. `docs/issues-977-captures/` holds the curated subset that
the report quotes; everything else is regenerated by `capture.py` into a directory of
your choosing.
