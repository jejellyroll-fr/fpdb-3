# #977 UX acceptance — certification of the #1170 review controls

Certification of the compact annotation cluster that #1170 merged as `3c1f0dd61`,
against the "Reopened: UX acceptance follow-up (2026-12-15)" additions to #977.
No product code was changed: this is evidence for the maintainer UX review that
#977 says completion requires.

## Revisions compared

| Label | Revision | Why |
| --- | --- | --- |
| **before** | `fb3f3af27` | first parent of the #1170 merge commit — the pre-#1170 layout, reconstructed by checkout, not simulated |
| **merge** | `3c1f0dd61` | the #1170 merge commit itself, so the A/B isolates #1170 and nothing else |
| **current** | `1727fb302` | current `origin/development`, to confirm nothing moved the controls after #1170 |

`before` and `merge` are adjacent commits, so `before → merge` is exactly #1170.
An earlier draft of this report compared `before` against *current development*
and reported a 14.1 % pixel change with three measurement shifts on the session
viewer. That comparison was **confounded**: current development contains many PRs
merged after #1170. The exact A/B below clears #1170 of it — see "Reports".

All captures come from one harness (committed in `docs/issues-977-harness/`,
byte-identical for each tree), run from inside each tree so that tree's code,
config and `locale/` are used. `tools/compile_translations.py` was run in every
worktree first; without it every audit reports NOT VERIFIED for want of a French
catalogue. Real `GuiReplayer` on real imported fixture hands in a throwaway SQLite
database; nothing mocked. Themes via `ThemeManager.set_qt_material_theme`, language
via the same gettext install the app uses at startup, HiDPI via `QT_SCALE_FACTOR=2`
(verified: the manifest records `dpr=2.0` and a 1800×1240 png for a 900×620 window).

Capture matrix: 4 hand families (6-max NLHE, PLO, MTT, mixed game) × 3 sizes
(compact 900×620, normal 1400×900, large 1800×1080) × 2 tag counts (0, 3) × 2
inspector states (open, collapsed) = 48 cases per variant, in dark_teal and
light_blue, English and French, at dpr 1 and dpr 2, plus a dynamic-HUD-on variant
and a before-only "form expanded" variant. 216 captures measured in total; the
curated set is in `docs/issues-977-captures/`.

## Verdict per acceptance line

### 1. Before/after captures at compact, normal and HiDPI, zero and multiple tags, inspector open and collapsed — **PASS (measured)**

48 cases per revision, all three revisions, all variants. Every named combination
exists as a png in `docs/issues-977-captures/` (`before-*` / `after-*`) and as a
record in the harness manifest with window, canvas, pane and control geometry.

### 2. No full-width vertical row, no canvas height lost — **PASS (measured)**

| Window | canvas before (form folded) | canvas before (form **open**) | canvas after (icons) |
| --- | --- | --- | --- |
| compact 900×620 | 420 | 420 (already at the 420 canvas floor) | **440** |
| normal 1400×900 | 666 | **420** | **720** |
| large 1800×1080 | 846 | **531** | **900** |

The pane itself:

| | before | after |
| --- | --- | --- |
| width | 880 / 1380 / 1780 px — **full window width** | **152 px** (0 tags) / **180 px** (3 tags) |
| height | 50 px | **28 px** |
| row | its own row (`same_row_as_streets=False`) | **the street-button row** (`same_row_as_streets=True`) |

With the old form expanded the canvas loses 246 px at normal size and 315 px at
large size; the icon cluster instead **gains** 54 px over the folded form. This
reproduces #1170's own table (666 / 420 / 720) exactly, independently.

### 3. Controls target 24–32 logical px, scaled for accessibility — **PASS (measured)**

`control_sizes` is `(28, 28)` for every mark button and `(56, 28)` / `(84, 28)` for
the tag picker with 0 / 3 tags, in every case and every variant — `BUTTON_PX = 28`,
inside the 24–32 target. At `QT_SCALE_FACTOR=2` the logical size stays 28 while the
png doubles (1800×1240 for a 900×620 window), i.e. the controls scale with the
display instead of shrinking.

### 4. Expanded editor optional and controlled; tag picker never persistently reduces canvas — **PASS (measured)**

| state | canvas |
| --- | --- |
| at rest | 1002 × 720 |
| tag picker open | 1002 × 720 (list_open=True) |
| note editor open | 1002 × 720, floating popup `QRect(484, 635, 318, 178)` |
| note editor closed | 1002 × 720, visible=False |

