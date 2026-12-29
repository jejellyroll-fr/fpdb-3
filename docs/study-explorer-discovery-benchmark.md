# Study Explorer discovery measurements

The scripted Qt navigation run used commit `69a6ebe5c88f2936c94c4a4fc54f809ad0797c4d` on macOS ARM64, Python 3.13, Qt 6.12.1, offscreen, system locale fr_FR. The interface used the default English strings. Both runs used 20 repetitions in one process, with a new temporary profile for each route. OS caches were uncontrolled.

Each cell is median / nearest-rank p95 in milliseconds. These runs cover navigation without a database. The tool rejects SQLite connections and checks the selected panel definitions. A scroll change is a scrollbar value change. Wrong turns are zero for routes that pass validation. These are scripted steps, not observed player sessions.

## Standard catalogue, 1200 × 900

| Route | Startup | Search | Preview | Return |
| --- | ---: | ---: | ---: | ---: |
| cash_cbet_ip/browse | 40.2 / 355.9 | 10.3 / 24.2 | 10.5 / 33.6 | 1.0 / 2.9 |
| cash_cbet_ip/guided | 39.0 / 126.8 | 5.9 / 18.2 | 17.9 / 66.6 | 12.2 / 33.0 |
| mtt_open_depth/browse | 40.2 / 80.5 | 5.2 / 7.3 | 9.2 / 25.8 | 0.1 / 0.2 |
| mtt_open_depth/guided | 36.9 / 77.8 | 1.4 / 4.0 | 7.2 / 16.7 | 10.2 / 38.6 |
| plo4_river/browse | 36.6 / 123.8 | 19.7 / 52.7 | 19.3 / 30.6 | 2.1 / 4.1 |
| plo4_river/guided | 44.7 / 75.1 | 15.6 / 59.9 | 34.7 / 75.5 | 13.8 / 45.0 |
| favorite/favorites | 42.5 / 75.0 | 2.2 / 6.0 | 4.8 / 6.8 | 0.8 / 7.4 |

## 500 synthetic studies, 705 × 900

| Route | Startup | Search | Preview | Return |
| --- | ---: | ---: | ---: | ---: |
| cash_cbet_ip/browse | 88.6 / 226.1 | 32.1 / 60.8 | 8.6 / 14.2 | 13.3 / 29.5 |
| cash_cbet_ip/guided | 96.3 / 135.7 | 23.7 / 35.7 | 8.2 / 17.1 | 10.7 / 15.8 |
| mtt_open_depth/browse | 100.8 / 203.8 | 21.3 / 37.0 | 7.1 / 17.6 | 13.5 / 51.8 |
| mtt_open_depth/guided | 92.6 / 208.6 | 4.5 / 8.7 | 5.7 / 22.7 | 8.7 / 42.7 |
| plo4_river/browse | 100.9 / 175.4 | 74.7 / 141.6 | 13.5 / 21.3 | 14.8 / 40.7 |
| plo4_river/guided | 103.6 / 132.6 | 67.2 / 102.2 | 14.5 / 23.7 | 13.3 / 23.6 |
| favorite/favorites | 94.8 / 113.5 | 11.1 / 14.4 | 7.0 / 10.7 | 2.5 / 5.5 |

Reproduce with the commands in [the quick start](study-explorer-quick-start.md#reproducing-the-discovery-benchmark). Native rendering and human task completion remain unmeasured.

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
