# Short Deck ranking profiles

The version 1 registry lives in `fpdb_3_legacy/ranking_profiles.d/registry.json`.
It can be read by Python or Rust. Each entry identifies a network, explicit
aliases, variant, game format, inclusive effective dates, rule ID, source,
source publication date, qualifier and native evidence. A publication date is
not an effective date. Verified entries require bounded dates and native
evidence. Add aliases only when the evidence covers the corresponding skin.

The two supported rule IDs describe a 36-card deck, A6789 as the lowest
straight and a flush above a full house. They differ in the ordering of
straights and three of a kind. The PokerStars article documents a cash-game
rule. Its historical date range and native hand evidence remain unverified,
so the entry is marked `documented` and cannot be selected.

`select_profile` requires the room, variant, date, format, operation and the
engine's explicit supported rule IDs. It returns an unavailable result with a
reason for missing metadata, unverified or conflicting profiles, dates outside
the verified interval, and unsupported engines. Callers must preserve
reported results and keep unavailable EV distinct from zero. Selection never
uses the cards or payout of the hand being scored.

`short_deck_reference` provides bounded exact enumeration for certification.
It is not the installed native backend and is not enabled for imports or
historical backfill. The pinned poker-eval binding does not expose a
profile-aware Short Deck evaluator. Connecting a capable backend to
HandsStove, all-in EV and replay after SQL reload remains pending.

Run the reference and policy tests with

```sh
python -m pytest -q tests/test_ranking_profiles_1594.py
```

The tests cover the three published flop scenarios, both straight/trips
orders, seat swaps, invalid cards, ambiguous profiles and date boundaries.
No native room history is included in these synthetic controls.
