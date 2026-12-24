# Wave 10 agent status

Ten child agents were launched in waves. The platform allowed three children
plus the orchestrator at once. The orchestrator authored the native oracle and
reviewed the other changes. Cross-review findings were tested before fixes.

| Agent | Mission | Result and tests | Remaining limits |
| --- | --- | --- | --- |
| pr1560 | Draw evidence | PR #1560, targeted regression suite | Current CI and review gates |
| pr1561 | Rule rights | PR #1561, targeted rights and A-5 tests | Current CI and review gates |
| rules | PokerStars and Phenom research | PR #1567, official and historical evidence register | Current cash cap and reopening unknown |
| a5profile | A-5 candidate | PR #1572, 49 focused tests on its base | Candidate inactive |
| fixedlimit | Fixed-limit engine | PR #1570, 91 focused tests on its base | Synthetic policies only where room rules are unknown |
| native_review | Independent native review and replay fix | PR #1571, 22 tests on its base | Draw animation and positional replay unverified |
| phenom | Native importer | PR #1569, 60 parser/config tests | A-5 and tournaments unsupported, Codacy naming findings pending |
| patorigin | Draw choice provenance | PR #1568, 25 focused tests | No verified native cause adapter |
| statcert | Statistical certification | 42 native comparisons and 25 targeted mutants | No L5, rights unknown |
| nonregression | Parity, performance and visual QA | PR #1573, 9 focused Qt tests on its base | MySQL, live HUD and large corpus unverified |

See the [review matrix](wave10-pr-review-matrix.md) for exact heads and CI.
