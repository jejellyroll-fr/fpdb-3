# PLO river population studies (#1060)

The PLO study pack answers preflop and flop/turn questions about four- and
five-card Omaha. This page documents the family that reads the **river** of a
single-raised pot, heads-up, between the button and the big blind — and it is
meant to be read before the numbers, because most of what makes them honest is
in how the population is cut rather than in the percentage that comes out.

Open them from **Research → Study Explorer**, choose **Game** = *Pot-Limit Omaha
4c*, and look under **Single-Raised Pots → river**. They are not offered under
*Pot-Limit Omaha 5c*: see [Variant, limit, stake, room](#variant-limit-stake-room).

## The cohort is fixed before the decision

A river study measures one decision, and the population is everything the
player could have known at that moment — never anything that happened after it.
Two mechanisms enforce that.

**The line.** A study names an exact, ordered history: which seat did what, on
which street, in which order. It is a named entry in
`fpdb_3_legacy/action_lines.py` and the query engine compiles it to a chain of
actions of the same hand, each with a lower `actionNo` than the decision and
each later than the one before it. An action numbered *after* the decision
cannot satisfy the chain, so a line can only ever describe the past.

**The first action of the street.** A bet-or-check opportunity is the actor's
*first* decision on that street. Without that condition the button's own river
bet also matches the button's later answer to a check-raise, which is a
different spot with a different denominator. The studies that measure an
opportunity declare `first_action_on_street`.

The shipped lines, verbatim:

| Line | History (in order) |
| --- | --- |
| `srp_btn_two_barrels` | BTN raises, BB calls · flop BB checks, BTN bets, BB calls · turn BB checks, BTN bets, BB calls |
| `srp_btn_two_barrels_bb_checked` | the same, then the river: BB checks |
| `srp_btn_two_barrels_bb_checked_btn_bet` | the same, then the river: BB checks, BTN bets |
| `srp_btn_two_barrels_bb_bet` | the two barrels, then the river: BB bets |
| `srp_btn_flop_barrel_turn_checkback` | BTN raises, BB calls · flop BB checks, BTN bets, BB calls · turn BB checks, BTN checks |
| `srp_btn_flop_barrel_turn_checkback_bb_checked` | the same, then the river: BB checks |
| `srp_btn_flop_barrel_turn_checkback_bb_bet` | the same, then the river: BB bets |

A line constrains the *named* actions in order; it does not forbid a third
player from acting between them. That is why every river study also pins
`players_in_hand = 2`: the line says "this happened", the filter says "and
nobody else was there".

## The studies, and what each one counts

| Study | Seat measured | Opportunity (the denominator) | Reads |
| --- | --- | --- | --- |
| BTN bet flop and turn, BB checked | BTN | every river decision after the two barrels | bet rate, check-back rate, sizes, SPR, texture, stack, results, button's blockers |
| BB faces the third barrel | BB | every BB answer to the button's river bet | fold / call / raise, sizes faced, bluff breakeven, bettor's blockers |
| BB first to act after two barrels | BB | the BB's first river decision | check rate and lead rate over one denominator |
| BTN bet the flop, checked back the turn | BTN | the river after the check-back | bet rate, check-back rate, sizes, texture |
| BTN faces the probe after checking back | BTN | the answer to the BB's river lead | fold / call / raise, sizes faced, breakeven |
| BTN faces the BB lead after two barrels | BTN | the answer to the BB's river lead | fold / call / raise, sizes faced, breakeven |

"Fold, call and raise" are three readings of **one** population: the
opportunities are the decisions that faced a bet, the numerators are the ones
that folded, called or raised, and the three numerators add up to the
denominator. Every panel shows the denominator beside the rate, and the source
hands panel opens exactly the hands behind it.

Reaching a river this way needs all of it: a raise that the big blind called,
a bet and a call on the flop, and — depending on the study — a bet, a check or a
call on the turn. That is a narrow population, and a narrow population is
*sparse* long before it is wrong. The evidence block says so.

## The blockers of the player being answered

Once the hand-state classifier knows what the **bettor** held, a responder's
fold rate can be read against it. Two things make that join honest:

* it is the bettor's row, on the same hand and the same street, never the
  responder's own cards — the responder's are unknown exactly when the fold
  matters, and guessing them would invent the feature being measured;
* a decision with no classified bettor row is `not_classified`, not "no
  blocker". Roughly a third of a real river population never showed.

The panels are grouped by a blocker profile with a fixed precedence, because a
four-card holding can block several things at once: **nut flush blocker** first
(it is what a river decision is about), then **other blocker**, then **no
blocker**, with **not_classified** kept apart.

These panels are **gated twice**, and a gated panel reports why instead of
drawing an empty chart:

* by the game — the classifier reads Hold'em and four-card Omaha high only, so
  the panels are refused on a five-card or Hi/Lo population;
* by the population — when no decision in it carries the feature, the panel is
  unavailable ("the bettor's cards were never shown"), because a rate over zero
  known rows is not a rate of 0%.

The action studies themselves never read the classifier. A database imported
before hand states existed still answers bet, check, fold, call and raise.

## The breakeven reference

A bet of `B` into a pot of `P` wins money as a pure bluff exactly when the
opponent folds more often than `B / (P + B)` — half pot needs one fold in three,
pot needs one in two. The **Sizes faced, with the bluff breakeven** panel shows
that number beside the measured fold rate for each size.

It is arithmetic and nothing else. It is not a recommendation, not a GTO
frequency, and not a target: it ignores the bettor's range, the responder's
range, what happens when the bet is called and everything the earlier betting
said. The panel says so in its own words, and
`fpdb_3_legacy/river_breakeven.py` attaches that sentence to every reference it
produces.

An **imported** reference — somebody's solved frequency — is a different object.
It carries a `policy_context` (the spot, depth, rake and sizes the policy was
solved under) and a `provenance` (where the numbers came from), and it refuses
to exist without either. It is never merged into an observed rate: one is what
the population did, the other is what a model said.

## What the evidence block reports

Above the panels, a river study reports:

| Reported | Why it is there |
| --- | --- |
| decisions, hands, players, sessions | 400 decisions from two regulars is not 400 observations |
| the window actually covered | the date filter is what was asked; the window is what was found |
| games, limits and rooms spanned | two games or two rooms are never averaged without saying so |
| known bettor states vs all decisions | a feature-conditioned cut covers that part only |
| an interval per rate | Wilson, widened by a design effect over the players and sessions |
| caveats | the population is conditioned on the betting that created it, showdowns are censored, small clustered samples are hints |

The interval is computed from the cluster counts (the smaller of players and
sessions), with an intra-cluster correlation of **0.05** declared in
`research_uncertainty.DEFAULT_ICC` — an assumption, not a measurement. When the
database records no players and no sessions, the interval is reported as
unavailable rather than quoted narrow.

## Variant, limit, stake, room

| Slice | How it is held | What happens if you forget |
| --- | --- | --- |
| Variant | `game = omahahi`, and the study is offered for 4c only | five-card hands would enter a four-card blocker cut |
| Limit | `limit = pl` | an `Omaha No Limit` hand with the same actions would double the population |
| Stake | a declared `stakes` variable, not a pinned filter | narrowing is the reader's declared choice, and the evidence names the stakes in play |
| Room | a declared `site` variable | the evidence warns when the population spans rooms |
| Format | `tournament = false`, `max_seats = 6`, `players_in_hand = 2` | cash tournament hands or a third player change the spot |

## What these studies never claim

* A rate here is **observed**, never a modelled range. Modelled ranges are not
  drawn and are not implied.
* Realized profit and all-in EV are **results**, not a counterfactual EV of an
  action. The studies ship a realized-result panel; they do not price a
  decision nobody took.
* The population is conditioned on the betting that created it — the hero's own
  bets included when the hero is the bettor. A fold rate against a bet is not
  the fold rate a different betting policy would have produced.
* No live recommendation and no dynamic HUD advice: the studies are offline
  research over the hands already imported.

## The deterministic corpus

`tests/fixtures/analytics/plo_river/` holds eleven six-max $0.50/$1 hands
(one at $1/$2, one recorded no-limit) in which the button raises and the big
blind calls. Between them they cover: two barrels and a fold, a call, a
check-raise, a checked-back river, a probe after a check-back, a bet after a
check-back, a lead after two barrels, a hand that ends on the turn, a flop that
was checked through, a second stake and a no-limit hand at the same stake.
`tests/helpers/plo_river_golden.py` carries the hand count — what each hand
contributes and the totals the tests assert.
