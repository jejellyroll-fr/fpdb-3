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
