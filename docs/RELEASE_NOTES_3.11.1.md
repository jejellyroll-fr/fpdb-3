# FPDB 3.11.1

A fix release for the iPoker rooms (Bwin.fr, PMU Poker, Betclic Poker,
ChampionPoker and the other skins), reported the day 3.11.0 came out.

## iPoker auto-import

- **A hand retried by Auto Import is read again from its first line.** When
  the last hand of a read is not finished, Auto Import reads it again on the
  next pass. For iPoker the retry started 7 characters inside the hand, so a
  hand in the middle of a session could no longer be identified ("Could not
  identify as a PMU Poker hand") and was never imported. The same correction
  covers the other files split on a closing marker (Boss, Everest, Merge,
  OnGame).

## Parser Debugger

- **A failed iPoker hand replays with its game type.** Hands set aside during
  an import are now captured with the session header, which holds the game
  type, stakes, table and hero. Before, every hand after the first one of a
  file replayed as "could not determine game type" instead of its real
  reason. Hands captured before 3.11.1 keep their old text: clear them from
  *Hands to debug* once you have updated.
- **A hand the importer sets aside is shown as partial, not as a crash.** The
  hands of a session you only watched, where every seat is "Player <seat>",
  are set aside while no hand of the session names who sat where. The
  debugger reported them as a crash that "would stop the importer"; the
  importer only skips them.

## GP statistics

- **GP Limp counts only first-in calls.** Calls after another player has
  limped no longer increase the GP Limp numerator. Existing `HandsPlayers`
  rows keep the old counters until the affected hand histories are re-imported;
  rebuilding `HudCache` alone copies those existing values and does not repair
  them.

## Release notes

- The 3.11.0 notes now give the Parser Debugger its own section.
