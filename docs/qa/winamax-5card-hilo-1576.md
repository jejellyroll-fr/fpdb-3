# Winamax five-card Hi/Lo investigation (#1576)

## Decision

**NO-GO for a blanket mapping change.** The header alone does not establish
whether the hand is high-only or split. The available evidence supports a
historical Winamax label. The 2016 compatibility behavior is documented and
tested here. Scope across other clients or dates remains unverified. A future
split-game mapping requires a permitted native paid-low example and a verified
format discriminator.

## Evidence matrix

| Source | Kind | Observation | Limit |
| --- | --- | --- | --- |
| `regression-test-files/cash/Winamax/Flop/5-Card-PLO8-6max-EUR-1.00-2.00-201611.txt` | Repository native-format fixture, 11 Nov 2016 | Header `5 Card Omaha Hi/Lo pot limit`; five cards each at showdown; board Kh 4c 9c 3c 5s. No low can be made from either shown holding. | High-only and Hi/Lo without a qualifying low both explain the awards. |
| `regression-test-files/cash/Winamax/Flop/5-Card-PLO-6max-EUR-2.00-4.00-201611.raiseTo.txt` | Separate repository native-format fixture, 22 Nov 2016 | Same header and five-card holdings. Board Ts 8d Td Kd Jh has only one low rank. | No low possible under either interpretation. |
| `regression-test-files/cash/Winamax/Flop/PLO8-6max-EUR-1.00-2.00-201611.txt` | Repository native-format four-card control, 11 Nov 2016 | `Omaha Hi/Lo` explicitly awards 4.96 to high and 4.95 to low; 9.91 total after 0.69 rake. | Confirms four-card split syntax, not five-card classification. |
| `regression-test-files/cash/Winamax/Flop/5-Card-PLO-6max-EUR-5.00-10.00-201703.format2.txt` | Repository native-format five-card control, 18 Mar 2017 | Header `Omaha5`, five cards, one 498 award and 2 rake. | Different header and board, does not classify the November label. |
| [Two Plus Two discussion, posts 8929–8931](https://forumserver.twoplustwo.com/167/poker-software/free-open-source-poker-tracking-software-fpdb-version-0-40-5-nov-14-2013-a-273001/index358.html) | Player report, Jan 2017 | Player says regular Omaha 5 appeared as `5 Card Omaha Hi/Lo` in hand #9414705-1248-1483832407. | No complete hand, showdown or settlement supplied. Anecdotal evidence for mislabeling. |
| [PokeitCo #66](https://github.com/PokeitCo/fpdb-chaz/issues/66) | External code audit | Recommends `5_omaha8` from the label. | No paid-low native example supplied. [PR #103](https://github.com/PokeitCo/fpdb-chaz/pull/103) does not list a Winamax mapping fix. |
| [PokeitCo 5c2ba37](https://github.com/PokeitCo/fpdb-chaz/commit/5c2ba37cf15ddd34af4352a081fda2be49524de0) | Historical maintainer decision | Changes both readers from split to high after reporting the client label was incorrect. [ed99539](https://github.com/PokeitCo/fpdb-chaz/commit/ed99539424326aee06548f648c4130396179ffbc) had initially mapped it to split. | Historical attribution, not an independently paid-low hand. |
| [PokerStars rules](https://www.pokerstars.fr/en/poker/games/omaha/5-card/high-low/) | Other operator's rules | Five-card Hi/Lo uses two hole cards and three board cards, with an eight-or-better low. | Establishes the rule distinction, not Winamax's historical export semantics. |
| [Winamax launch coverage](https://fr.pokernews.com/news/2016/11/winamax-variantes-france-31397.htm) | Contemporary reporting | Lists Pot-Limit Omaha High-Low and Pot-Limit Omaha five-card separately. | Does not establish the five-card split label or its payment behavior. |

## November hand reconciliation

Hand #9247976-232-1478874498 has Hero `3h Ah Jc Ts 9s` and Player0
`Th Ac Tc Td As`. The board contains three distinct low ranks, 3, 4 and 5.
Hero's only two hole cards at or below eight are A and 3, and 3 duplicates
the required board ranks. Player0 has only aces among low ranks. Neither can
make five distinct qualifying ranks using exactly two hole cards and three
board cards. This does not distinguish high-only from Hi/Lo.

Hero contributed 162 and Player0 78. The 84 recorded as Hero's side-pot
collection is unmatched money. The contested 156 less 1.50 rake pays
Player0 154.50. Announced collections total 238.50 and the total
contributions of 240 reconcile with 1.50 rake. Preserve the source amounts.
The source labels the unmatched return as a side pot, as discussed in #1277.

## Provenance and history

The first two fixture SHA-256 values are respectively
`e259a3beb714250e6e3a31cbab95fbac7e11003ecf082eb0314c319b67775910`
and `90e9b1ee0cb4cfe92495d843a96401b24f3c9459d0fc45ffb0ae0e908c9746d5`.
The matching public PokeitCo files at commit
`79780ff2ebebc0ab2c1aa30c31f74c0b82e311ca` have the same hand IDs and
headers, with different bytes. They are not independent hand evidence.
Their raw SHA-256 values are `9115379b332ac4231d419ef93d34d899eb81b17ccad4fcf2e4edab14dfcb0e87`
and `4324c047659f7879c544ab339b81b8d5298e0a46e2465463f862d16329a008fd`.
The first uses CRLF. No upstream files were copied into the repository.

`git blame` traces the current `incorrect in file` comment to the bulk
import `99067a173`. Earlier reachable history already contains the same
mapping and comment in `d240b9811` and `9d1485feb`. These commits do not
provide the underlying evidence for the comment. The public player report
is consistent with it but does not prove every hand with that header is high.

Characterize both five-card cases and the four-card split control, preserving
awards and the current behavior. A safe future discriminator requires an
explicit room or format marker validated on independently sourced hands.
Do not infer a hand's variant from the absence of a low payout or rewrite
historical data on this evidence.

## Scoped verification

Run `python -m pytest -q -o addopts= tests/test_winamax_native_integrity_1576.py`.
The SQL test imports six repository files containing six hands, then imports
them again. Both baseline and corrected readers retain the existing five-card
category. The corrected test requires 6 stored and 0 errors on the first pass,
then 6 duplicates and 0 errors on the second. It compares persisted cards,
board, winnings, commitments and split-pot awards with the fixture evidence.
The four pinned native cases and two additional SQL controls are distinct
from the constructed split and tournament-summary tests. No cases in this
test file are skipped. The repository corpus contains other files and
unsupported formats outside this scoped test.

The full corpus and statistical certification are tracked in #386 and #1459.
The known same-player split attribution limitation is tracked in #1505.
Historical statistical discrepancies under #1457 remain separate. This
characterization does not certify a historical rebuild or change its formulas.
