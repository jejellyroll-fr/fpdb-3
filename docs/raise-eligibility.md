# Raise eligibility in legacy derived stats

`classify_raise_eligibility` is the shared pre-action gate used for preflop and
postflop 3-bet/4-bet chance counters. It excludes a player who has already
acted when a short all-in raise does not reopen action, and excludes a raise
when every opponent has folded or is all-in. It returns a stable reason code
(`raise_open`, `action_not_reopened`, `no_responsive_opponent`, or
`actor_cannot_act`) alongside the boolean.

The legacy parsed action tuples do not retain a complete live-commitment ledger
or the last full raise amount. The helper uses parsed raise increments to keep
an exact `Decimal` threshold and now recognizes cumulative short all-ins once
their increments reach that threshold. It still cannot prove every player's
amount last faced, distinguish live from dead forced contributions, or enforce
fixed-limit caps and pot-limit sizing. Those decisions remain unclassified by
this helper; callers must not use it as a general poker rules engine. Full
coverage requires an explicit per-street betting-state object in the parsed
action stream and migration of the consumers to that contract.
