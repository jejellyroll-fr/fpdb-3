# Draw Research resolved synthetic partitions

The generated histories are simulated PokerStars.COM inputs. Their explicit
source declaration is for the benchmark only and does not establish native
provenance for the source templates. Before this change, the importer left
those hands unresolved and both Research paths could agree on an empty report.
The benchmark now requires every imported hand to be selected and analyzed.

The runs used macOS ARM64, Python 3.11.16 and SQLite 3.55.0 on clean revision
`c2f0df7f0764e3328bad0efceaf52e9bf3e98c27`. Seed 920 generates distinct
hand IDs from three repository templates, rotating player labels and varying
one draw count. This is a limited synthetic population, with no native
certification or mixed-game tournament coverage.

```sh
python -m tools.benchmark_draw_partitions --hands 10000 --max-hands 10000 --partition-size 1000 --reserve-mib 1024 --require-clean --runs 1
python -m tools.benchmark_draw_partitions --hands 100000 --max-hands 100000 --partition-size 1000 --reserve-mib 1024 --require-clean --runs 1
```

| Result | 10k completed | 100k attempted |
| --- | ---: | ---: |
| Verified hands | 10,000 | 19,000 of 100,000 |
| Selected action IDs | 186,349 | 353,752 |
| Decision contexts | 63,086 | 119,882 |
| Matching bounded/reference digests | 10 of 10 | 19 of 19 |
| Partition median summary ms | 4,556 | 4,398 |
| Partition median enumeration ms | 5,583 | 5,411 |
| Maximum process RSS bytes | 367,689,728 | 367,329,280 |
| Maximum detail spool bytes | 123,142,144 | 124,268,544 |
| SELECTs across partitions | 890 | 1,691 |

The 100k attempt stopped at the disk guard. The next partition required an
estimated 1,402,994,688 bytes including the 1 GiB reserve, with 1,392,660,480
bytes free. No reserve was waived. The partial file has no completion summary.
Neither run measures one combined database or its peak memory. Each partition
has one timing sample, so these medians are descriptive across partitions and
do not establish a repeated-run p95. Setup is separate from report timing.

Raw records

- [10k completed](../benchmarks/draw-1608/sqlite-10k-resolved-partitions.jsonl)
  SHA-256 `fabbc287ddc6b109394b938424a56fa38f8dacc1e2f835ec798b44b98f45c2ba`
- [100k aborted](../benchmarks/draw-1608/sqlite-100k-resolved-partitions-aborted.jsonl)
  SHA-256 `2c30f6f0151e95defa49d1d989a0d7546d0b590c53ffcfaa0c8e1873a00d7f23`

Full-population latency, resource scaling and client/server runs remain
unverified on this revision.

## Subsequent 100k attempt

The [partial run](../benchmarks/draw-1608/sqlite-100k-resumed-partial.jsonl)
verified 62,000 distinct persisted hands in 62 disjoint 1,000-hand partitions
on clean revision `97b86d63912fc81545eed9ef4537f9498e2c19f4`. The first
21 partitions came from the standard command above. After the disk guard
stopped it, the remaining completed partitions used the same worker, seed
and reference comparison. The run was interrupted while waiting for the
1 GiB reserve and has no completion summary.

| Partial result | Value |
| --- | ---: |
| Selected action IDs | 1,156,289 |
| Decision contexts | 392,422 |
| Matching bounded/reference digests | 62 of 62 |
| Median partition summary | 4,296.655 ms |
| Median partition enumeration | 5,283.563 ms |
| Maximum process RSS | 370,196,480 bytes |
| Maximum detail spool | 128,303,104 bytes |
| SELECTs | 5,518 |

Raw SHA-256 `b6d1ee213feed0ef2200da1fb0f33aa59246d5e65f7c86f92f8838b1442bcb98`.
The ordered identity chain is
`531bcb6a536c917e5a144865d57c43ffdea9d7934c74559906b8022a2d628d89`.
These are single-sample partition statistics. They cannot establish
full-population latency, memory scaling or p95. Server coverage and the
remaining 38,000 hands were still open at that interruption.

To resume, copy the helper and partial file outside the source checkout,
then use a clean worktree at the recorded revision. The helper validates
the consecutive identities and matching reference digests before starting
new partitions, retains the disk guard, and creates a new output file.
The source revision must be supplied from the original run record because
partial rows do not independently attest to their revision.

~~~sh
cp tools/resume_draw_partitions.py /tmp/resume_draw_partitions.py
cp docs/benchmarks/draw-1608/sqlite-100k-resumed-partial.jsonl /tmp/draw-partial.jsonl
git worktree add --detach /tmp/fpdb-draw-source 97b86d63912fc81545eed9ef4537f9498e2c19f4
cd /tmp/fpdb-draw-source
python /tmp/resume_draw_partitions.py --partial /tmp/draw-partial.jsonl --output /tmp/draw-completed.jsonl --source-revision 97b86d63912fc81545eed9ef4537f9498e2c19f4
~~~

## Completed 100k partition run

The [complete raw records](../benchmarks/draw-1608/sqlite-100k-resolved-complete.jsonl)
and [verified summary](../benchmarks/draw-1608/sqlite-100k-resolved-complete-summary.json)
reconcile 100,000 distinct persisted hands across 100 independent partitions.
The run resumed from the 62k prefix above at the same clean revision
97b86d63912fc81545eed9ef4537f9498e2c19f4. All 100 bounded and materialized
digests matched. The population contained 1,866,228 selected action IDs
and 633,966 decision contexts. The run used an Apple M5, 16 GiB RAM,
macOS ARM64, Python 3.11.16 and SQLite 3.55.0.

| Partition metric | Median ms | p95 across partitions ms |
| --- | ---: | ---: |
| Setup | 5,123.867 | 5,710.680 |
| Summary | 4,304.012 | 4,889.038 |
| First page | 4,305.983 | 4,890.199 |
| Enumeration | 5,290.978 | 5,991.382 |
| CPU | 5,267.026 | 5,978.973 |

Each partition has one sample. These p95 values describe variation among
partitions and do not establish repeated-run p95. Maximum process RSS was
388,464,640 bytes and maximum detail spool was 128,303,104 bytes.
The ordered identity chain is
c3e638ed298fd6c1c5b08f8904f15e20b9aa857464fd6c71453574c55d3d8624.
The raw SHA-256 is
0d7121d1632475165f91bf0f2a701d42b67a5ecc24c37f104e505b1bd15196d7.

A separate [1k stage run](../benchmarks/draw-1608/sqlite-1000-resolved-stages.jsonl)
recorded 2,947 ms aggregation/spooling, 1,529 ms decision context,
1,138 ms enumeration/serialization, 186 ms hand construction, 84 ms
SQL/transfer and 5 ms selection. Aggregation/spooling was the largest
measured stage in that sample. Do not sum separate passes or infer a
combined 100k database memory curve. Keep the 1 GiB temporary reserve and
measure actual production workloads before setting budgets. Native-server
coverage for this corrected population and full-population latency remain
unverified.

Verify the published records without rebuilding the databases.

~~~sh
python -m tools.verify_draw_partitions docs/benchmarks/draw-1608/sqlite-100k-resolved-complete.jsonl docs/benchmarks/draw-1608/sqlite-100k-resolved-complete-summary.json
~~~
