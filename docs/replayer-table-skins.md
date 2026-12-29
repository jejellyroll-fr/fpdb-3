# The look of the replayer's table

The replayer draws its own table. You can give it another look with a **skin**: a folder of drawings for the felt, the edge
of the table, the seats and the background.

## Choosing one

In the replayer, click **Table skin…**. Each line of the list is shown on the hand you are looking at:

- **Built-in table** is what fpdb draws when nothing is chosen.
- The skins that come with fpdb, such as **Obsidian**, are listed under it.
- **Choose a folder…** adds a skin you have on your computer.

**OK** applies the choice and keeps it for the next time. The hand, the action on screen and your card deck do not change.
The deck has its own button, and choosing one does not touch the other.

A skin does not have to draw everything. The dialog says which parts it draws; the built-in table does the rest. Names,
stacks, cards, bets and the tournament's details are always written by fpdb.

## Going back

Click **Table skin…**, then **Reset**, then **OK**.

If the folder was moved or deleted, or if its files cannot be read, the replayer draws the built-in table. Your choice is
kept, in case the folder is on a drive that is not plugged in. **Reset** forgets it.

## Which choice wins

| | |
| --- | --- |
| `FPDB_REPLAY_SKIN` | a folder named in the environment fpdb was started from. It wins while it is set, and is never saved. It is meant for people who draw skins |
| your saved choice | kept in `HUD_config.xml`, as the `replayer_skin` attribute of `<general>` |
| neither | the built-in table |

A skin that comes with fpdb is saved by name (`pack:` followed by its folder in `gfx/replay-skins`), so it is still found
after an update or when a portable copy is moved. Your own folder is saved with its full path.

A new choice shows at once in the replayer where you made it. A replayer that was already open in another window takes it
the next time it opens.

## Images you share

Pictures made with **Share…** use the built-in table whatever skin is chosen: a drawing you downloaded may not be yours to
publish.

## Skins that come with fpdb

A skin is added to `gfx/replay-skins` only when its author has agreed to it being distributed with fpdb. Each one carries a
`README` with its author, its origin and its licence.

| Skin | Drawn by | Look |
| --- | --- | --- |
| **Obsidian** | Beezus Fuffoon | a piano-black rail with a purple line, a slate felt, steel seats and a circuit background. The table has straight sides, and the seats follow them |

Obsidian draws every part a skin can draw, the tournament header included. Its files and its `README` are in
`gfx/replay-skins/obsidian`.
