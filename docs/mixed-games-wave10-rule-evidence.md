# Wave 10 draw rule evidence

Reviewed 2026-12-24 UTC. This register covers #1548 and #1549. A source's
publication date, access date, and rule effective date are different facts.
No operator was contacted. No current rule version is inferred from a hand's
timestamp or from the date a page was accessed.

## Evidence policy

**A** means official rules for the named room and context. **B** means official
educational, localized, or different-format material. **C** means secondary
material. **D** means historical hand observations or community transcripts.
Each rating applies only to the claim described. None establishes a current
PokerStars.COM cash cap or reopening rule. Source attribution from a parser
fallback alone does not establish a hand's jurisdiction.

## PokerStars.COM 2-7 Triple Draw Fixed Limit cash (#1548)

| Question | Evidence and limits | Engine consequence |
| --- | --- | --- |
| Maximum full bets or raises | **B** [PokerStars School DE](https://www.pokerstars.de/poker/learn/lesson/deuce-to-seven-triple-draw-regeln/) describes four bets in most cases. Jurisdiction and exceptions differ from the requested .COM cash scope. **D** archived hands 35839001292 and 35839118248 show a cap marker after the $0.10 BB and three raises to $0.40. | Current .COM cash maximum UNKNOWN. Preserve markers only as evidence for the observed round. |
| Does the opening bet count? | **B** [PokerStars tournament rules §1.6](https://www.pokerstars.com/poker/tournaments/rules/) specify a bet plus three raises for fixed-limit tournaments. **D** the archived cash hands show four price levels including the live BB. Neither establishes the current cash counting policy. | UNKNOWN for production cash. Test explicit counting policies separately. |
| Does the BB count? | **D** in the two archived hands, the posted BB is the first of four price levels before the marker. It is not a second voluntary bet. | Do not count the BB twice. Keep current cash counting UNKNOWN. |
| Does a partial raise consume a unit? | **D** 35839118248 shows a $0.02 all-in increment over $0.20 after draw one, followed by a call. It does not show a cap marker or a third responding player on that round. | Partial-raise cap consumption UNKNOWN. |
| Is the cap removed heads-up? | **D** 35839118248 starts six-handed and reaches two before the cap marker. Two community transcripts show caps with two seated at a 6-max table. These observations cannot establish a current universal rule or dedicated 2-max behavior. | Heads-up exception UNKNOWN. |
| When is population measured? | **D** the same archived hand demonstrates that a mid-round transition to two did not remove the observed cap. The community examples begin with two at a 6-max table. | Timing UNKNOWN for current .COM cash. Distinguish hand start, round start, current decision and table capacity. |
| How are all-in players counted? | **B** [PokerStars help](https://www.pokerstars.com/help/articles/poker-rules-master/217425/) describes all-in/side-pot behavior. The archived short all-in leaves no third responder. No source establishes how an all-in counts for this cash cap exception. | Population policy UNKNOWN. Preserve non-folded and able-to-respond counts separately. |
| What increment reopens action? | **B** PokerStars help discusses small all-ins in no-limit. [TDA rule 49-B](https://www.pokertda.com/view-poker-tda-rules/) describes a limit tournament threshold. Neither governs this cash game. | Threshold UNKNOWN. No default 50% or full-bet threshold. |
| Do short all-ins accumulate? | TDA and other tournament references are comparison cases only. The reviewed .COM cash sources do not settle accumulation. | Accumulation UNKNOWN. Synthetic tests must explicitly choose the policy. |
| Which players regain rights? | No reviewed applicable .COM cash source establishes actor-specific rights after short all-ins. An unacted player and a prior caller/checker have different action histories. | Preserve individual pre-action state and UNKNOWN where a rule is needed. Never infer legality from the observed response. |

The [official game page](https://www.pokerstars.com/poker/games/draw/2-7/)
confirms three draws and four betting rounds. [PokerStars Learn](https://www.pokerstars.com/poker/learn/strategies/intro-2-7-triple-draw/)
was published 2019-12-13 and describes doubling after the second draw, plus
standalone cash and 8-Game. Its 8-Game example is not a standalone cash rule.
[The 8-Game hand review](https://www.pokerstars.com/poker/learn/strategies/8-game-hand-review-2-7-triple-draw-instalment/),
published 2021-02-17, discusses a possible cap in heads-up play within a mixed rotation. The
[Italian PDF](https://www.pokerstars.it/content/dam/new-dam/italy/website/documenti/poker/Poker%202-7%20Triple%20Draw.pdf)
describes fixed sizing in a localized context and has no visible effective
date. All were accessed 2026-12-24. No .COM cash rule effective date was found.
Hold'em rules, tournament rules, TDA and Robert's Rules are comparative only.
Pot-limit monetary caps do not establish fixed-limit raise caps.

### Historical evidence

The [repository's November 2009 cash file](../regression-test-files/cash/Stars/Draw/3-Draw-Limit-USD-0.10-0.20-200911.txt)
contains 17 hands. Hand 35839001292 shows $0.10 → $0.20 → $0.30 → $0.40 and
the explicit cap marker. Hand 35839118248 shows the same price levels after
four folds, then the marker. On the next round $0.10 → $0.20 → $0.22 is a short
all-in, followed by a call. These are historical observations from a 6-max
table. Jurisdiction and rules effective date are unverified.

[Hand 71290439429](https://forumserver.twoplustwo.com/21/other-poker-games/other-poker-regs-bbv-thread-815008/index63.html)
dated 2011-11-28 and [hand 72882258106](https://forumserver.twoplustwo.com/21/other-poker-games/other-poker-regs-bbv-thread-815008/index67.html)
dated 2011-12-27 are community transcripts with two seated at 6-max and a cap
marker. They do not authenticate current rules or a dedicated 2-max table.
The transcripts were documented in #1548. The forum pages were inaccessible
during this review, so these observations were not independently revalidated.
The absence of a raise or marker alone cannot establish a cap. Do not use a
future marker to classify an earlier decision.

The Wave 8 [observed-response contract](https://github.com/jejellyroll-fr/fpdb-3/issues/1548#issuecomment-8025953218)
preserves 40/100 Fold vs Pat when raise rights are unknown and excludes
explicitly contradictory actions. Raise Pat vs Draw and Check-Raise Draw
Disadvantage require independent legal opportunities. Remaining evidence is a
dated .COM cash table rule or authenticated decisive action evidence for each
cap, population and reopening property. No operator was contacted.

## Phenom A-5 Triple Draw (#1549)

The [official Draw rules](https://phenompoker.com/rules/draw/) cover cash and
tournaments and explicitly distinguish A-5 from 2-7, Single Draw, Badugi and
split games. [Terms](https://phenompoker.com/terms-of-service) identify Phenom
Poker S.A., a Panama corporation, with stated Anjouan license
ALSI-042402004-FI4. Terms last updated 2024-10-17. Both pages accessed
2026-12-24. The Draw rule effective date is unknown. A license statement does
not establish the jurisdiction of an exported hand.

| Property | Evidence and limits | Candidate consequence |
| --- | --- | --- |
| Variant and structure | **A** five private cards, three draws, four betting rounds, low only, aces low and straights/flushes ignored. Fixed and pot limit are listed separately. | Match A-5 Triple Draw and FL exactly. PL, capped PL, A-5 Single Draw, 2-7 and Badugi require distinct profiles. |
| Fixed sizing | **A** small bet in rounds 1–2 and big bet in rounds 3–4. | Record small/small/big/big for the matching context only. |
| Cap and BB | **A** Draw basics specifies up to four bets and raises per round, excluding the BB. Exact first-round action sequence and partial-raise consumption need verification. | Candidate cap policy excludes the live BB. Preserve unknown partial handling and avoid counting the BB twice. |
| Heads-up timing | **A** cash removes the raise cap if the round starts with two players. Tournament rule applies once two players remain in the tournament. The treatment of an already all-in player in the round count is not specified. | Cash round-start and tournament field policies are separate. Never substitute one available responder for two players. |
| Short all-ins | No applicable Draw rule found for threshold, cumulative behavior or actor-specific reopening. The Hold'em page is a different variant. | UNKNOWN for these properties. |
| Draw timeout | **A** Draw basics says a timeout stands pat; all-in players still draw. Public draw counts do not prove voluntary intent in an export. | Keep observed PAT separate from voluntary/automatic origin. Missing draw remains UNKNOWN. |
| Monetary cap | **A** capped PL is a per-hand stake cap. [September 2026 platform update](https://help.phenompoker.com/changelog/table-looks-platform-updates-september-27th) announces PL variants. | Do not interpret a monetary cap as an FL raise counter. |

**Activation remains blocked.** [Phenom history help](https://phenompoker.com/help/poker/hand-history-replayer-search-and-image-download/)
describes saved hands, ID lookup and image export. The
[download request](https://help.phenompoker.com/p/downloadable-hand-history)
is marked shipped and [Hand2Note](https://hand2note.com/Blog/News/whats-new-in-hand2note-4-1-262)
reports native support. These sources do not provide an authorized raw A-5 FL
export or establish FPDB parser compatibility. A native sample needs site,
game token, client version, hand ID, date, limits, provenance, hash and rights
before activation. No production profile is enabled by these documents.

[KKPoker's guide](https://kkpoker.net/how-to-play/a-5-triple-draw/), published
2026-10-23, describes A-5 structure. FL cap, reopening and export remain
unverified. Historical [KingsClub](../regression-test-files/cash/KingsClub/Draw/A5-3-Draw-Limit-USD-44-88-202010.txt)
and [Merge](../regression-test-files/cash/Merge/Draw/A5-3-Draw-Limit-USD-0.50-1-201105.Sample.txt)
fixtures support observations for those operators only. They cannot establish
Phenom rules or a Phenom parser. Full Tilt sources describe historical play.
No 2-7 rule is inherited by A-5.

Before enabling any profile, reconcile independent native decisions with
persisted Research and pairwise/multiway counts, fresh import and rebuild.
Preserve the 40/100 observed Fold vs Pat control without a profile, and require
proven legal choices for opening and raise-dependent metrics. Record rule
version and per-property evidence, parser capability and exclusion reasons.
