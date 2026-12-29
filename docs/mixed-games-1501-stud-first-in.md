# Issue #1501 — Stud first-in completion events

## Shipped metric

`stud_cfi` is an **observed completion event count**. It is not a completion frequency and does not publish an opportunity denominator. The Research definition counts rows from `HandsActions` on third street whose action is an explicit completion or a native PokerStars raise-to the configured small bet following a forced bring-in, provided no prior voluntary call, completion, or raise has closed the first-in window.

- **Current SQL scope:** `G.base = stud`, third street. The current definition covers Stud variants classified under that base; per-room/variant completeness has not been established.
- **Unit:** observed action event. The SQL action row has a player and hand; the statistic counts qualifying rows, rather than decisions or total player-hands.
- **Numerator:** not applicable to this event-count metric. The count is the qualifying event itself.
- **Denominator:** none. No percentage or frequency is published.
- **Legal opportunity rule:** not yet available from an authoritative production rule-profile resolver. A generic `can_raise` fact is not enough to prove a full completion.
- **Recognition:** an explicit `completes` event qualifies. A native `raises` event qualifies only when a prior forced bring-in exists on the same street, `raiseTo` equals positive `G.smallBlind`, and the first-in window remains open.
- **Exclusions:** forced bring-in posts; unrelated raise amounts; later third-street actions after a voluntary call, completion, or raise; non-third-street actions; non-Stud game bases.
- **Unknown:** ambiguous or missing sizing/profile data does not become an opportunity or a measured zero frequency. It remains outside this event-count definition; no completeness ratio is currently exposed.
- **Provenance:** imported `HandsActions` and `GameTypes.smallBlind`, with native PokerStars Razz fixture coverage. A PHH-import completion may be explicitly typed `completes`.
- **Persistence and rebuild:** source is persisted action history, so incremental import and re-query/rebuild use the same event predicate. No new statistic column or historical backfill is required.
- **Consumers:** Research Analytics definition and its localized labels. No HUD frequency binding is part of this PR.

## Acceptance criteria

1. Count one native Razz completion represented as `raises` after a bring-in when `raiseTo == smallBet`.
2. Do not relabel an unrelated raise or a completion outside the first-in window.
3. Keep the completion event count separate from all legal opportunity / frequency calculations.
4. Preserve UNKNOWN for full-completion legality when stack, size, cap, or responder facts are insufficient; do not infer it from generic raise legality.
5. Verify the same stored event count after import and Analytics query; do not claim a HUD, cache, database parity, broad corpus, or variant-by-room certification without separate evidence.

## Decision ledger

`research_stud_first_in.stud_first_in_for_hand` builds a hand-level ledger from
the parsed action stream and the fixed-limit timeline. It records the source
action number, completion right, rule provenance and public door comparison.
Bring-in responses retain the opener, intervening callers and separate fold
and reraise rights. The summary functions expose first-in rates and door and
defence splits, with unresolved rights counted separately. Door steal success
requires all responsive opponents to fold before any call or raise. A live
all-in opponent prevents an immediate steal.

The caller supplies rules for the hand's room and format. The third-street
rules must carry provenance to establish legal opportunities. Without such a
policy, the ledger retains observable actions and leaves legal rates unknown.
No Stud room profile is activated by this change. The existing SQL `stud_cfi`
metric remains an observed count, and no legal frequency is added to the
default HUD or Research browser.
