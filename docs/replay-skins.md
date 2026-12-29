# Drawing a skin for the replayer

The replayer paints its table, its seats and its header in code. A **skin** is a folder of SVG files that replaces some of
those drawings. This page is for the person who draws one: what each file is, how to export it from Inkscape, how to check
it and how to look at it on a real hand.

Every file is optional. A layer you do not supply, or that fpdb cannot use, keeps the built-in drawing; the others still
apply.

## The files

| File | Draws | Reference page |
| --- | --- | --- |
| `background.svg` | behind everything | 1920 × 1080 |
| `table_felt.svg` | the playing surface | 1200 × 660 |
| `table_frame.svg` | the rail, painted over the felt | 1200 × 660, same origin as the felt |
| `player_frame.svg` | a seat | 368 × 100 |
| `player_active_frame.svg` | the seat that has just acted | 368 × 100 |
| `tournament_header.svg` | behind the tournament title | 680 × 116 |

The sizes are references, not limits. SVG scales, so any page with the **same proportions** works: 600 × 330 is fine for the
felt. A page with other proportions is accepted too, and stretched. The felt and the frame have the proportions of the table
the replayer draws, whose height is 0.55 of its width. They were referenced at 1200 × 620 before: such a page still works,
but its drawing comes out about 6.5 % taller than it was drawn, and the round ends of a stadium a little oval. Seats were
referenced at 240 × 88 before: such a page still works, but its drawing comes out flatter than it was drawn.

fpdb writes everything that changes from hand to hand: names, stacks, actions, cards, bets, the dealer button, the pot, the
tournament's name and blinds. Leave all of it out of the drawings. A name in an SVG would be there in every hand.

### The shape of the table

Seats are placed around an ellipse unless the folder says otherwise. For a table with straight sides, add a file named
`skin.json`:

```json
{"felt_shape": "stadium"}
```

The two values are `ellipse` and `stadium`.

## Exporting from Inkscape

1. Make one document per layer. In **File > Document Properties**, set the page to the reference size, in pixels, with the
   viewBox at `0 0` and a scale of 1.
2. Draw inside the page. Where the art should not touch the edge (a glow, a shadow), leave the margin **inside** the page,
   transparent. Do not enlarge or move the page to make room.
3. Draw the felt and the frame in the same document, on two layers, and export each with the other hidden. They are
   stretched to one rectangle, so they line up only when they share a page and an origin.
4. Leave the middle of `table_frame.svg` transparent: it is painted over the felt.
5. Convert lettering that belongs to the art, such as a logo, to outlines with **Path > Object to Path**.
6. Save with **File > Save As > Plain SVG**.

### Effects

fpdb draws SVG with Qt, which is not the engine of Inkscape or of a browser. With the version fpdb uses today, a clipping
path and a blend mode are ignored: what a clip hides shows up. Masks and blurs are drawn, not always identically. The check
below tells you when a file uses one of them. Trust the preview rather than a list: if it looks right there, it is right.

## Checking a folder

From a [source checkout](../README.md), with fpdb's Python environment active:

```sh
python -m fpdb_3_legacy.replay_skin_check path/to/skin --preview preview.png
```

It prints one line per layer, with what to repair:

```text
[ -- ] background.svg: not supplied, the built-in drawing is used
[ OK ] table_felt.svg
[LOOK] table_frame.svg
       - its viewBox starts at 60, 60 instead of 0, 0
         Move the drawing so the page starts at 0, 0; keep transparent margins inside the page.
```

- `--` is a layer you did not supply. That is not a fault.
- `LOOK` is used, and may not look the way you drew it.
- `FIX` cannot be used, or draws nothing in part. The command then exits with status 1.

Your files are only read. Nothing is rewritten.

`--preview` saves the built-in table and your skin side by side, on an invented hand. The image is made by the same code as
the replayer's window. A `.json` file is saved beside it, with what is needed to make the same picture again: the hand, the
size, the theme, the Qt version and a digest of each layer. Neither file holds a path of your computer.

| Option | Use |
| --- | --- |
| `--against FOLDER` | compare with an earlier version of your skin instead of the built-in table |
| `--scenario` | `tournament-9max` (the default), `side-pots-10max` or `cash-6max` |
| `--size 1024x640` | the size of each picture |
| `--dpr 2` | what a high-density screen shows |
| `--theme light_blue.xml` | the light theme |

### Example: a frame that does not line up

The frame on the left was exported with its page at `60 60`. The drawing is the same on the right, with the page at `0 0`.

![The same felt and frame before and after the viewBox is corrected](images/replay-skin-alignment.png)

```diff
-<svg xmlns="http://www.w3.org/2000/svg" viewBox="60 60 1200 660">
+<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 660">
```

## Seeing it in fpdb

The simplest way needs no prompt. In the replayer, click **Table skin…**, then **Choose a folder…**, and pick your folder.
The dialog previews it on the hand on screen and says which parts it draws; **OK** applies it. The folder is read again
each time you click **OK**: after changing a file, open **Table skin…** and click **OK**. The choice is kept for the next
time; **Reset** then **OK** brings back the built-in table. See [The look of the replayer's table](replayer-table-skins.md).

To try a folder without changing your saved choice, set `FPDB_REPLAY_SKIN` to it before fpdb starts. On Windows, in a Command Prompt opened where fpdb is:

```bat
set "FPDB_REPLAY_SKIN=C:\Art\my-skin"
fpdb.exe
```

In PowerShell:

```powershell
$env:FPDB_REPLAY_SKIN = "C:\Art\my-skin"
.\fpdb.exe
```

On macOS or Linux, from a source checkout:

```sh
FPDB_REPLAY_SKIN=~/art/my-skin python fpdb_3_legacy/fpdb.pyw
```

Then replay any hand. The folder is read when the replayer window opens: after changing a file, close that window and
replay the hand again.

The variable lasts as long as that prompt. To return to the built-in table, start fpdb the way you usually do, or clear the
variable first with `set "FPDB_REPLAY_SKIN="` (`Remove-Item Env:FPDB_REPLAY_SKIN` in PowerShell).

## Contributing a skin

Open an issue or a pull request with the SVG files, the output of the check and the previews. Say who drew them and under
which licence fpdb may distribute them: art with no stated licence cannot be shipped. Previews from the command above show
only invented players, so they are safe to post. A screenshot of your own desktop may not be.
