# Wave 1 native corpus evidence

## Scope and reproducibility

Baseline `562441914280c0db88ce4713af32ebc53e8c74b5`. The repository
fixtures below are native-format histories, not independently authenticated
client exports. Their repository provenance is pinned to that commit. The
original acquisition and separate redistribution terms for each fixture
have not been established. The repository's [LICENSE](../../LICENSE) is
AGPL-3.0; it does not independently establish the acquisition terms of each
history. This audit uses the already tracked fixtures in place. No new external
history is redistributed here. Separate fixture permissions remain unverified.
External-source redistribution approval remains open under [#386](https://github.com/jejellyroll-fr/fpdb-3/issues/386).
The upstream PokeitCo examples below are reported as anonymised native
examples by their author, and their redistribution terms have not been
verified. Only their URLs, hashes and non-expressive counts are recorded.

Run the independent source counter from the repository root with
`python tools/native_integrity_oracle.py FILE.xml` or
`python tools/native_integrity_oracle.py --text-room Everleaf FILE.txt`.
The XML ledger records each game's occupied seats, child elements, raw
attributes, round actions and cards. It rejects duplicate seats and actions
referencing a player outside the current game. Values retain their source
units. The counter does not infer a pot or interpret a board award as an
additional payment. XML decisions count action codes 0, 3, 4, 5 and 6.
All-in code 7 is reported separately because it may represent forced money.
For text histories, counts include the explicitly recognised posts, bets,
calls, raises, checks, folds and completions. Decisions exclude posts.
Showdown and award lines are excluded from these action counts. Text counts
are limited to these specific formats and verbs and are not a full ledger.

## Repository sources

All paths are relative to `regression-test-files/`. Format dates are from
the file names and headers. Counts are per file. A seat appearing in
multiple hands is counted once per hand.

| Room and file | SHA-256 | Format | Hands | Seats | Actions | Decisions | Expected evidence |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| Everleaf `cash/Everleaf/Flop/PLO8-10max-USD-0.05-0.10-201003.HU.on.10max.txt` | `987cf2e2def70e06c1a6be73fa03e62e7d91033df7a6ffa5fcb416151ca06aac` | PL Omaha Hi/Lo, March 2010 | 23 | 46 | 188 | 142 | Explicit PL Hi/Lo, including split awards |
| Everleaf `cash/Everleaf/Flop/FLO8-10max-USD-0.50-1.00-201003.HU.on.10max.txt` | `b9fa6721c61835c67648cc60146bbd88e51b53d06a14165c09ab37dead7a1abc` | FL Omaha Hi/Lo, March 2010 | 74 | 148 | 607 | 459 | Explicit FL Hi/Lo, including split awards |
| Everleaf `cash/Everleaf/Stud/7-Stud-EUR-0.05-0.10.201108-new-format.txt` | `41e6da3a59f7a8883925db8311ef46cf9d1cb48ad8fdd99e3c45b623e3e40382` | Stud new marker, August 2011 | 6 | 12 | 79 | 65 | Six explicit fourth-street boundaries |
| Everleaf `cash/Everleaf/Stud/7-Stud-USD-0.05-0.10.201107.txt` | `5d20419cfaa3baa1fb4a47be3e0a5d57657e04e29c617e0262898a6f042d0b29` | Stud old marker, July 2011 | 19 | 58 | 228 | 151 | Fourteen explicit fourth-street boundaries |
| Winamax `cash/Winamax/Flop/5-Card-PLO8-6max-EUR-1.00-2.00-201611.txt` | `e259a3beb714250e6e3a31cbab95fbac7e11003ecf082eb0314c319b67775910` | Five-card ambiguous label, November 2016 | 1 | 2 | 8 | 6 | No separately paid low; classification unresolved |
| Winamax `cash/Winamax/Flop/5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt` | `90e9b1ee0cb4cfe92495d843a96401b24f3c9459d0fc45ffb0ae0e908c9746d5` | Five-card ambiguous label, November 2016 | 1 | 6 | 14 | 11 | No qualifying low on the board |
| Winamax `cash/Winamax/Flop/PLO8-6max-EUR-1.00-2.00-201611.txt` | `96dfc78eecdf84a3b1865fe6a404c519c9aae9548eed1b1c9bd39b79e0068346` | Four-card split control, November 2016 | 1 | 2 | 10 | 8 | Separate high and low awards |
| Winamax `cash/Winamax/Flop/5-Card-PLO-6max-EUR-5.00-10.00-201703.format2.txt` | `1d1cf2f8da85ae8756ce9fdb65c307d26aa0488842596b020f698048f522c5e5` | Five-card high control, March 2017 | 1 | 2 | 7 | 5 | Five-card high label |
| iPoker `cash/iPoker/Flop/NLHE-6max-USD-0.01-0.02-201111.Spanish.sample.xml` | `71096e0be9d700e08cbc87dc0880d372abb04452d3e5c617460618a5b59da639` | XML occupied-seat control, November 2011 | 1 | 3 | 11 | 9 | Three occupied seats and ordered actions |
| iPoker `cash/iPoker/Flop/NLHE-GBP-0.05-0.10-201307.uncalled.2nd.winner.xml` | `4643cc29b5cfea68030c72f09f3d09bdd9b65797bcb1e74f7b2e0060790e40d5` | XML uncalled control, July 2013 | 1 | 6 | 9 | 3 | Uncalled amount and second winner |

## PokeitCo examples

Source [PR #85](https://github.com/PokeitCo/fpdb-chaz/pull/85), pinned to
`e502a46c75067e48228c6202740584e4bab45d19`. Paths below are relative to
`pyfpdb/regression-test-files/` in that commit. Each is one hand. The
author reports anonymisation while retaining real hand IDs. These counts
were independently read from XML, not copied from parser snapshots. The
repository contains multiple license texts and no fixture-specific
redistribution permission was identified. These files are not included.

| File | SHA-256 | Seats | Actions | Decisions | Expected evidence |
| --- | --- | ---: | ---: | ---: | --- |
| `cash/iPoker/Flop/NLHE-6max-EUR-0.01-0.02-202602.rakeamount.attribute.xml` | `aaf94ccdf9a1712e8c5277103953ad5ed7028270ad829f8a4523387a1afa386a` | 5 | 10 | 6 | Rake attribute |
| `tour/iPoker/Flop/NLHE-EUR-MTT-PKO-202610.knockout.child.element.xml` | `ddf497d6e87141fabe70abd4a9e857391e793cb2a18b3416a9cfc6b401380752` | 7 | 25 | 14 | Nested knockout |
| `cash/iPoker/Flop/NLHE-6max-EUR-0.01-0.02-202512.cash.out.xml` | `a2c7d50450ecbb04c0adeacff9083c9c4500129a2276eba6920da0b8b30544f2` | 6 | 12 | 7 | Cash Out and fee |
| `cash/iPoker/Flop/NLHE-6max-EUR-0.02-0.04-202512.run.it.twice.flop.xml` | `5af715862cc4b74090a16e5808951b77990d8b03b02c486b875de7a8985160b7` | 6 | 10 | 5 | Board awards |
| `cash/iPoker/Flop/NLHE-6max-EUR-0.01-0.02-202602.run.it.twice.turn.xml` | `88fecab1bde33a4aa9151b7f5fbf9cc5e72676047bda27bbb99f1789ba741712` | 5 | 13 | 8 | Shared flop and board awards |

## Baseline runner

At the pinned revision, `python -m tools.corpus.run --corpus
fpdb-native-fixtures --import-db --round-trip --replay --stats` selected
1,153 files and 8,232 cases. It read 7,910, rejected 182 and skipped 140.
Of the read cases, 7,354 imported and 556 were duplicates. Round-trip
results were 983 matches, 19 divergences, 46 refusals and 6,862 unsupported.
Replay succeeded for 7,909 and failed for one. The command exited 1.
These are runner outcomes, not independent proof of correct semantics.

| Room | Files | Cases | Read | Rejected | Imported | Duplicate | PHH match | PHH unsupported | PHH refused |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Everleaf | 16 | 233 | 233 | 0 | 233 | 0 | 24 | 208 | 1 |
| iPoker | 43 | 636 | 636 | 0 | 634 | 2 | 16 | 606 | 14 |
| Winamax | 53 | 108 | 86 | 22 | 81 | 5 | 3 | 83 | 0 |

All read cases in these three rooms replayed successfully. The listed
files are runner-selected files, so they differ from the explicit source
subset above. Full native parsing and successful replay do not establish
correct classification, street assignment or allocation. The 43 tracked
iPoker text/XML history files contain no `<knockout`, `cashout` or
`board1win` markers. This leaves native evidence gaps for the new cases
in the repository corpus. No PT4 data was used.

The Winamax five-card label remains ambiguous without a separately paid
qualifying low. The Everleaf native Stud files demonstrate street markers
and actions, but native Razz and private-card persistence require separate
proof. A fresh import and duplicate import are needed to certify storage.
