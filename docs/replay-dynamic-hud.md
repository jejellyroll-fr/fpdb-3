# The dynamic HUD in the Replayer

What the Replayer draws beside its seats, what it reads to draw it, and the
budgets it holds to
([#986](https://github.com/jejellyroll-fr/fpdb-3/issues/986)). The statistics
themselves are
[point-in-time](replay-point-in-time.md#point-in-time-hud-statistics) (#985); the
frame they belong to is the [replay context](replay-point-in-time.md) (#984). This
page is the third piece: the panel built from those two.

The code is in five files:

| File | What it is |
| --- | --- |
| `fpdb_3_legacy/replay_hud_model.py` | the whole presentation: profiles, blocks, states, formatting -- no Qt, no database |
| `fpdb_3_legacy/replay_hud_layout.py` | where a block goes: rectangles, block sizes, seat slots, and the placement |
| `fpdb_3_legacy/replay_hud_reader.py` | the worker that reads, on its own connection, and the service the window talks to |
| `fpdb_3_legacy/GuiReplayer.py` | the control, the profile selector, the status line, and the paint of the blocks |
| `fpdb_3_legacy/replay_inspector.py` | the section that writes the same panel out in words |

## What is rendered, and where

* **a block beside every seat**, anchored on the seat's own name plate: up to
  `HUD_BLOCK_MAX_ROWS` statistics and the sample they were counted over. The
  profile can name a dozen stats; a block shows the first few and the inspector
  shows them all, because the table is narrow and the seat is what the frame is
  about.
* **the acting seat's contextual panel**, from the frame's immutable context
  (`ReplayContext.hud_for`): a different title (the panel rule's own name, or the
  street), a different colour (`hud_presentation.ROLE_BACKGROUNDS`), and the
  spot's statistics. Every other seat shows its **core** block, and a folded seat
  shows **nothing at all** -- it never inherits the actor's spot, which is the one
  mistake a panel of this kind makes silently.
* **the status line** under the table: the cutoff as a date, the population, the
  profile, the sample, the reconstruction label, and, when there is no number to
  show, the state and the reason. It is the one place a reader and a screen reader
  both get the contract the blocks rest on.
* **the inspector's section**: the same information written out, one line per
  seat, plus the seats the placement had to move off the table (`in this panel`).
  It scrolls between `HUD_SECTION_MIN_HEIGHT` and `HUD_SECTION_MAX_HEIGHT` so a
  nine-seat table cannot squeeze the decision and the history out of the panel.

Placement is `place_blocks` (in `replay_hud_layout`): each block is tried beside
its own name plate on the side facing the table first, then around the seat, then
in its one-line form -- the title and the sample, which is the height that form
reserves -- and finally in the inspector. It stays inside the canvas, below the header, and clear
of the board, the pot, the amounts, and every other seat's plate and cards. A
block that fits nowhere is reported, not drawn somewhere else; when more than half
the seats fit nowhere, the whole panel moves to the inspector and the canvas is
left alone. The felt is deliberately **not** an obstacle: it is the background a
block sits on, and its bounding box is far larger than the ellipse.

## Never on the paint path

A frame's panel is built by `GuiReplayer._hud_sync`, on a step change, a hand
load, a profile change or the control -- never from `paintEvent`. What the paint
does is ask `place_blocks` for the geometry of the view it was handed, which is
arithmetic on rectangles. There is one database read per frame per seat, on a
worker thread with its own connection, and none on the window's.

The service keeps what it has read:

* **generations**: every `begin`, `invalidate` and `stop` moves the generation
  counter; an answer that comes back for an older generation is dropped by the
  window and by the worker (`worker.dropped`), so a seek, a hand change, a profile
  change or a close can never land a stale number in a new panel;
* **the same hand's cache** survives a step within the hand -- a frame asks only
  for the populations it does not already have, so stepping back and forth in one
  hand costs one read per distinct population, not one per frame;
* switching the control off **stops the thread and drops everything**, and no
  read of that hand is repeated when it is switched back on (it re-binds the hand
  and reads again).

States are explicit and never collapse into each other: `loading` (a read is in
flight), `no_sample` (the population has no hand before the cutoff), `unsupported`
(the population cannot state this statistic), `error` (the read failed, with its
reason), `no_cutoff` (the hand has no start time to anchor on) and `refused`.

## Fail closed

The Replayer is a post-session screen ([fair play](fair-play.md)). Before the
first read of a hand the panel asks the Session Guard's own rule
(`session_guard.load_current_session` over the hero's player ids): a session in
progress, a database that cannot say which seats are the user's own, or a guard
that cannot run keeps the panel shut with `refused` and the reason. No room overlay, no window discovery, no global shortcut, no capture and
no IPC: nothing here touches the live HUD's configuration, its consent (#756,
#450) or a running HUD instance.

The historical mode is the only one: "before the hand", never "the current
statistics". There is no silent fallback to a population anchored on now -- a hand
with no start time says `no_cutoff` instead.

## Cost

Measured on macOS (offscreen Qt 6.11, Python 3.13), nine seats, 500 builds:

| What | Median | p95 | Budget |
| --- | --- | --- | --- |
| view model from a finished read | 0.19 ms | 0.45 ms | 4.0 ms |
| placement of nine blocks | 0.088 ms | 0.19 ms | 2.0 ms |
| a population answered from the cache | -- | -- | 0.5 ms |

The p95 is a few times the median on both: a run that lands on a collection pays
for it. Three runs of 500 builds each agreed on the medians to within 0.005 ms.

The budgets are the ones `tests/test_replay_hud_budget.py` asserts (they run with
`-m perf`, on demand). They are advisory: a CI runner sharing its cores measures
the machine. What they are for is the shape of the cost -- the frame is
sub-millisecond for a full table, and the part that could be slow (the read) is not
on it.

## Tests

| File | What it covers |
| --- | --- |
| `tests/test_replay_hud_model.py` | the profile mapping, the actor's spot against every other seat, folded seats, the four states, the header line, the placement (compaction, the inspector, no overlap with any seat), and a whole hand across its streets |
| `tests/test_replay_hud_worker.py` | the worker: superseded answers, the two halves of one frame read in one round trip, a close during a read, a failed read, a fast seek, concurrent imports, and that no connection or transaction is left behind |
| `tests/qt/test_replayer_dynamic_hud.py` | the window on real Qt: the control off by default, the cutoff line, the profile change, the hand change, the seek, the resize, the inspector, and every frame painted for the HUD-off replayer |
| `tests/test_replay_hud_budget.py` | the two frame budgets, and a cached population |

## What this does not claim

* the native rendering and the HiDPI scaling were checked with captured PNGs on
  synthetic data only; a real screen on Windows and on a Retina display was not
  exercised here;
* the reads were measured on SQLite; PostgreSQL and MySQL were not run. The
  statements are the ones `replay_population_sql` builds, which the query engine's
  own tests cover per dialect;
* comparing a reconstruction with the current database ("then against now") is
  deliberately out of this issue's scope.
