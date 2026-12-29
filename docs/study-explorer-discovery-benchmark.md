# Study Explorer discovery measurements

Measured revision `551aa8e2944e4aafa3355152dd0dd84f1e65ff02` on macOS-27.0.1-arm64-arm-64bit, Qt 6.11.1, offscreen. The system locale was fr_FR and the widget used English source strings. Python 3.11.15 was used. Each route ran 20 times in one process with a disposable profile. OS caches were uncontrolled.

Times are median / nearest-rank p95 in milliseconds. Browse is the within-revision baseline for Guided. The earlier standalone Explorer has a different navigation contract and was not measured by this script. Wide layouts do not have a Detail-to-Studies return step.

The script checks each reached state and the selected preview after processing events. Wrong turns and stale selections abort the run. SQLite connection attempts also abort it. Steps count the scripted interactions, and scroll changes count scrollbar value changes. These measurements do not measure human task completion or native window rendering.

## Standard catalogue, 1200 × 900

| Route | Startup | Search | Preview | Return | Steps (median) |
| --- | ---: | ---: | ---: | ---: | ---: |
| cash_cbet_ip/browse | 35.8 / 129.2 | 10.8 / 15.8 | 1.0 / 1.1 | — | 2 |
| cash_cbet_ip/guided | 38.6 / 66.4 | 18.0 / 24.9 | 0.2 / 1.4 | — | 3 |
| mtt_open_depth/browse | 29.6 / 69.6 | 9.3 / 12.6 | 0.2 / 0.4 | — | 2 |
| mtt_open_depth/guided | 31.2 / 66.2 | 11.1 / 16.5 | 0.8 / 2.7 | — | 3 |
| plo4_river/browse | 39.4 / 90.7 | 22.7 / 47.7 | 10.7 / 18.0 | — | 2 |
| plo4_river/guided | 33.8 / 116.7 | 32.2 / 44.4 | 7.7 / 13.9 | — | 3 |
| favorite/favorites | 32.5 / 66.3 | 4.9 / 8.2 | 0.5 / 1.1 | — | 3 |

All validated routes had zero wrong turns, stale selections and SQLite connections.

## 500 synthetic studies, 705 × 900

| Route | Startup | Search | Preview | Return | Steps (median) |
| --- | ---: | ---: | ---: | ---: | ---: |
| cash_cbet_ip/browse | 96.1 / 206.2 | 46.8 / 104.8 | 7.6 / 8.4 | 14.2 / 37.8 | 4 |
| cash_cbet_ip/guided | 103.9 / 132.1 | 38.3 / 140.3 | 7.4 / 11.0 | 14.4 / 53.3 | 5 |
| mtt_open_depth/browse | 96.1 / 173.5 | 34.7 / 87.0 | 5.4 / 7.8 | 16.5 / 53.2 | 4 |
| mtt_open_depth/guided | 96.5 / 137.8 | 19.0 / 26.2 | 3.6 / 8.4 | 7.2 / 16.9 | 5 |
| plo4_river/browse | 99.3 / 162.2 | 86.1 / 121.9 | 13.2 / 20.6 | 17.3 / 51.4 | 4 |
| plo4_river/guided | 91.1 / 139.6 | 103.0 / 192.7 | 11.9 / 16.1 | 12.8 / 58.9 | 5 |
| favorite/favorites | 93.4 / 123.1 | 17.6 / 25.1 | 5.3 / 11.2 | 2.4 / 5.8 | 5 |

All validated routes had zero wrong turns, stale selections and SQLite connections.

Reproduce with the commands in [the quick start](study-explorer-quick-start.md#reproducing-the-discovery-benchmark).

## Guide verification

The guided question, study selection and compact return were replayed with
Qt events in a disposable profile. The English and French captures in the
quick start use the built-in catalogue and contain no player data. The
French capture also shows the compact layout. These captures use the
offscreen Qt platform. Native desktop placement and human task completion
remain unverified.

The navigation tests cover Browse and Guided panel parity, preference
restoration, and compact selection. Run them with
`QT_QPA_PLATFORM=offscreen python -m pytest -m qt tests/qt/test_study_guided_picker.py tests/qt/test_study_discovery_benchmark.py`.

## Database-backed warm comparison

The seed-42 2,000-hand demo plus the eleven PLO fixture hands passed the
reference identity and count checks in both revisions. R0 was
`b2ffee758a3c92d81ef950611f50193ca445c0d5` and R1 was
`146e57a441b615003c07cac5bff9d69370adc0a8`. The latter precedes the
final navigation benchmark and documentation changes.

The run used macOS ARM64, Python 3.13.13, Qt 6.12.1, offscreen, Fusion,
fr_FR and a 1440 × 1000 viewport at DPR 1. Each version had 20 warm
observations per route. Machine load was high (1-minute load average
41.5–49.6 on 10 logical CPUs), and OS caches were uncontrolled. Treat the
timings as observations under load.

Cells show median / nearest-rank p95 in milliseconds.

| Route | Version | Search | Preview | First panel |
| --- | --- | ---: | ---: | ---: |
| cash_cbet_ip | R0 | 9.1 / 50.6 | 5.1 / 39.5 | 320.4 / 2501.4 |
| cash_cbet_ip | R1 | 9.8 / 22.2 | 8.0 / 33.5 | 339.8 / 1311.0 |
| mtt_open_depth | R0 | 5.1 / 16.4 | 6.4 / 13.2 | 339.5 / 595.9 |
| mtt_open_depth | R1 | 5.4 / 8.5 | 11.1 / 15.3 | 332.4 / 708.6 |
| plo4_river | R0 | 12.1 / 19.1 | 9.2 / 11.5 | 307.2 / 515.8 |
| plo4_river | R1 | 11.9 / 25.2 | 17.3 / 26.2 | 289.9 / 515.2 |
| favorite_search | R0 | 10.2 / 19.0 | 6.2 / 31.0 | 385.7 / 714.2 |
| favorite_search | R1 | 12.0 / 19.4 | 7.9 / 13.1 | 357.0 / 631.1 |

Both versions recorded 22 SELECTs per panel and no comparison errors.
Cold database runs remain unmeasured. Use the quick-start commands with
`--mode cold` for fresh-process measurements.
