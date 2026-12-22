# Illustrated card concepts (#1194): Kyoto, Vitrail and Rodeo

Status: **proofs for review.** No pack is selectable and the default deck is
unchanged. The decisions below are recommendations; the project owner's accept,
revise or defer is pending for each design.

![Kyoto, Vitrail and Rodeo above Pro 4C: four large cards, a six-card hand at 52 percent exposure, viewer thumbnails, a seven-card Stud strip and the back](proofs/concepts-1194-comparison.png)

Drawn by the production `Deck` loader at DPR 2, with the shipped Pro 4C as a
reference. The columns are A♠ K♥ Q♦ J♣ at 70 × 95, those four plus T♠ 8♥ at 52%
exposed width (52 × 70), the same six at 30 × 42 apart and overlapped, a Stud
strip at 36 × 50, and the back.

Vector proofs with the same rows on the same felt:
[Kyoto](proofs/kyoto_4c-review.svg), [Vitrail](proofs/vitrail_4c-review.svg),
[Rodeo](proofs/rodeo_4c-review.svg).

## Recommendations

| Concept | What works | Reservation | Recommended | Owner decision |
|---|---|---|---|---|
| Kyoto | The whole card has the suit colour, so it shows at any overlap. Ivory index at 5.8:1 or better. | Every index is ivory: only the ground and the pip's shape tell suits apart. | Accept | Pending |
| Vitrail | Clear index pane, and a strip of coloured glass that stays visible under an overlap. | Busiest of the three below 40 px. Its files are the heaviest. | Accept | Pending |
| Rodeo | Four landscapes that differ by outline as well as colour. | Lowest heart contrast (5.19:1). The rope is only a brown edge below 50 px. | Accept | Pending |

## The illustrations

| Suit | Kyoto | Vitrail | Rodeo |
|---|---|---|---|
| Spades | Breaking wave on indigo | Smoked slate glass | Charcoal mesas |
| Hearts | Blossoms on scarlet | Ruby glass | Terracotta sunset |
| Diamonds | Mountain and sun on deep blue | Sapphire glass | Blue mountains |
| Clubs | Bamboo on jade | Malachite glass | Green cactus |

Each suit's scene is a short list of filled paths in the source, so it can be edited
or reused alone. All thirteen ranks of a suit share it. Vitrail has one window in
four colours. Its mockup had a diamond with mismatched marks: the index and both
pips are now the same blue, and a test checks it. Kyoto's sun is gold, because
red on a diamond could be read as a heart.

## Small sizes

![All thirteen ranks of each pack at 30 by 42, drawn directly and reduced from 70 by 90, magnified three times](proofs/concepts-1194-small.png)

