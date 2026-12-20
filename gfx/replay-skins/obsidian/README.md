# Obsidian

A dark table for the replayer: a piano-black rail with a purple line, a slate felt, steel seats and a circuit background.

**Drawn by Beezus Fuffoon.** Adapted for fpdb's replayer, with their agreement, from the files they sent on
14 December 2026.

## What it draws

| File | Draws | Changed from the original |
| --- | --- | --- |
| `background.svg` | behind everything | no |
| `table_felt.svg` | the felt | a clipping path that Qt ignores was removed; the drawing is the same |
| `table_frame.svg` | the rail, over the felt | the purple glows no longer spill onto the felt, as in the designer's own assembled preview; the felt is cut out of the shapes rather than masked |
| `player_frame.svg` | a seat | enlarged to fill its page, so the name does not cross the border |
| `player_active_frame.svg` | the seat that has just acted | the same, and the line at the bottom is lower, under the text |
| `tournament_header.svg` | behind a tournament's title | the two lights are beside the badge; they were under the first letters |

`skin.json` says that the table has straight sides, so the seats follow it.

fpdb draws everything else: names, stacks, actions, cards, bets, the dealer button and the pot. The controls, the action
history and the inspector keep their usual look.

## Seeing it

From a source checkout, with fpdb's Python environment active:

```sh
FPDB_REPLAY_SKIN=gfx/replay-skins/obsidian python fpdb_3_legacy/fpdb.pyw
```

Then replay any hand.

## Licence and origin

Every file here is original work by Beezus Fuffoon, with no third-party image or font: the lettering is drawn as shapes.
The files are distributed with fpdb under its licence, the GNU Affero General Public License, version 3 or later.