Neither editor takes a pixel of canvas, and the note editor is a bounded 318×178
popover rather than a panel. For contrast, the old form cost 300 px (666 → 420)
when expanded.

### 5. Header overflow at narrow widths and long localizations — **PASS for the review controls; pre-existing defect recorded below**

The street row's rightmost edge is **10 px inside the window in every one of the
216 cases** — both trees, both themes, English and French, dpr 1 and 2, all sizes,
with and without the dynamic HUD. The icon cluster fits at the minimum width in
French.

Two things must be stated plainly rather than folded into a pass:

- **The window cannot go below 900×620.** `GuiReplayer.setMinimumSize(900, 620)`;
  asking for 760 or 700 yields a real 900×620. "Narrower than compact" is
  unreachable by design, so it is not verified because it cannot occur.
- **Pre-existing French clipping in the bottom control row, identical before and
  after.** Measured with `QFontMetrics` on both trees, byte-identical output:
  at 1400 px `Cotes de tous les joueurs` has 145 px and needs 163, `Lecture` 65/67,
  `0.5x` 38/41, `Revue solver...` 96/110; at the 900 px minimum the bottom row
  overflows by **16 px** (rightmost edge 916 of 900) and eight labels clip. The
  before tree reports the same numbers, so #1170 did not cause it. Most of it is
  already accepted debt in `contracts/ui-audit.toml` ("in a 1024x640 window the
  option boxes read 'Hide Car', 'Big blind'…", "'Solver review...' reads 'OLVER
  REVIEW'"). Recorded here as an out-of-scope finding, not fixed.

### 6. Keyboard-only use — **PASS (measured)**

Tab alone, from the window, on a **marked** hand reaches all four controls in
order: `favorite` (stop 1), `tags` (2), `note` (3), `reviewed` (4). Activation by
keyboard only:

| control | key | observed |
| --- | --- | --- |
| favorite | Space | bookmark marked False → True |
| reviewed | Return | review status `'unreviewed'` → `'reviewed'` |
| note | Space | editor visible=True |
| tags | Space | list open=True |

Two caveats that are design, not defects, and that a reviewer should know:

- On an **unmarked** hand only two of the four are Tab-reachable, because `_show()`
  deliberately disables note and reviewed until the hand carries a bookmark
  (`for widget in (self.note, self.note_button, self.reviewed): setEnabled(marked)`).
  Disabled widgets are correctly skipped by Tab.
- My first probe reported note and tags as not activating. That was the probe's
  fault: `QAbstractButton` fires Space on key **release** and Return on key
  **press**, and it sent only a press. With a full press+release stroke all four
  activate. Recorded so the negative result is not mistaken for a defect.

On the before tree, Tab reaches only the "Review" toggle and "Hide Cards"; the
form's controls sit inside a hidden body until toggled.

### 7. Game families, and no collision with header/inspector/#986 — **PASS for layout; behaviour covered by tests**

The 48-case matrix was captured for **four hand families** — 6-max NLHE
(`cash_nl_6max.txt`), PLO (`5card_omaha.txt`), MTT (`tournament_ko.txt`) and a mixed
game (`horse.txt`) — and the pane and control geometry is identical across all
four in every size, tag count and inspector state.

With the dynamic HUD enabled the canvas is 864 px instead of 900 (the HUD status
line takes 36 px) and the icons still sit in the street row at 152–180 × 28 with no
overflow — see `after-dynamic-hud.png`. No collision with the header, the inspector
or the #986 layout.

Cash/tournament previous-next, action controls and autoplay across annotated and
unannotated hands are behaviour, not pixels; they are covered by the repository's
own tests, run on both the merge commit and current development:
`test_hand_review_pane_playback.py`, `test_hand_viewer_new_tag.py`,
`test_hand_viewer_annotations.py`, `test_tour_hand_viewer_annotations.py`,
`test_tag_widgets.py`, `test_review_filter_bar.py`, `test_replayer_autoplay.py`,
`test_hand_review_dialog.py`, `test_hand_review_batch_export.py` — **149 passed** on
each revision. I did not separately re-verify each of those interactions visually.

## Reports (`qa.py reports`, both bundled themes)

Eight screens, 1280×800, on `before`, `merge` and `current`, each theme, plus a
second capture of the merge tree to measure the renderer's noise floor.

**Exact #1170 A/B (`before → merge`): `measurement_changes = {}` on all eight
screens in both themes.** No report measurement moved.

| screen | dark_teal px | light_blue px | same tree twice (noise) dark / light |
| --- | --- | --- | --- |
| graph-viewer | 20 | 393 | 20 / 0 |
| hand-viewer | 428 | 1392 | 91 / 992 |
| opponents-report | 0 | 393 | 0 / 0 |
| ring-player-stats | 56 | 393 | 56 / 0 |
| session-viewer | 0 | 393 | 0 / 0 |
| tournament-graph-viewer | 0 | 102249 | 0 / **102249** |
| tournament-hand-viewer | 384 | 464 | 0 / 20 |
| tournament-player-stats | 0 | 0 | 0 / 0 |

The noise floor is measured, not assumed. The 102 249 px tournament-graph-viewer
difference in light_blue is **identical when the same tree is captured twice**, so
it is render noise on a non-deterministic canvas, not a move — exactly the case the
skill warns about. The hand-viewer difference (1392) sits just above its own noise
floor (992) with zero measurement changes; #1170 did touch the Hand Viewer's
annotations column, so some pixel difference there is intended.

**Confounded comparison, reported for honesty:** `before → current development`
shows session-viewer at 144 457 px (14.1 %) with
`measurement_changes={"content_bottom":[526,537],"pane_bottom":[535,546],"results_height":[460,471]}`.
Because the exact A/B above is empty, that shift comes from PRs merged **after**
#1170, not from #1170. It is out of scope here and worth a look of its own.

## Widget audit (`qa.py audit`, both themes, three languages, two sizes)

The audit is **not deterministic**, so every claim below is backed by a measured
noise floor rather than by a single run.

**Replayer — stable, and improved by #1170:**

| run | new findings | defect kinds | backlog accepted | resolved |
| --- | --- | --- | --- | --- |
| before `fb3f3af27` | 508 | 60 | 204 | — |
| merge `3c1f0dd61` run 1 | 402 | 54 | 184 | `outside_parent` ReplayCanvas |
| merge `3c1f0dd61` run 2 | 402 | 54 | 184 | `outside_parent` ReplayCanvas |
| current `1727fb302` | 402 | 54 | 184 | `outside_parent` ReplayCanvas |

**New defect kinds versus before: 0** in all three. Six kinds disappeared
(4 × `outside_parent GuiReplayer > QPushButton` at 1024×640 — buttons 3 px past the
window — and 2 × inspector tile `low_contrast`), and one backlog entry is now
RESOLVED: `outside_parent QSplitter#replayerSplitter > ReplayCanvas`, the table
canvas spilling 18 px out of its splitter at 1024×640. That is #1170's claimed
"14 px overflow at 1024×640 is gone", confirmed. The audit still exits FAIL on the
402 pre-existing findings; that is the standing backlog, not this change.

**Hand Viewer / Tournament Hand Viewer — no attributable difference:**

| run | new findings |
| --- | --- |
| before run 1 | 59 |
| before run 2 | **63** |
| merge run 1 | 63 |
| merge run 2 | **59** |

The counts **swap between runs on the same tree**. Kinds present in all four runs:
55; present in any run: 63; **run-to-run variation: 8 kinds**. The
`outside_parent … QGroupBox > QComboBox` / "filters hidden" finding that a single
run appeared to attribute to #1170 is present in **all four** runs, on the before
tree as much as on the merge tree (32–36 instances each). It is sampling variation,
not a regression, and I am not claiming it as a defect — nor as clean.

## Out-of-scope findings (seen in passing, not investigated, not fixed)

1. **The canvas title is invisible in `light_blue`.** `_draw_header` paints with a
   hard-coded `QColor("#eef3f7")`. Read with `qa.py crop` on both trees: title pixel
   `(238, 243, 247)` on canvas `(239, 239, 239)` = **1.03:1** contrast (WCAG AA wants
   4.5:1); the second line `(154, 165, 173)` is 2.18:1. Byte-identical colour histograms
   before and after, so #1170 did not introduce it. `before-light-blue.png` and
   `after-light-blue.png` show it.
2. **French clipping and a 16 px overflow in the bottom control row** at the 900 px
   minimum — detailed under acceptance line 5, identical on both trees, largely
   already in the audit backlog.
3. **The session-viewer measurement shift** between `before` and current development,
   attributed above to post-#1170 PRs.

## What offscreen cannot show — NOT VERIFIED

- **Native fonts and native HiDPI.** Everything was rendered offscreen
  (`QT_QPA_PLATFORM=offscreen`). `QT_SCALE_FACTOR=2` proves the layout scales and the
  icons are drawn at 2× (the png is 1800×1240 for a 900×620 window), but it is not a
  real Retina display and says nothing about native font rasterisation.
- **Dark-theme pixels on a real display.** The skill notes the offscreen palette can
  stay light whatever the theme; here dark_teal and light_blue did render differently,
  but only a native session certifies the dark theme and the fonts.
- **Window-manager focus and real key delivery.** Keyboard reach was measured by
  sending synthetic key events offscreen; focus rings, focus-follows-mouse and the
  window manager's own handling are not certified.
- **Real tag-picker and note-editor interaction with a mouse**, and the popups'
  position relative to a real screen edge. Their *footprint* was measured; their
  feel was not.
- **PostgreSQL/MySQL.** All captures used a throwaway SQLite database.
- **Windows and macOS rendering.** One platform (macOS, offscreen) only; no
  cross-platform inference is made.
- **Autoplay across annotated/unannotated hands, previous/next navigation and dirty
  draft settlement as visual behaviour.** Covered by the 149 passing repository tests
  listed above, not re-verified visually.

## Reproducing

The harness is committed in `docs/issues-977-harness/` — four scripts, a README and
`measurements.json` (the 144 records this report cites). Nothing references a
temporary directory: the repository path comes from `QA977_TREE` (default: the
current directory) and every output directory is an argument.

```
# prepare each worktree once (before = fb3f3af27, merge = 3c1f0dd61, current = 1727fb302)
cd <worktree> && python tools/compile_translations.py

# then run the harness from anywhere, pointing QA977_TREE at that worktree;
# each script changes into it, so its code, config and locale/ are what get measured
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen QA977_THEME=dark_teal.xml QA977_LOCALE=en \
  python docs/issues-977-harness/capture.py <outdir>        # 48 cases + manifest.json
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen \
  python docs/issues-977-harness/keyboard.py                # Tab order + activation
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen \
  python docs/issues-977-harness/footprint.py               # editor footprints
QA977_TREE=<worktree> QT_QPA_PLATFORM=offscreen QA977_LOCALE=fr_FR \
  python docs/issues-977-harness/textfit.py                 # text fit + row overflow
python <skill>/scripts/qa.py reports --theme dark_teal.xml --size 1280x800 --out <dir>
python <skill>/scripts/qa.py audit --only replayer --out <dir>
```

See `docs/issues-977-harness/README.md` for every environment variable, what each
script prints, and where the lint scope is configured.

**Verified from the committed copy**, run from a neutral directory (not the harness
directory and not the tree) against the `3c1f0dd61` worktree via `QA977_TREE`:
`footprint.py` reproduced canvas
1002×720 at rest, with the picker open and with the note editor open
(`QRect(484, 635, 318, 178)`); `keyboard.py` reproduced the Tab order
favorite(1), tags(2), note(3), reviewed(4) with all four activating;
`textfit.py` reproduced the French clipping exactly — at 1400 px `Cotes de tous les
joueurs` has 145 px and needs 163, `Lecture` 65/67, `0.5x` 38/41, `Revue solver...`
96/110 with no row overflow, and at the 900 px minimum the rightmost control edge
reaches 916 px of 900, a 16 px overflow; and `capture.py` regenerated 12 cases that
match `measurements.json` on `canvas`, `control_sizes`, `same_row_as_streets`,
`overflow_px`, `dpr`, `window`, `png_size` and pane geometry — 192 field comparisons
across the 12 cases, **0 mismatches**.

Three harness bugs were found and fixed while measuring, and are recorded because they
change what the evidence means: `Importer.__del__` closes the database connection it
was given, so the harness keeps the importer alive; `QAbstractButton` fires Space on
key release, so a press-only probe reports false negatives; and
`Configuration.Config(file="HUD_config.xml")` resolves the file against the current
working directory and silently falls back to defaults when it is absent, so each
script now changes into `QA977_TREE` itself — without that, a script run from any
other directory would measure the wrong configuration and the before/after comparison
would be invalid.