DPR 1, magnified three times. For each pack the first row is drawn at 30 × 42, as
in the hand viewers: `Deck` leaves the scene, rope and glass out below 36 logical
pixels (#1192). The second row is drawn at 70 × 90 and scaled down, as the replayer
does for small Open Face boards, so the scene stays.

The scene keeps at least 4 units from the rank and corner pip and never touches the
outline. Tests check both for every face and for the T variant. The second pip, and
Kyoto's seal around it, are not decoration and stay.

## Weight and rendering cost

| Pack | Shapes per face | KB per face, mean (max) | KB for 52 | Back, KB | ms per face: 30 × 42 | 36 × 50 | 70 × 95 |
|---|---:|---:|---:|---:|---:|---:|---:|
| Kyoto | 8–9 | 7.8 (10.9) | 406 | 68 | 0.05 | 0.10 | 0.14 |
| Vitrail | 8 | 16.3 (19.2) | 849 | 61 | 0.05 | 0.21 | 0.29 |
| Rodeo | 9–11 | 10.5 (14.9) | 548 | 20 | 0.05 | 0.17 | 0.23 |
| Pro 4C | 4 | 1.0 (1.8) | 52 | 9 | 0.04 | 0.04 | 0.07 |
| Carbon | 6 | 3.5 (4.3) | 181 | 7 | 0.08 | 0.18 | 0.16 |
| goodall | 12–46 | 17.2 (86.9) | 893 | – | 0.45 | 0.51 | 0.72 |

Shapes are `path` and `rect` elements. Times are the median of nine passes over the
52 faces, parsing included, with `QSvgRenderer` at DPR 2 on one Mac: they rank the
packs and are not a budget. Each costs more than Pro 4C and less than the
historical goodall. `Deck` then serves a face from its cache. Tests hold a face to
12 shapes and 24 kB, and a back to 80 kB.

## Contrast

WCAG ratio of the rank and corner pip against the stock under them.

| Suit | Kyoto | Vitrail | Rodeo |
|---|---:|---:|---:|
| Spades | 13.10 | 11.03 | 11.27 |
| Hearts | 6.49 | 6.64 | 5.19 |
| Diamonds | 6.16 | 7.34 | 6.32 |
| Clubs | 5.81 | 6.65 | 5.72 |

All are above 4.5:1. The spades and Vitrail's diamonds reach the preferred 7:1.

## Separation between overlapping cards

Two cards of the same suit, so that only the outline separates them. Highest
contrast between the edge and the stock, below the index, for the weakest suit:

| Size | Kyoto | Vitrail | Rodeo | Pro 4C | Solid 4C |
|---|---:|---:|---:|---:|---:|
| 30 × 42, DPR 1 | 3.11 | 3.30 | 3.07 | 3.26 | 2.57 |
| 30 × 42, DPR 2 | 5.81 | 10.19 | 8.62 | 10.14 | 5.02 |
| 52 × 70, DPR 1 | 5.40 | 8.32 | 7.46 | 8.56 | 4.66 |

Kyoto has dark cards and a light outline, like the shipped Solid 4C. The table
compares the edge with the stock, not with the scene: where Vitrail's dark glass
runs to the edge, the outline is less distinct and the clear pane separates the cards.

## In the replayer

![Two boards and a four-card hand in each pack, with gold and violet winning frames](proofs/concepts-1194-replayer.png)

Rendered by the replayer's offscreen path from the synthetic double-board hand
(#1116), magnified twice. Left to right: Kyoto, Vitrail, Rodeo. Both frames stay
visible. Gold, brass and rope are thin or duller than the winning frame. The rope
follows the whole edge, so it is the one to check in play.

## Without colour, and on other felts

Greyscale, then simulated protanopia, deuteranopia and tritanopia. In greyscale,
hearts, diamonds and clubs have nearly the same tone in every pack, as in the
shipped ones: the shape of the pip tells them apart, and in Kyoto and Rodeo the
scene helps.

| Closest pair (CIE76) | Kyoto, grounds | Vitrail, inks | Rodeo, inks | Pro 4C, inks |
|---|---|---|---|---|
| Normal vision | 35 ♠♦ | 39 ♠♣ | 43 ♠♣ | 58 ♠♣ |
| Protanopia | 14 ♥♣ | 11 ♥♣ | 7 ♥♣ | 13 ♥♣ |
| Deuteranopia | 31 ♥♣ | 22 ♠♣ | 25 ♠♣ ♥♣ | 24 ♥♣ |
| Tritanopia | 15 ♦♣ | 18 ♦♣ | 14 ♦♣ | 19 ♦♣ |

Rodeo's terracotta and green are the closest pair, under protanopia.

![The three packs in greyscale and three colour-vision simulations](proofs/concepts-1194-vision.png)

![The three packs on dark and light felt](proofs/concepts-1194-felts.png)

## Sources and rights

The editable sources are `tools/deck_sources/{kyoto,vitrail,rodeo}_4c.json`. All
ranks, suits, scenes and backs are new geometry drawn for fpdb-3: no typeface was
outlined and no third-party artwork was used. The licence is AGPL-3.0-only.

Each source already generates its 52 faces and a back. To look at one, write it
outside `gfx/cards`:

```bash
python tools/generate_card_decks.py tools/deck_sources/kyoto_4c.json --output /tmp/gfx/cards/kyoto_4c --back /tmp/gfx/cards/backs/kyoto_4c.svg
```

```bash
python tools/deck_review_sheet.py /tmp/sheet.png kyoto_4c --graphics /tmp/gfx
```

An accepted design ships by generating it into `gfx/cards`, naming it in the deck
picker and adding it to the #1190 face matrix.

## Not verified

- Windows and Linux screens; every image here comes from macOS.
- The hand viewers, a live HUD, an interactive replayer window and an installed build.
- Recognition by colour-blind players: the simulations are not a user test.
