# The HUD in the Replayer

**Show Dynamic HUD**, in the Replayer's transport row, puts the HUD on the
replayed table
([#986](https://github.com/jejellyroll-fr/fpdb-3/issues/986)). It is the HUD of
the poker tables -- the same windows, the same profile, the same statistics --
with the numbers it had when the hand was dealt.

## One HUD, two tables

A HUD is given a table, seats and statistics, and knows nothing else of where it
is. At a poker client those come from the client's window and from HudCache. In
the Replayer they come from the canvas and from the hands played before the
replayed one. Nothing between the two is written twice:

| Part | At a table | In the Replayer |
| --- | --- | --- |
| windows, blocks, colours, fonts, tooltips, popups, player notes | `Aux_Hud`, `Aux_Classic_Hud` | the same classes, subclassed in `replay_hud_windows.py` |
| numbers | `Stats`, on the row `get_stats_from_hand_aggregated` returns | the same, on the same query |
| what the query reads | HudCache | the hands before the cutoff, summed by HudCache's own rules (`replay_hud_stats.py`) |
| where a window goes | where the user put it over that room | beside the seat the Replayer draws (`replay_hud_layout.py`) |
| dynamic panels | the live feed, or the last imported hand | the decision the frame stands at (`replay_hud_panels.py`) |
| reading | the HUD process | a thread with a connection of its own (`replay_hud_reader.py`) |

A profile edited in the HUD editor therefore shows in the Replayer exactly as it
will at the tables, and a statistic or a block added to the HUD needs nothing done
here.

## The statistics

The live aggregate runs unchanged, except for the table it reads. HudCache is
bucketed by day and already holds the replayed hand and the ones after it, so it is
replaced in the statement by a sub-query with the same columns, over `HandsPlayers`,
of the hands that started **strictly before** the replayed one. The HUD preferences
still apply: which stakes and table sizes count, the hero's own settings, and the
date range, counted back from the hand instead of from today.

`aggregate_before_sql` refuses to run if the live query stops naming HudCache the
way it expects: better no HUD than numbers with the future in them.

* A player met for the first time has a window too, with no sample in it.
* The smallest stack of the table is taken from the stacks at the deal.
* Stacks, M-ratio, who covers whom and bounties are read off a hand, at a table the
  last one played. Here they are those the replayed hand began with: the way it ends
  is not shown before it is played.
* The *starting hands* popup statistic reads a whole history file, hands after this
  one included, so it stays empty.
* Analytics cells run their own definition with the same cutoff.
* The notes and colours of a player are the user's, as they are today.

A hand with no start time has no "before", so it has no HUD, and the line under the
table says so.

## The windows

They are children of the canvas: they move, resize and close with the Replayer and
are never over another application. Each is placed beside its seat, clear of the
names, the cards, the board, the pot and one another; amounts and chips then go
around the windows. A window that is already placed does not move when another one
appears. When a small window leaves no clear room the text shrinks with the table,
to three quarters of its size and no further, and the windows that still do not fit
go where they cover the least. None is dropped.

A window can be dragged, and keeps its place by the chair until the Replayer is
closed. A middle click puts it away for the hand, and a right click opens the
profile's popup. **Nothing is saved**: the positions of the tables and
`HUD_config.xml` are never written from here, and there is no table menu.

Whether the hero has a window is the profile's choice, as at a table: a profile
made of several blocks shows none unless it sets `show_hero_hud`.

The profile is the one the game has in the configuration, profile rules included.
Another one chosen in the Replayer is kept for the next hands of that game.

## Dynamic panels

The panels are the rules the profile has in *HUD Preferences > Dynamic Panels*. The
player to act gets those of the decision in front of them. Players waiting get
those of the street, from the rules that test nothing about a seat. A player who
folded keeps the profile's static blocks only.

The live switch, the consent and the room policy are about tables being played, and
are not asked: the box in the Replayer is its only switch.

## Never beside a game in progress

The Replayer is a post-session screen ([fair play](fair-play.md)). Before the first
read of a hand, the Session Guard's own rule is asked whether a session is in
progress. If one is, or if the question cannot be answered, the HUD stays shut and
says why.

## Asking Research

**Research this decision...**, in the options, asks Research about the player
to act at the frame on screen
([#987](https://github.com/jejellyroll-fr/fpdb-3/issues/987)). The question is
the HUD's own population (`replay_research_handoff.py`):

* **who and which game**: `hud_point_in_time.context_filters` over the seat's
  population -- the player on that room, the game, the limit, the currency, the
  stakes band of the profile, cash or tournament -- with the table sizes and
  the window of the replay HUD's question;
* **before when**: the hand's start time, strictly. It travels on the query as
  `Query.cutoff`, and as the `hand_before` filter for the views and the
  drill-downs that only take filters; both compile to the same predicate;
* **which spot**: the street and the seat of the action the frame waits for.
  Nothing of the action itself, which is the future.

It opens on what the player did there, action by action, and the Research
window is the replay's own: it closes with it, and **Back to the replay**
returns to the hand and the frame it came from, found again by the action it
waits for. The frame must wait for a betting decision -- not a posted blind,
a draw or the end of the hand -- and the Session Guard is asked first, as for
the HUD. How the window keeps the bound is in
[research-browser.md](research-browser.md#a-question-from-the-replayer-987).

## What it costs

One read per hand and profile, on the reader's thread, and none for a step: every
frame of a hand has the same past. The last sixteen answers are kept, so going back
to a hand is free. An answer that arrives after the user moved on is dropped, and
the hands passed on the way are not read at all. With the box off, nothing is read
and no thread is started.

The read counts hands instead of looking up a cache, so it grows with the history of
the players seated: on SQLite, two players with 65,000 hands each took 0.8 s on an
Apple silicon laptop.

## Tests

| File | What it holds |
| --- | --- |
| `tests/test_replay_hud_stats.py` | every column equal to the live aggregate when the cutoff is after the last hand, and the cutoff, ties, late imports, ranges and hero settings |
| `tests/test_replay_hud_hand.py` | stacks, M-ratio and bounties as the hand began, never as it ended |
| `tests/test_replay_hud_layout.py` | every window placed, clear of the table from two to nine players, and steady |
| `tests/test_replay_hud_panels.py` | which seat gets which panel |
| `tests/test_replay_hud_reader.py` | one read per hand, stale answers, failures, the Session Guard, and the thread's end |
| `tests/test_replay_research_handoff.py` | the same past with another future gives the same Research rows, totals and hands, none at or after the cutoff; numerator against denominator; the bound kept by presets and every rebuilt query; three SQL backends |
| `tests/qt/test_replayer_research_handoff.py` | the window, the locked population, refusals, and two replays each returning to its own hand and frame |
| `tests/qt/test_replayer_hud.py` | the same text and size in every cell as the HUD of a table, dragging, resizing, popups, panels, and that nothing is written |
