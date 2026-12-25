# Anonymizing hand histories in bulk

Prepare copies of your hand histories that no longer carry player names or room
identifiers, check them, and, if you choose to, pack a few hands for a private
handoff ([#1625](https://github.com/jejellyroll-fr/fpdb-3/issues/1625)). La version
française est [ici](hand-history-anonymization.fr.md).

Everything happens on your computer. Nothing is imported into your database,
nothing is sent, and your original files are not modified. A successful export
gives nobody the right to publish your hands.

## What is covered

| | Contributor profile | Developer fixture profile |
| --- | --- | --- |
| Meant for | sharing privately with a maintainer | writing parser test files |
| Rooms | PokerStars, English client, tournament hand histories (HORSE and 8-Game are the first targets) | the rooms listed as supported in the dialog |
| Room identifiers | replaced | kept |
| Private handoff package | yes | no |

A room, language or format outside the contributor profile is refused, tournament
summary files included. It is never handled by the other profile in its place. The
dialog shows the room recognised for each file; the preview then says which
files are refused and why. The developer profile is the one behind
[the fixture tool](../tools/anonymize_hh.py).

## Steps

1. **Check that you may share.** Keep your originals and the list of replacements
   private.
2. Open **Tools → Anonymize Hand Histories…** and add files or folders.
3. Check the room and format found for each file, the player recognised as Hero and
   the replacement names. In Stud and Razz several players have "Dealt to" lines
   because their up cards are public: only you are the Hero.
4. Preview. A batch is ready only when nothing blocks it. Read the message of each
   blocked file, remove or fix it, and preview again.
5. Confirm that you reviewed the copies, the findings and what is kept.
6. Save the copies to a new folder, outside the folders you added.
7. Read the privacy report. It gives counts, the kinds of fields masked and kept,
   what could not be checked and what still identifies the hands.

A synthetic example of the kind of change to expect, with invented names:

```text
Before:  Seat 2: MapleFox (1500 in chips)
         Seat 3: RiverOtter (1500 in chips)
After:   Seat 2: Villain1 (1500 in chips)
         Seat 3: Hero (1500 in chips)
```

The hand number, the tournament number and the table are replaced too. Cards,
stacks, bets and the order of actions are kept, because a test needs them.

## Making a private handoff package

The package is a `.zip` file made for one person to read. It is optional.

- Choose whole validated files, or whole hands by their number in the file. A hand
  is never cut.
- You may tag a selection with a case code of
  [Hand Histories Wanted](https://github.com/jejellyroll-fr/fpdb-3/issues/1619),
  such as `S01`.
- `M02` asks for consecutive hands across a change of game, usually two to five:
  keep the last hand before the change and the first one after it. `M04` asks for
  consecutive hands.
- Save it under a new name, outside the folders you added.

The archive holds `manifest.json` (counts, hand numbers, game types and case codes)
and the selected histories under neutral names such as `hands/file-0001.txt`. It
holds no original, no list of replacements, no log, no screenshot and none of the
hands you left out.

Before the file is written, fpdb reads the archive back, parses the hands again and
compares them with your originals. If a file changed since the preview, if a check
fails or if you cancel, no package is created: preview again.

## Offering hands

fpdb can write a short offer for #1619. It contains the case code and only the
descriptions you pick from fixed lists (room, game, cash or tournament, limit,
stake level, year, language). For example:

```text
S01 · PokerStars · Stud · tournament · FL · low stakes · 2024 · private handoff offered
```

Posting it is up to you; fpdb does not post anything. Do not add hand text, names,
identifiers or file paths to it. Then contact a maintainer to agree on a private
way to send the package, as #1619 explains. Never attach a hand history to a
public issue; see [reporting an issue safely](ISSUE_REPORTING.md).

## Three different permissions

Each one is given separately, and none follows from the previous one
([#386](https://github.com/jejellyroll-fr/fpdb-3/issues/386)).

| Use | What it means |
| --- | --- |
| Private use | a maintainer reads your hands to check a behaviour. This is what a package is for. |
| Reviewed redistribution | a reviewed, anonymized extract is published in the repository. It needs your separate permission and a review. |
| CI | an extract runs in the project's automated tests. It needs its own approval. |

## What anonymizing does not hide

- Anyone who played a hand can recognise it from the stacks, bets and cards.
- The game, buy-in, levels, table size and seats can narrow down a tournament.
- Dates and times, even shifted, keep the pace of the hands.
- A rare situation can be matched against a room's or another player's records.
- Replacement names are consistent, so they still show who played with whom.

Read the copies yourself before you share them.

## Known limits

- A player or account already called `Hero` is refused.
- A player called `Transcript` in a titled file, or two players `Bob` and `Bob:`
  in one hand, block the batch.
- Chat that quotes a deal, a seat line or a hand header blocks its file.
- UTF-16 and CP1252 files, tournament summaries and cash game histories are refused.
  A refused file that was recognised still blocks the whole batch: remove it.
- Some older PokerStars header layouts are refused.
- If FPDB is killed during a batch on Windows, a private copy still open at that
  moment may stay in the temporary folder until the next batch starts.
- The developer fixture profile leaves a recognised file with another extension
  out with a warning, and refuses players already called like its own aliases
  (`Alice`, `Bob`).
- A player called like a word of an event line (`after`, `finished`, `place`,
  `play`) blocks the batch when such a line is present.
- A community package cannot be written inside the folder of a selected file.
- Cards, amounts and the order of play are kept and can identify a game.
