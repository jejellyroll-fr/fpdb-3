# What fpdb does while you play

Rooms ban real-time assistance and limit which tools may run beside their
client. This page says, feature by feature, what fpdb does during play and
what it only does afterwards, so you can check it against your room's rules
before you risk your account. It is also written for room security teams.

**Your room's terms prevail.** This page describes fpdb; it does not say what
any room allows. Rules change, often without notice: read your room's current
terms, and ask its support or integrity team when a feature is not clearly
covered.

## What fpdb never does

- It never shows a recommended action: no "fold", "call" or "raise", no
  best-play hint, no colour that means "do this".
- It never computes a solver strategy, an equity or an ICM figure for the hand
  you are playing. Equity and EV figures are computed for finished hands, after
  import.
- It never sends a click, a keystroke or any other input to a poker client, and
  never opens, closes, seats or sits out at a table.
- It never sends your hands or statistics anywhere by itself. Your database
  stays on your machine (or on the database server you configured); sharing a
  hand is something you do, from the Replayer's *Share…*. The update check asks
  GitHub for the latest version number, nothing more.

The solver review is a manual export of a finished hand to a separate program,
started from the Replayer or a Hand Viewer. The HUD process cannot start it: a
test (`tests/test_fair_play_guard.py`) fails if anything the HUD loads can reach
the export, or if any fpdb module gains code that sends input to another
program.

## During play

| Feature | What it reads | What it shows |
| --- | --- | --- |
| **Auto Import** | The hand history files your room writes, as they appear | Nothing at the table; the hands go into your database |
| **HUD** (and FastHUD on fast-fold tables) | Your database; the operating system's list of windows, for each table's title and position | Statistics on the players at the table, computed from the hands in your database: rates such as VPIP or 3-bet, sample sizes, notes |
| **Popups** | Your database | More statistics on one player, when you click their HUD |
| **Auto Notes** | Your database | Notes on players, from rules you wrote, built from hands already imported |
| **Dynamic HUD panels** — off until you turn them on, and only in a room whose reviewed rules allow them: none yet | The current hand as fpdb knows it (see below) | Which group of a player's historical statistics shows, chosen by the situation: preflop, single-raised pot, facing a c-bet… |
| **Position panels** | The seat's position in the hand being played | Only in a room whose reviewed rules allow a positional HUD: none yet. Elsewhere every position panel shows, stacked |
| **Winamax live context** | Winamax's own client log, and the table's accessibility tree (the request a screen reader makes) | Seats and the current street, used to place the HUD; the street is not used to pick panels while Winamax has not approved them |
| **Session Guard** | Your imported hands | Your session's result, duration and hands, and an alert when a limit you set is reached. Informational only ([session-guard.md](session-guard.md)) |
| **Live capture** (SwC client tap) — off until you turn it on, and kept in its own package | The client's own traffic | Nothing at the table: it turns the traffic into hands to import ([live-capture.md](live-capture.md)) |

