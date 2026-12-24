# Wave 9 A-5 Triple Draw rule evidence

Research date 2026-12-24 UTC. Scope is FPDB's `a5_3draw` in real-money cash games. This report does not establish a current room's complete betting-rights profile. No A-5 production profile is enabled.

## Room evidence

Authority is assessed for the specific online cash rule being considered. A means a directly applicable first-party rule, B an official source with a different or incomplete scope, C a secondary source and D an unverified claim or incomplete historical record.

| Candidate | Evidence and scope | Decision |
| --- | --- | --- |
| Phenom Poker | [Official Draw rules](https://phenompoker.com/rules/draw/), A for the stated Phenom game, specify A-5 Triple Draw, fixed-limit sizing by round, a four-bet cap excluding the big blind, and a cash exception when the round starts with two players. [Terms](https://phenompoker.com/terms-of-service) identify the operator and license. The rule effective date, treatment of all-in players in the head count, partial-raise cap consumption and short-all-in reopening remain unverified. | A candidate for a separately versioned profile. Do not enable a complete profile or infer the jurisdiction of a parsed hand. |
| Full Tilt | [Card Player, 2010-11-10](https://www.cardplayer.com/poker-news/10157-online-poker-full-tilt-introduces-draw-games), C, reports introduction of fixed-limit A-5 Triple Draw. [PokerNews, 2010](https://www.pokernews.com/news/2010/11/the-nightly-turbo-full-tilt-poker-s-latest-software-upgrade-9272.htm), C, describes ring and tournament formats. The repo's 2011-04 sample is labelled Limit A-5 Triple Draw and is parsed by `FulltiltToFpdb`. Neither report establishes a current jurisdiction or the cap and reopening rules. | Historical format only. No current production profile. The distributed example config has no Fulltilt converter binding. The isolated test registers the existing converter explicitly. The sample ends before the first draw. |
| KingsClub | The repo's 2020-10 `Real Deal Mix` sample is labelled Limit A-5 Triple Draw and parsed by `KingsClubToFpdb`. A [2020 forum post attributed to a representative](https://forumserver.twoplustwo.com/28/discussion-poker-sites/official-kingsclubpkr-thread-1773266/), D, lists A-5 Lowball and several betting formats without specifying the exact A-5 Triple Draw cash rights. A [third-party room listing](https://redrumpoker.com/ru/deals/kingsclubpkr), D, labels Limit A-5 Triple Draw. Jurisdiction, present availability and authoritative rule version remain unverified. | A parsed hand proves the observed sequence only. No cap, heads-up exception or reopening policy can be inferred. No production profile. |
| Merge | The repo's 2011-05 sample labels the game A-5 Lowball and the stakes Limit, and `MergeToFpdb` maps it to `a5_3draw`. [Historical network listing](https://www.pokernet.com/networks/merge-gaming-network/), C, mentions A-5 Triple Draw without authoritative betting-rights rules. Current room, jurisdiction and rule version are not established. | Historical sample only. No production profile. |
| WSOP | [WSOP 2024 live cash FAQ](https://www.wsop.com/news/2024-wsop-frequently-asked-questions-and-answers-faq/), B for this scope, lists A-5 Triple Draw Lowball in live action. [WSOP 2003 event record](https://www.wsop.com/tournaments/result/9204/), B, identifies a limit tournament. These are first-party statements about live events. | Neither an FPDB online room parser nor evidence of online cash rules. No production profile. |
| PokerStars | [PokerStars Learn mixed games](https://www.pokerstars.com/poker/learn/lesson/introduction-to-mixed-games/), B, names ace-to-five triple draw among mixed games. The source does not establish a current named A-5 cash table or its rights. The [2-7 game page](https://www.pokerstars.com/poker/games/draw/2-7/), B, describes a different lowball ranking. | Do not inherit the 2-7 profile for A-5. A-5 Single Draw, California lowball, Razz, Badugi, Badacey and Badeucey are separate games. |

The public sources above were accessed on 2026-12-24. No first-party online A-5 cash rule text establishing the full target profile was found. This is a limit of the evidence, not proof that no room offers the game. A source must establish room, jurisdiction, cash format, draw sequence, bet sizing, cap, raise rights and all-in reopening for the relevant period before a versioned profile can be enabled.

## Decision contract

| Metric | A-5 evidence required | Production consequence |
| --- | --- | --- |
| Bet Draw Advantage | Same-round exact counts, active opponent and a proven opening bet/check choice | Unknown rights or count exclude the choice. Compare exact counts. |
| Bet Draw Disadvantage | Same evidence, hero draws more | Unknown is not a disadvantage. |
| Bet Equal Draw | Same evidence, equal counts | Two missing counts are not equal draws. |
| Bet Pat vs Draw | Explicit PAT and known opponent draw, proven opening choice | A zero discard alone is not PAT. |
| Fold vs Pat | Observed response to an initial bet by an explicit same-round PAT opponent | Descriptive response can be counted when other rights are unknown. 40 folds, 40 calls and 20 raises yield 40/100. An explicitly impossible action remains unknown. |
| Raise Pat vs Draw | Explicit PAT against a known drawing bettor and demonstrated legal raise opportunity before the action | Without an applicable rule, raise rights remain UNKNOWN. No numeric frequency is published for an empty denominator. |
| Check-Raise Draw Disadvantage | Prior check, attributable opening bet, known relative draws and proven reopened raise rights | Without evidence of reopening and legality the opportunity remains UNKNOWN. |

The Wave 8 Fold vs Pat definition counts observed non-fold raises when rights are unknown. Issue #1500 describes that observed response. Issue #1549 tracks the missing A-5 legal profile. Under #1457, keep definition versions separate from room-rule versions. No definition or historical counter is rewritten by this evidence review. A change to the meaning of a published definition requires a new definition version.

## Reproduction

`tests/test_wave9_a5_rules.py` parses and imports the repository's KingsClub 2020 and Merge 2011 samples into temporary SQLite databases, then checks Research reports with unknown rule versions. It also parses the Full Tilt 2011 sample, registers its existing converter in a temporary config and imports the original file. That sample ends before the first draw, so it provides no positive draw decision evidence. The test checks a 2-7 control, the A-5 no-inheritance boundary and the independently counted 40/100 observed fold population. These tests establish behavior on fixtures, not a current room profile.

Fixture SHA-256 values

| Repository path | SHA-256 |
| --- | --- |
| `regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt` | `4d273633337489bb4d243793509499bbcd0ca2918fb679eb33a8bbf2967fd77d` |
| `regression-test-files/cash/FTP/Draw/A5-3-Draw-Limit-USD-0.05-0.10-201104.Sample.txt` | `00e6562bc7dd9c9c54fd199d0e8eaa446ec5ed108547785f25ce3a29e2ee0346` |
| `regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt` | `fbb2d1b34c9a67d544544785d001d7fc9133dc48d79bd1b8e4adc2c02ead92be` |

Issue #1549 remains open pending applicable evidence and an independently validated production profile. No private histories, accounts or PT4 data were used.
