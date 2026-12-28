# Study Explorer quick start

The Research Browser asks you for a metric, a situation, a breakdown and a
population, and then answers. That is a good tool once you know what you want
to ask. The **Study Explorer** is the other way round: you name the *spot*, and
fpdb runs the seven or eight readings of that spot that are worth having.

Four steps, and none of them is a query:

> **Choose a spot → compare with the field → look at the picture → open the
> hands.**

![The Study Explorer landing page](images/study-wave3-se14-landing.png)

## A study is not a saved query

| | Study | Custom / Advanced Research |
| --- | --- | --- |
| You name | a poker spot | a metric, filters, a breakdown |
| You get | several coordinated panels over one population | one answer |
| Good for | "how do I play single-raised pots as the raiser in position" | "fold-to-c-bet on monotone boards, 40–60bb, last 90 days" |
| Needs | nothing | knowing what you want to ask |

Both read the same engine and the same hands. The Browser is still there, under
**Custom / Advanced Research**, and everything below can be reproduced in it by
hand — the study is the shortcut, not a different truth.

## The spot hierarchy

Studies are filed by where in the hand they happen, not by which statistic they
use:

* **Preflop** — first in, facing an open, the opener facing a 3-bet, squeeze,
  blind defence;
* **Single-Raised Pots** — the raiser and the caller, in and out of position,
  across the streets;
* **3-bet Pots** and **4-bet Pots** — the aggressor and the defender;
* **Database / Population** — the pool you are being compared against.

