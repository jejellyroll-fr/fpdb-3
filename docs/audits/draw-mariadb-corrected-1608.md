# Corrected Draw Research MariaDB measurements · #1608

The [0 ms](../benchmarks/draw-1608/mariadb-corrected-paired-0.json) and
[1 ms](../benchmarks/draw-1608/mariadb-corrected-paired-1.json) samples used
clean revision 5886c6201362472b0fc719ed23638a1b2b33a584, MariaDB 13.1.2,
macOS ARM64, Python 3.11.16 and an isolated local server. The 128 persisted
identities and all four modes matched the SQLite logical reference.

| Delay ms | Mode | Median summary ms | p95 ms | SELECTs |
| --- | --- | ---: | ---: | ---: |
| 0 | bounded/automatic | 607.3 | 724.0 | 11 |
| 0 | bounded/individual | 702.1 | 1113.2 | 643 |
| 0 | materialized/automatic | 491.4 | 577.1 | 10 |
| 0 | materialized/individual | 651.9 | 902.6 | 1153 |
| 1 | bounded/automatic | 587.0 | 635.6 | 11 |
| 1 | bounded/individual | 1628.9 | 1891.8 | 643 |
| 1 | materialized/automatic | 485.3 | 531.7 | 10 |
| 1 | materialized/individual | 2342.4 | 2416.1 | 1153 |

Each mode has 20 randomized samples. The delay is a local sleep per execute
or transaction, with actual sleep time recorded in the raw samples. Remote
network latency was not measured.

The 10k combined profile was not run because the available disk did not
meet the preflight reserve. MySQL remains a separate unverified engine.
