# Certifying the replayer's tables

What was looked at, what passes and what does not, for the table of the replayer, its
skins and the replayer beside the Tournament Viewer
([#1116](https://github.com/jejellyroll-fr/fpdb-3/issues/1116)). The pictures are not
in the repository: the recipe below draws them again from invented hands.

**Verdict: FAIL.** Hands of seven cards and long names break on every look, because of
the geometry the looks share. The corrected Obsidian skin itself adds no fault. Windows,
Linux and a real display are **NOT VERIFIED**.

## The recipe

```bash
python -m tools.replayer_certification --root /tmp/cert --out /tmp/evidence all \
  --skin obsidian-original=<commit>:contrib/replay-skin-obsidian \
  --skin obsidian-corrected=<commit>:gfx/replay-skins/obsidian
```

It takes about a minute. Both folders must be outside the repository; the command
refuses others. It writes invented PokerStars histories, imports them in a database of
its own, then draws. Your configuration and your hands are never opened.

The skins are optional, and their names are yours to choose. The windows are opened with
the last one named, so put the skin to certify last.

| | this run |
| --- | --- |
| system | macOS (Darwin 27.0.0), Python 3.13.13, Qt 6.11.1 |
| platform plugin | `offscreen`: no real display, work area 800 x 800, scaling 1.0 |
| font | Helvetica asked, Helvetica found |
| fpdb | development at `9b112f0d8`, which has the work of [#1352](https://github.com/jejellyroll-fr/fpdb-3/issues/1352), [#1353](https://github.com/jejellyroll-fr/fpdb-3/issues/1353), [#1110](https://github.com/jejellyroll-fr/fpdb-3/issues/1110), [#1114](https://github.com/jejellyroll-fr/fpdb-3/issues/1114), [#1354](https://github.com/jejellyroll-fr/fpdb-3/issues/1354) and [#1378](https://github.com/jejellyroll-fr/fpdb-3/issues/1378) |
| deck, theme | `simple`; dark (`dark_teal`) and light (`light_blue`) |
| settings | `HUD_config.xml.example`, as shipped: nothing fpdb saved on the machine is used |
| canvas | 1280 x 800 at 1x and 2x; 560 x 426, the canvas of the smallest window |
| windows | 1440 x 900, 960 x 1040 (half of 1920), 900 x 620 (the minimum) |
| tables drawn | 280: 14 hands, 4 looks, up to 3 steps and 3 canvases |

What is in the evidence folder: `sheets/` (the four looks side by side), `excerpts/`
(the six parts #1116 names, twice their size), `windows/` (the real widgets) and
`index.json` (frames, digests, sizes, measures).

### Why a difference can be trusted

- Each look is drawn in a process of its own, with the same code, hand, step, deck,
  font, size and scaling. Only the folder of the skin changes.
- Everything is drawn a second time in other processes. All 280 tables came out with
  the same pixels, so the comparison needs no tolerance on one machine.
- The **geometry** checks are strict and read no pixel: they use the rectangles and the
  card faces the painter was given. They find what is covered, what leaves the canvas, a
  bet nearer another seat than its owner's, a hidden card shown, a missing pot or board.
  Cards are measured where they are painted, face-down ones set lower and winning ones
  set higher included.
- The **text** checks (cut, contrast under 3:1) depend on the fonts of the machine.
  Between two machines, compare those by eye.
- The synthetic skin is flat colours with the same declared shape as the corrected
  Obsidian. The two have exactly the same geometry on all 70 tables, so a geometry fault
  on the corrected skin belongs to fpdb, not to the drawings.

### The skins compared

| | original draft | corrected |
| --- | --- | --- |
| from | `contrib/replay-skin-obsidian` ([#1351](https://github.com/jejellyroll-fr/fpdb-3/issues/1351)) | `gfx/replay-skins/obsidian` ([#1354](https://github.com/jejellyroll-fr/fpdb-3/issues/1354)) |
| commit | `d1b59f8e0e13` | `333cc583a5ad` |
| `background.svg` | `453b7b927ccc` | `453b7b927ccc` |
| `table_felt.svg` | `2f60bb6d9fe9` | `38635333ed92` |
| `table_frame.svg` | `3e28b937fca1` | `32f89d201524` |
| `player_frame.svg` | `2266f314c70b` | `57c2f76bab18` |
| `player_active_frame.svg` | `514b98d4a470` | `e2de8458c1f2` |
| `tournament_header.svg` | `53f86e0716bb` | `0834c09bd6d5` |
| `skin.json` | absent | `703a36b56c3d` |

The original is kept in `contrib/` for the record, and is not the skin to use. Both can be
drawn again from development at `947bed3ca`, where their files are the same.

The digests are the first twelve characters of each file's SHA-256; `index.json` has
them whole.

## The tables, at 1280 x 800

| hand | what it shows | built-in | synthetic and corrected Obsidian |
| --- | --- | --- | --- |
| `holdem-2max` | heads-up | PASS | PASS |
| `holdem-6max` | two folded hands | PASS | PASS |
| `holdem-9max-tournament` | long names, the header | **FAIL**: two names cut (T2) | **FAIL**: the same (T2) |
| `holdem-10max` | eight bets at once | PASS | PASS |
| `plo-side-pots-10max` | a main pot and two side pots | PASS | PASS |
| `plo5-6max` | five cards each | PASS | PASS |
| `run-it-twice-6max` | two runs, two winners | PASS | **FAIL**: an amount won nearer another seat (T3) |
| `double-board-6max` | a bomb pot on two boards | **FAIL**: a bet nearer another seat (T3) | **FAIL**: an amount won nearer another seat (T3) |
| `stud8-8max` | seven cards, high and low | **FAIL**: amounts over the cards (T1) | **FAIL**: the hero's hand covered, and over both neighbours' panels; an amount over the cards (T1) |
| `razz-8max` | seven cards | **FAIL**: cards off the canvas, an amount over them (T1) | **FAIL**: the hero's hand over both neighbours' panels, an amount over the cards (T1) |
| `triple-draw-6max` | three draws | PASS | PASS |
| `mixed-razz`, `mixed-stud` | a change of game in a tournament | PASS | PASS |
| `mixed-stud8` | the same tournament, four hands later | **FAIL**: an amount over the cards (T1) | **FAIL**: the same (T1) |

The two skins share a column because they have the same geometry and the same cut names.

No opponent's hidden card shows before the end of a hand, on any look or size. The
hero's cards are always face up, and every pot and board is there.

On the 560 x 426 canvas every look **fails**: the header is cut on every hand, and on the
corrected skin 9 of the 14 hands have a geometry fault as well (T4).

## What is wrong with the shared geometry

T1 to T6 are on the built-in table or the synthetic skin too. They are not the drawings'.

- **T1. Hands of seven cards.** The layout keeps room for the three cards hidden in a
  stud hand, and the hand grows to seven. With eight seats on a stadium table, the next
  player's cards hide the hero's first two, and the hero's lowered cards overlap the panels
  of both neighbours. The built-in table keeps them apart there,
  but carol's cards leave the canvas on the left. Amounts are drawn over their owner's
  cards on every look. This is the most serious one: the hero cannot read their own hand.
- **T2. Long names.** The name and the stack are centred in the panel and cut on both
  sides: `TheLongestNickname42  2,338,000.00` needs 232 pixels and has 172. The stack
  becomes wrong to the eye, not only short. At half a screen it happens to names of 15
  letters.
- **T3. An amount nearer another seat.** With two boards there is no room above the
  hero: what alice won goes beside frank's panel. On the built-in table carol's bet goes
  beside dave's.
- **T4. The smallest canvas.** Panels touch at ten seats, amounts cover the board, the
  dealer button leaves the canvas, and the first line of the header is cut at half a
  screen too. Folding the inspector gives the ten seats enough width to
  leave only an amount nearer another seat (T3).
- **T5. Folded hands.** A folded stud hand keeps a ghost card for every later street. The
  ghosts are drawn over the live cards beside them and tint them.
- **T6. The header on a light theme.** On the built-in table its second line has a
  contrast of 2.28:1. The skins have dark grounds and no such fault.

## Obsidian, before and after

| excerpt | original draft | corrected | belongs to |
| --- | --- | --- | --- |
| felt alignment | seats follow an ellipse, the drawing is a stadium: panels and cards sit on the rail | seats follow the rail | the skin: no `skin.json` |
| felt glow | purple glows Qt does not clip show in the four corners | gone | the drawing |
| just-acted seat | a rail ornament crosses the frame, the action runs into the line at the bottom | the frame is clear, the text sits higher | the drawing |
| header | two lights under the first letters | moved beside the badge | the drawing |
| long names | cut, and over the edge of the frame | cut, inside the frame | cut: shared (T2); edge: the drawing |
| side pots | three pots, readable | the same | nothing to correct |
| eight stud hands | the hero's hand is whole | the hero's first two cards are hidden | shared (T1), see below |

The last line matters: declaring the true shape of the felt is right, and it is what
brings T1 out. The synthetic skin does exactly the same.

`python -m fpdb_3_legacy.replay_skin_check` agrees: it finds nothing on the corrected
skin, and on the original the clipping path, the mask and the undeclared shape.

Left to the artist, not a fault: the board or the pot covers the FPDB logo in the middle
as soon as there is one.

## The real windows

Offscreen, with fpdb's own widgets, dark and light, English and French.

| case | verdict |
| --- | --- |
| HUD on and off, inspector open and folded, 1440 x 900 | PASS: the six blocks cover nothing, and their players have a real past to show |
| HUD on, half a screen | **FAIL**: two names cut, three in French (T2); header cut (T4) |
| seven-card stud, half a screen | **FAIL** (T1) |
| ten seats with side pots, half a screen | **FAIL**: panels and cards touch (T4) |
| ten seats, 900 x 620 | **FAIL** (T4) |
| English | PASS |
| French | **FAIL**: menus, filters, buttons, dates and amounts are French; the actions on the seats, the names of the streets and the columns of the viewer stay English, because the code does not mark them for translation |
| playback controls, every size | PASS: some are past the edge, and every one is reached by scrolling its row |

### The viewer beside the replayer

One HORSE tournament of 20 invented hands, number 900000001. Both windows are
960 x 1040; the canvas is 562 x 836.

| moment | hand selected | hand replayed | game | step |
| --- | --- | --- | --- | --- |
| before the change of game | 8012 | 8012 | Razz | 29/30 |
| after it | 8013 | 8013 | Stud Hi | 1/22, then 21/22 |
| four hands later | 8017 | 8017 | Stud Hi/Lo | 29/30 |

| case | verdict |
| --- | --- |
| the selected row follows the replayed hand, filters shown or folded | PASS |
| contrast of the selected row | PASS: 17.1:1 dark, 8.7:1 light |
| half a screen, then wide, then half again | PASS: not one pixel differs |
| replayer on the left or on the right | PASS for the contents; see below for the placing |
| `Stakes`, `Position`, `Hands` and `Net` in view | PASS |
| `Game` in view | **FAIL**: past the edge, so a change of game shows only as another number of cards |
| header of the replayer | **FAIL**: its first line is cut (T4) |

## Not verified

- **Windows**: dragging to an edge, <kbd>Win</kbd> with the arrows, the native frame,
  real 125 % and 150 % scaling. The offscreen pictures put two grabs beside each other;
  no window manager placed them. This is what
  [#1378](https://github.com/jejellyroll-fr/fpdb-3/issues/1378) and
  [#1380](https://github.com/jejellyroll-fr/fpdb-3/issues/1380) still need.
- **Linux**, and any machine without Helvetica.
- **A real display**, macOS included: focus, keyboard, colours of the screen.
- **The double board from an import.** PokerStars histories have no such hand, so it is
  given to the replayer as already parsed.
- **The moving animations.** Each picture is taken once they have stopped.

## Seen in passing

- The chip naming the applied filters, above a report, cannot be read when fpdb has a dark
  theme and the system a light one: on macOS with Qt's own platform plugin, its text and its
  ground are both `#ffffff`. Its style asks for the ground of the system's palette
  (`palette(base)` in `active_filter_bar.py`) while its text follows fpdb's theme.
