# PokerStars.RO

PokerStars' Romanian client is a room of its own, **PokerStars.RO** (site 153), on
PokerStars' network. Its hands used to be filed under PokerStars.COM, the default for
a history that names no skin (#990).

## How a hand is filed there

Nothing in a Romanian history is known to name the skin, so fpdb files a hand or a
tournament summary under PokerStars.RO only on provenance:

- the file lies in a folder **named `PokerStars.RO`** (a whole folder name:
  `PokerStars.ROOM` or `MyPokerStars.RO` do not count), or
- the file lies in the **HH or TS folder you configured** for PokerStars.RO, or
- the hero is mapped to it in `pokerstars_skin_mapping.conf`.

Never on the currency, a plain header or a screen name. A copy of the files anywhere
else is filed by its content, as before: PokerStars.COM.

One exception keeps an older setup working. If PokerStars.RO is **not** enabled and
the `PokerStars.RO` folder is the HH or TS path of another PokerStars site that is
enabled (typically PokerStars.COM, the only place the Romanian client could be set
up before this room existed), its files are filed under that site. That site has
the screen name and the HUD settings, so the HUD shows as it did; a hand filed under
a room that is off had no hero and no HUD. Enable PokerStars.RO to file them there
instead.

## Setting it up

1. In **Site Settings**, enable **PokerStars.RO** and fill in the screen name.
2. Set its **HH** and **TS** paths to the folders the client saves to.
3. Import again if you want older hands moved: hands already imported are not moved.

The HUD attaches to the table window by its title, `… - Tournament <id> Table <n>`,
which is the one the other PokerStars sites use. A 9-max SNG window seen in #990
reads `$0.50 NL Hold'em [Turbo] - 200/400 ante 25 - Tournament 4053509860 Table 1`.

## When the HUD does not show

The HUD log says which link failed. Look for these lines after a hand of the table:

- `HUD attach: table=… site=…`: the HUD found the window. If nothing is drawn, the
  problem is elsewhere (layout, Windows display scaling).
- `HUD creation skipped for hand … db_site=… hud_site=… site_enabled=False`: the
  hand was filed under a site that is not enabled. Enable that site (or
  PokerStars.RO), or import again.
- `HUD not created for hand … hero '…' (site_id=…) not among players`: the screen name of the
  site in `hud_site` is not the one in the hand.
- `Window '…' not found`, followed by `Currently open windows: […]`: the title of the
  table is not the expected one; the second line lists the real titles.

## Notes

- No default folder is set: the client's folder is not documented yet.
- Positional and dynamic HUD panels stay off, as on every PokerStars room, see
  [HUD room compatibility](hud-room-compatibility.md).
- PROVISIONAL: no real Romanian export is in the corpus yet. The tests run
  PokerStars' own layout from a configured folder; they check how hands are filed,
  not that the parser reads every line the client writes.