Everything a HUD shows is a player's *history*: what they did in the hands your
database holds. Dynamic panels choose which part of that history to show, but
never show anything about the hand being played that the table does not already
show you. How live each source is, and what fpdb refuses to guess, is in
[the Dynamic HUD guide](hud-dynamic-guide.md#what-is-live-and-what-is-not).

Turning dynamic panels on asks first, with what the rooms below say about them,
and the HUD ignores panel rules until you have said yes, whatever wrote them: a
HUD package, the pack gallery or a hand edit of `HUD_config.xml`. The answer is
kept in `dynamic-panels-consent.json`, beside `HUD_config.xml`; deleting it
turns them off again, at the next update of a table already showing them.

A yes never overrides a room. fpdb decides, room by room and in code, whether
the HUD may show position-bound panels, dynamic panels and live context at its
tables, and a room nobody has reviewed gets the static HUD only. PokerStars on
every regional site, Winamax, the iPoker network under every skin's own name,
and every other room keep the static HUD today:
[what the HUD does in each room](hud-room-compatibility.md).

The All-in or Fold stat set includes averages of the equity and EV players had
in their *past* all-ins (EqK, EqR and their EV stats). They describe finished
hands, but a room that limits which statistics may show in game can still count
them: leave them out of your HUD there.

**Which hands are in your database matters.** The HUD's statistics come from
whatever you imported, including hands you did not play yourself (a bought or
shared database, a public dataset). Rooms that ban datamining, PokerStars and
Winamax among them, also ban using such hands: keep them out of the database
your HUD reads.

## After the session

These never run inside the HUD and have no view of the table:

- **Study Explorer, Research Browser, Range Explorer** — questions over your
  database.
- **Tournament research and ICM** — bubble factors and ICM figures for finished
  tournament hands ([icm.md](icm.md)).
- **Graphs, Replayer, Hand Viewer, leak detector, profitability and EV**.
- **Solver review** — exports one finished hand to
  [PreflopAdvisor](preflop-hand-review.md), a separate program, when you click
  *Solver review…*.

Some rooms forbid study tools, equity calculators or reference material *while
their client is running*, even with no table open. Where that is the rule,
close the client before opening these.

## Rooms

What each room's own page says, with GG and CoinPoker checked on **29 December 2026**. It is a
pointer, not advice: follow the link and read the current version.

| Room | Its rules | What concerns fpdb |
| --- | --- | --- |
| PokerStars | [Prohibited programs, tools and services](https://www.pokerstars.com/poker/room/prohibited/) | Statistics shown in game may come only from hands you played, and may not change automatically with the game state: fpdb never shows dynamic or position-bound panels at its tables. Equity, ICM and range tools, reference material and GTO solutions are prohibited while PokerStars runs, even with no table open. |
| Winamax | [Règlement poker](https://www.winamax.fr/cgu-poker?LICENSE=FR), "Aide extérieure au jeu" | Trackers that store your own statistics and the opponent statistics you gathered while playing are listed as allowed. Dynamic range software, equity and ICM calculators, solvers and "certain dynamic features of Hand2Note" are listed as prohibited. Anything not listed needs their prior approval: fpdb keeps dynamic and position-bound panels off at Winamax tables until its integrity team approves them. |
| iPoker (Betclic Poker, PMU Poker, FDJ Poker, Bet365.fr Poker, Barrière Poker, Unibet Poker, Win2day Poker, ChampionPoker and the other skins) | No official network page reviewed yet | Third-party HUD documentation reports positional and dynamic HUDs as not allowed on the network: fpdb keeps them off under every skin's name. |
| GGPoker | [Security and Ecology Policy](https://ggpoker.com/network/security-ecology-policy/), version 20261029, §§2 and 7.2–7.3, read 29 December 2026 | The policy limits importing to tracking one's own results and expressly prohibits third-party import or conversion from tables or PokerCraft. It also prohibits sharing one's histories with another party. Closing the client does not remove these restrictions. fpdb recognises GG formats for technical compatibility, but this does not establish permission to import them. No HUD, Auto Import or live capture runs for GG. |
| Unibet.fr | [Règlement poker Unibet.fr](https://xauth.unibet.fr/fr/document/4/poker/pdf?operateur=34), article on fair play (read 13 November 2026) | Prohibits real-time assistance (advice, actions, optimal-strategy calculators), "software compiling and analysing opponents' game data (data mining…)" and seating scripts. It does not name trackers or HUDs, and the client itself offers an optional opponent-tendency service. Whether an HUD that shows statistics from your own hands counts as data mining is **not stated: ask Unibet's support before relying on it**. Keep your database to hands you played. fpdb keeps dynamic and position-bound panels off at Unibet tables until Unibet confirms what it may do. Unibet may scan for running software. |
| CoinPoker | [Third-party tools policy](https://coinpoker.com/third-party-tools/), read 29 December 2026 | The policy prohibits third-party HUDs and tracking in connection with gameplay, and strategic assistance while the client is open. It permits personal study subject to those restrictions and prohibits mass data analysis. fpdb supports manual import of exported cash text after the session, with no HUD, Auto Import or live capture. Confirm any uncertain use with CoinPoker support. |
| BetRivers | No official page found; PokerTracker support (2026-02-27) reports that it does not permit third-party HUDs | fpdb imports BetRivers' exported hand histories after the session only: no HUD or Auto Import runs for it. |
| ACR Poker / WPN (Americas Cardroom, BlackChipPoker, TruePoker, Ya Poker, WinningPoker) | [Security & Game Integrity Policies](https://www.acrpoker.eu/security/), read 6 November 2026 | Numeric HUD statistics are allowed only from hands you played, with nothing from the hand in play (§4.1.3). fpdb shows only the static HUD at these tables, and only hands one of your configured screen names played feed it. See [ACR / WPN in detail](#acr--wpn-in-detail). |
| Any other room | Its terms of service, often a "third-party tools" or "fair play" page | Check before using the HUD or a live capture. Until a room is reviewed, fpdb shows only the static HUD at its tables. |

### GG and CoinPoker compatibility checks

The [GG summary implementation in PR 148](https://github.com/PokeitCo/fpdb-chaz/pull/148)
interprets the unlabelled start time as Eastern time. fpdb uses the computer's
local time zone, as it does for GG hands. Confirm the machine's zone before
interpreting timestamps. Both implementations count the bounty in the buy-in.
fpdb also accepts either order of the fee and bounty by treating the smaller
amount as the fee. This is ambiguous for unusual entries, so verify those
amounts against the source. Multiple summaries retain their source order,
including repeated tournament IDs, for the importer to resolve.

CoinPoker's manual folder import recognises exported cash text and configured
hero aliases without enabling the HUD. A recognised format or a successful
test does not establish operator approval. GG's policy in particular applies
to third-party import and conversion even after closing the client.

### ACR / WPN in detail

From ACR Poker's [Security & Game Integrity Policies](https://www.acrpoker.eu/security/),
read 27 November 2026 (#719). This is how fpdb reads them, **not an approval by
ACR**: their rules prevail and may change.

On 2 January 2027, the public policy landing page announced a new §4.3
entitled “Forbidden Non-Poker-Related Tools”. Subsequent access redirected to a
geographic restriction page, so the complete revised section could not be
verified. The section references below reflect the earlier review. Recheck
them with ACR before relying on them. Written clarification remains pending
and no live permissions have been expanded.

| Rule | What it says | What fpdb does | Status |
| --- | --- | --- | --- |
| §4.1.3 | HUDs with numeric statistics, only from hands you took part in, nothing from the hand in play | Static HUD only at WPN tables. Its statistics come from completed, imported hands that one of **your configured WPN screen names** played. Any other hand (an imported archive, someone else's history, which names its own hero) is kept but feeds no HUD statistic: not at import, not in session statistics, not when the HUD cache is rebuilt, and a database imported before this rule has its WPN rows refilled once. Without a configured WPN screen name, no WPN hand feeds the HUD | Allowed, enforced |
| §4.1.5, §4.1.8 | Bankroll and leak tracking; automatic notes from your own hands | Reports after the session. Auto-notes are written only from hands one of **your configured WPN screen names** played, like the HUD statistics; the notes a database made from other WPN hands before this rule are removed once (the hands stay) | Allowed, enforced |
| §4.2.1–4.2.4 | No bots, live recommendations, current-hand odds or real-time ICM/Nash/EV/GTO assistance | fpdb has none at the table: the preflop advisor, ranges and solver tools are post-session study screens, not HUD panels | Not offered |
| §4.2.5–4.2.6 | No automatic, context-sensitive chart retrieval during play | Dynamic panels, which pick statistics by situation, are off at WPN tables whatever the consent | Off |
| §4.2.7, §4.2.10 | No mass datamining of hands you did not play; no automated seat selection | fpdb collects nothing itself and has no seating tool; hands you did not play reach neither the HUD nor the auto-notes | Not offered |
| §4.2.8 | No hotkeys conditioned on the live situation | fpdb defines no table hotkeys | Not offered |
| §4.2.11 | Do not alter or cover the client's own table graphics | The HUD draws its own windows beside or over the table; where they sit is up to the layout you choose. Keep them off the client's graphics | Your layout |
| §4.3.1–4.3.3 | Virtual machines, remote access and some environments are restricted | Outside fpdb's control | Your setup |
| §4.3.0 | A broad ban on third-party software, next to §4.1's permissions | fpdb does not read it as overriding §4.1, but has no written clarification | **Pending ACR clarification** |

Manual check for a new table layout: open a cash and a tournament table at the
client's default size and resized, and make sure no HUD block or popup covers
the action buttons, the cards, the pot or the client's own indicators. Record
results per skin and layout using the
[ACR / WPN validation record](acr-wpn-validation.md).
