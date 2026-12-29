# Razz public decisions

The research API in `fpdb_3_legacy.research_razz_public` returns action-level
rows through fifth street. Call `razz_public_decisions` with parsed hands and
provenance-bearing fixed-limit rules by street. Use `summarize_razz_public`
for metric and pot-type rates and `summarize_razz_doors` for third-street
rank, live low doors behind and bring-in rank. Unknown legal rights are
counted separately and suppress the rate. Rows retain hand and action IDs.

## Public rules, version 1

| Observation | Classification |
| --- | --- |
| Ace through eight | Low for the analysis filter |
| Nine through king | High brick |
| Repeated exposed rank | Pair, separate from a distinct low or brick |
| Missing exposed rank | Unknown |
| Equal best exposed ranks | Tie; excluded from best-low steal |
| Better live door | Lower door behind |
| Folded player | Excluded from live comparisons |
| All-in player | Excluded from third-street doors able to respond |
| Unknown response population | Door comparison remains unknown |

Ranks follow standard A–5 Razz ordering. The eight cutoff is an analysis
filter and does not qualify a Razz hand. Fourth-street comparisons require
heads-up play and a distinct low opposite a high brick. Pair responses are
reported separately. Third-street completion and reraised pots are separated;
ambiguous wager sequences remain unknown. Fifth-street board advantage
compares exposed rank groups, with unpaired boards ahead of pairs. No private
or later cards enter these comparisons.

The included PokerStars fixture exercises the research consumer with a
synthetic fixed-limit policy. It yields one low-door completion out of one
eligible opportunity, one fourth-street brick call, zero brick folds or
raises, and one reverse bet. The native S08 raise control remains outstanding.
In Research, select **Razz public decisions** and apply the usual Analytics
filters. Double-click a result to inspect up to 100 matching decision IDs.
The adapter reconstructs complete hands while counting only selected actions.
The application resolves the partial PokerStars cash profile below. Other
formats need an explicit verified policy provider for rates. No persisted
statistics are enabled.

## Native S07 persistence control

The Winamax source header is `9250793-444-1478990340`. The current parser
stores `9250793444` as its site identifier. The LF-normalized source SHA-256
is `370d4907c4b2b9d7b45e591af61a17a5e75a93812b43940250b3bdf8e5c6974b`.
At action 7 Hero calls with exposed ranks T-Q against 8-4. Under the
synthetic legality policy this is one call, zero folds and zero raises
in the fourth-street brick population. Without a verified policy the
legal opportunities remain unknown.

`pytest -q tests/test_razz_native_report_1502.py` compares the parsed
decisions with the imported, reimported and rebuilt SQLite report.
The synthetic policy does not certify Winamax rules.

## PokerStars cash sizing profile

The Research browser resolves `pokerstars-com-cash-razz-sizing-v1` for
PokerStars.COM regular cash Razz only. The parser's equal `sb` and `bb` fields
represent the small fixed bet in the supported format. The profile uses the
explicit non-all-in bring-in from the hand, small bets on third and fourth,
and double bets from fifth. See [PokerStars Razz rules](https://www.pokerstars.com/poker/games/razz/)
and [Razz strategy](https://www.pokerstars.com/poker/learn/lesson/strategies-for-razz/).
The cap, heads-up exception and short-all-in reopening remain unknown. A first
completion can be identified without a raise cap. Later raise rights may remain
unknown. Other rooms, tournaments, mixed games and ambiguous bring-ins require
separate evidence. The report never substitutes a zero rate for unknown rights.
