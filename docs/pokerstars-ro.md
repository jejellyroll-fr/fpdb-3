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

## Setting it up

1. In **Site Settings**, enable **PokerStars.RO** and fill in the screen name.
2. Set its **HH** and **TS** paths to the folders the client saves to.
3. Import again if you want older hands moved: hands already imported are not moved.

The HUD attaches to the table window by its title, `… - Tournament <id> Table <n>`,
which is the one the other PokerStars sites use.

## Notes

- No default folder is set: the client's folder is not documented yet.
- Positional and dynamic HUD panels stay off, as on every PokerStars room, see
  [HUD room compatibility](hud-room-compatibility.md).
- PROVISIONAL: no real Romanian export is in the corpus yet. The tests run
  PokerStars' own layout from a configured folder; they check how hands are filed,
  not that the parser reads every line the client writes.
