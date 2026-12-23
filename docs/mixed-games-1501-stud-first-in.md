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

## Known limitation

`FixedLimitDecision.can_complete` and a production profile resolver are not yet demonstrated end to end. Consequently this PR must remain an event-count implementation until the canonical engine can prove a separate legal full-completion denominator. The Python `summarize_stud_cfi` helper used by tests is not a published Research/HUD statistic.
