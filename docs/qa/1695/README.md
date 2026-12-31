# First-use certification preparation

This is an on-demand recording protocol for #1695 and #2055. Native results
remain unverified until an operator records the actual packaged routes.

## Runs

Use v3.11.1 and a separately identified candidate. Record the archive name,
published and observed SHA-256, byte count, commit and build provenance,
packager, signing and quarantine status, OS build, architecture, CPU, RAM,
storage, desktop, display scaling and locale alongside each attempt. Keep
source builds, upgrades, warm restarts and launcher-assisted runs separate.

Use a fresh disposable OS account or VM snapshot and synthetic histories for
each attempt. Run the old release alone in its disposable environment. Preserve
OS security prompts and record blocks, assistance, corrections, cancellations,
unexpected prompts, XML edits and terminal commands. Check actual configuration,
database and log destinations. Do not use personal histories or live clients.

Test Windows 11 x64 with Explorer and 125% scaling, macOS Apple Silicon with
Finder and normal quarantine, and Ubuntu LTS x64 with each Linux packager.
Record X11 and XWayland separately. Do not infer native Wayland or Intel macOS
support. Record download and build-selection time separately from T0, when the
archive is available. Perform at least five independent clean technical trials
per package and route. Keep voluntary novice observations separate, with prior
experience and assistance recorded. Preserve the first failure before retrying.

Start two independent routes at T0, ending at the correct Replayer decision
or the permitted HUD on the intended table. Verify Hero, distinct stored
hands and displayed identity. Include polling, parsing, persistence and paint
in elapsed time. Only the recorded wait for delivery of a completed hand may
be deducted from the HUD target. Report raw elapsed time as well. Test single
and multiple rooms, missing and unreadable folders, aliases, disabled rooms,
skipped setup, explicit configuration paths and restart/reimport. For automatic
import, append a synthetic hand in two writes and check that no partial hand
appears. Record actual detection separately from simulated detection.

## Local scoring

Record one JSON object per line, using a unique attempt ID. The following
example is synthetic and provides no native certification evidence.

```json
{"version":1,"attempt_id":"synthetic-01","os":"Windows","build":"synthetic","route":"hud","status":"complete","launch_start_seconds":100,"seconds":{"install":100,"launch":114,"import":179,"hud":310},"external_wait_seconds":11,"identity":{"hero":true,"hands":true,"table":true},"layouts":{"eligible":20,"resolved":19}}
```

Record additional provenance and observations in a local companion sheet keyed
by attempt ID. Use `replay` as the route and `identity.replay` for the expected
hand and decision check on the replay route. All seconds in `seconds` are
cumulative from T0. Launch is scored from `launch_start_seconds` to responsive
menus. Omit unknown measurements or identity checks. Mark interrupted and failed
attempts explicitly and retain them in the input. A zero eligible layout count
is unverified. Count all predeclared eligible layouts, including missed scans.

Run `python tools/first_use_benchmark.py attempts.jsonl` locally. The report
groups by OS, build, route and milestone and includes state counts, median and
range. HUD medians retain raw time. Target misses and failed identity checks are
separate. Installation is measured without a target outside Windows. Missing
evidence remains unverified. Review functional failures and assisted attempts
alongside the timing summary before making any certification decision.

The synthetic setup diagnostic remains available through
`QT_QPA_PLATFORM=offscreen python tools/benchmark_desktop_setup.py`. It uses
stubbed detection and disposable SQLite profiles and does not certify native
installation, replay or HUD behavior.