Two filters decide which hierarchy you see: **Game** (Hold'em, Pot-Limit Omaha)
and **Format** (cash, tournaments). They are not decoration — a study declares
the game and the format it is about, so choosing Pot-Limit Omaha hides the
Hold'em studies rather than running them against Omaha hands. See
[the PLO guide](research-omaha.md) and
[the tournament guide](research-tournaments.md).

## Variables

A study's **variables** are the choices it leaves you: position, the opposing
seat, stake, effective stack, dates. Setting one applies it to *every panel at
once*, which is the whole point — a study is several readings of one
population, and a variable that only moved one panel would break that.

## Finding a study

Search the catalogue for a spot or choose its category. Select a study to
preview its description and availability, then choose **Open study**. Use
**Favorite** to keep a study in your favorites, and **Recent studies** to
revisit a study you opened. A favorite identifies a built-in study and does not
save a named dashboard layout or tag any hands.

The standalone Explorer shown here opens directly to the catalogue and has no
**Browse** or **Guided** tabs. Check the selected study and its filters before
opening it. Return to the Explorer and verify the selection and filters before
continuing. The guided question flow and compact navigation need a final guide
pass when their integrated controls are available.

## Reading the initial view

The dashboard opens on the study's default panel when it is available. If
that panel is unavailable, the dashboard selects an available panel. Opening
an explicitly requested panel requires that panel to be available. The active
panel can also be supplied by a link from Biggest Differences.

The game and format on the landing page describe the catalogue you can browse.
The context you set for an opened study, such as position or dates, narrows its
population. Check the displayed filters and the population evidence before
comparing rates. A study can require a particular game or format; an
incompatible context is explained before opening.

## Hero vs Field

The default comparison is **Hero vs Field**. Each panel answers twice: once
over your decisions, once over everybody else's in the same database, with the
same filters. Choose Hero or Field in the landing context to open a single side.
The two sides differ in whose decisions they are.

The **gap** is your value minus the field's. It is the column that makes the
rest actionable: a frequency on its own is a measurement, and "am I 3-betting
enough" has no answer without a second number.

Before you read a gap as a finding, read
[Reading differences responsibly](reading-differences.md). The field is what
the players in *your* database did. It is not a solution.

## Sample sizes

Every number travels with the sample it came from. A study declares a
minimum for interpreting its results. Check the sample status on each side;
an empty population, a low sample and an unknown count have different meanings.
Zero actions out of a known nonzero population is a valid zero rate. A gap is only as good as the
smaller of the two samples beside it: 60% against 52% is a fact over four
thousand decisions and a coin-flip over nine.

## Cross-filters

Clicking a bar, a matrix cell or a board texture adds a **cross-filter**: a
visible, removable chip that narrows every panel in the study at once, and both
sides of the comparison identically. Click the chip to take it off.

That is how a study goes from "how do I play this spot" to "how do I play this
spot on paired boards, out of position, at 40–60bb" without ever opening a
query builder.

## Source hands

Under every panel is **Source hands**: the hands behind the number, with the
two sides kept apart —

```
[ Your population (296) ] [ Your actions (42) ]
[ Field population (11,880) ] [ Field actions (1,283) ]
```

*Population* is the denominator — every decision the number was computed over.
*Actions* is the numerator — the decisions where the thing actually happened.
Hero hands and field hands are never merged into one ambiguous list.

The field excludes Hero. A named-player filter can therefore leave the field
empty when it identifies Hero. Source hands follow the active panel and its
cross-filters; a focused chart selection can further narrow the hands shown.

Select a hand and press Return or keypad Enter to open it in the replayer.
You can also double-click the hand.

Hole cards are shown only where the database recorded them. Field coverage is
much lower than yours — you always know your own cards, and you only know
somebody else's at showdown — and the pane says so rather than leaving a blank
column to be read as "no cards".

---

## The five-minute tour

This tour uses the deterministic demo workspace
(`python tools/make_demo_workspace.py`). No private hands are needed. The
Study Explorer and panel screenshots show a native macOS session on synthetic
data. Labels and layout can vary with language, theme and window size. These
captures show the standalone version.

**1. Open Research → Study Explorer.**

**2. Open `Biggest Differences vs Field`.** It compares every curated study
panel for you and ranks what it finds.

![Biggest Differences vs Field](images/study-differences.png)

**3. Pick the largest difference.** On the demo corpus the top rows are the
hero's, by construction: the demo hero folds to a flop c-bet far more than the
field does, folds to opens more, and opens the button more. Rows are ranked by
|gap| × the smaller sample, so a large gap over nine hands does not outrank a
moderate one over nine hundred.

**4. Open the study and read the Overview.** For the SRP PFR IP flop study,
the default C-bet versus check panel shows the headline frequency for each population.

![A single-raised-pot study overview](images/study-wave3-se14-overview.png)

**5. Switch to Sizing or Board.** The panels are labelled C-bet sizing and
C-bet by board texture for this study. The same population, read through the axis
that might explain the gap.

![Sizing distribution](images/study-wave3-se14-sizing.png)
![Board texture heatmap](images/study-wave3-se14-board.png)

**6. Cross-filter the spot.** Click the board texture or the sizing bucket that
looks unusual. Every panel follows, both sides of the comparison follow, and the
chip above the panels says what you narrowed to.

**7. Open your source hands.** Your population, then your actions.

![The source hands pane](images/study-wave3-se14-source-hands.png)

**8. Open the field's.** The same filters, the other population. This is the
step that turns "the field folds less here" into "here is what the field
actually did".

**9. Open a hand.** Select its row and press Return or keypad Enter, or
double-click it. The replayer opens on that hand.

At no point did you open Custom / Advanced Research. If you want to — for a
question no study asks — it is one button away, and
[its own quick start](research-quick-start.md) starts there.

## Where to go next

* [Reading differences responsibly](reading-differences.md) — what a gap is and
  is not.
* [Reading the visualizations](study-visualizations.md) — how to read each
  chart.
* [Research for Omaha](research-omaha.md) and
  [Research for tournaments](research-tournaments.md) — the game-specific packs.
* [The Research Browser quick start](research-quick-start.md) — the power-user
  path.

## Reproducing the discovery benchmark

Use a new private directory and two clean checkouts. The commands below create
synthetic hands and a separate PLO river database. No live HUD or personal
database is needed.

```bash
WORK="$(mktemp -d)"
mkdir -p "$WORK/home" "$WORK/tmp"
export HOME="$WORK/home" TMPDIR="$WORK/tmp"
export XDG_CONFIG_HOME="$WORK/home/config" XDG_CACHE_HOME="$WORK/home/cache"
python tools/make_demo_workspace.py --hands 2000 --seed 42 --out "$WORK/demo"
python tools/prepare_study_benchmark.py --demo "$WORK/demo" --output "$WORK/augmented.db3"
python tools/benchmark_study_explorer.py \
  --version "R0=/absolute/path/to/baseline-checkout" \
  --version "R1=/absolute/path/to/integrated-checkout" \
  --database "$WORK/augmented.db3" --config "$WORK/demo/HUD_config.xml" \
  --work-dir "$WORK/standard" --repetitions 20
python tools/benchmark_study_explorer.py \
  --version "R0=/absolute/path/to/baseline-checkout" \
  --version "R1=/absolute/path/to/integrated-checkout" \
  --database "$WORK/augmented.db3" --config "$WORK/demo/HUD_config.xml" \
  --work-dir "$WORK/large" --repetitions 20 --catalogue-size 500
python tools/benchmark_study_explorer.py \
  --version "R0=/absolute/path/to/baseline-checkout" \
  --version "R1=/absolute/path/to/integrated-checkout" \
  --database "$WORK/augmented.db3" --config "$WORK/demo/HUD_config.xml" \
  --work-dir "$WORK/cold-standard" --repetitions 20 --mode cold
python tools/benchmark_study_explorer.py \
  --version "R0=/absolute/path/to/baseline-checkout" \
  --version "R1=/absolute/path/to/integrated-checkout" \
  --database "$WORK/augmented.db3" --config "$WORK/demo/HUD_config.xml" \
  --work-dir "$WORK/cold-large" --repetitions 20 --mode cold --catalogue-size 500
```

The script alternates versions and writes individual observations to
`raw.jsonl` and summaries to `summary.json`. Check the recorded revisions,
database hashes, decision identities and counts before comparing timings. The
benchmark requires the documented 2,000-hand seed-42 demo and all eleven PLO
fixture hands. It rejects counts that differ from the reference even when both
versions agree. A changed fixture requires a reviewed update to the reference.
The larger catalogue contains deterministic copies of study definitions.

These are automated Qt offscreen interactions. Search uses key events, preview
ends at the title paint, and panel timing ends at the status paint. The script
counts SQL reads, dashboard workers, stale results and observed input events.
It does not measure human effort, full application startup or native window
behaviour. Warm mode reuses a worker per version. Cold mode starts a fresh
worker and profile for each observation; OS caches are uncontrolled. The p95
uses the nearest rank for at least 20 observations, and smaller series report
their maximum.
