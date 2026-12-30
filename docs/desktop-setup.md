# Desktop setup

On a newly created desktop profile, fpdb offers an optional appearance choice,
local room detection or manual room setup, and an explicit first import.
The wizard imports through the bulk importer with the HUD and file moves
disabled. The result shows stored, duplicate, partial, skipped and error counts.
Open Hand Viewer to inspect imported hands. The regular site preferences and
Bulk Import remain available for corrections.

Use **Skip setup** to stop automatic prompts. Closing an unfinished new setup
leaves it pending for the next desktop launch. **Help → Desktop setup** opens
it explicitly for any profile. Existing configuration files, including those
selected with `-c`, do not start the wizard automatically. Hidden and
auto-import startup remain non-interactive.

Detected rooms require review. Ambiguous network results can be added manually.
Choose readable history and optional summary folders. A new profile disables
unselected template rooms when saving the selection. Existing profiles retain
their other room settings and aliases. The wizard never starts a live HUD.

## Reproducible benchmark

From a source checkout, run

```sh
QT_QPA_PLATFORM=offscreen python tools/benchmark_desktop_setup.py --screenshots /tmp/fpdb-setup-shots
```

The script creates temporary SQLite databases and profiles, uses the synthetic
PokerStars fixture, and reports elapsed time through a one-hand import and
simulated manual room entries for clean and existing profiles. Screenshots are
optional and contain synthetic names and temporary paths. Offscreen timing
does not measure native installation or human setup time.

For installed Windows, macOS and Linux builds, repeat the clean and existing
profile walkthrough with an isolated database and authorized synthetic export.
Record build, OS, detection result, elapsed time to the first visible hand,
manual corrections and screenshots of each step. Check real client folder
access separately and keep screenshots and paths local. No native installed
build or real client folder was verified by the source benchmark.
