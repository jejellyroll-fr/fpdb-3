# Daylight card concepts (#1193): Riviera, Sundae and Tempo

Status: **proofs for review.** No pack is selectable and the default deck is
unchanged. The decisions below are recommendations; the project owner's accept,
revise or defer is pending for each design.

![Riviera, Sundae and Tempo above Pro 4C: four large cards, a six-card hand at 52 percent exposure, viewer thumbnails, a seven-card Stud strip and the back](proofs/concepts-1193-comparison.png)

Drawn by the production `Deck` loader at DPR 2, with the shipped Pro 4C as a
reference. The columns are A♠ K♥ Q♦ J♣ at 70 × 95, those four plus T♠ 8♥ at 52%
exposed width (52 × 70), the same six at 30 × 42 apart and overlapped, a Stud
strip at 36 × 50, and the back.

Vector proofs with the same rows on the same felt:
[Riviera](proofs/riviera_4c-review.svg), [Sundae](proofs/sundae_4c-review.svg),
[Tempo](proofs/tempo_4c-review.svg).

## Recommendations

| Concept | What works | Reservation | Recommended | Owner decision |
|---|---|---|---|---|
| Riviera | Serif ranks that hold at 30 px; the cropped pip is the largest suit mark of the three. | Lightest strokes of the three; at 20 px the serifs merge into the stem. | Accept | Pending |
| Sundae | Suit colour covers the whole card, so it shows at any overlap. | Lavender and periwinkle are close, and nearly the same under simulated protanopia and deuteranopia. The inks still differ there, but the heart and club inks come close under simulated deuteranopia (14, against 24 for Pro 4C). | Accept, review the lavender | Pending |
| Tempo | Heaviest ranks; the poster shapes stay in the part an overlap hides. | Tomato has the lowest rank contrast (4.70:1). The shapes blur when the replayer shrinks a card. | Accept | Pending |

## Thin serifs at 30 pixels

![All thirteen ranks of each pack at 30 by 42, drawn directly and reduced from 70 by 90, magnified three times](proofs/concepts-1193-small.png)

DPR 1, magnified three times. For each pack the first row is drawn at 30 × 42, as
in the hand viewers. The second is drawn at 70 × 90 and scaled down, as the
replayer does for small Open Face boards.

One pixel is 4.7 card units at this width. Riviera's thinnest strokes are drawn at
4.8 units for that reason, so no hairline disappears. Measured on the foot of
the ace at 30 × 42 and DPR 1, clear of the leg above it, the lowest contrast is 3.58:1;
a test keeps it above 3:1 in the four suits.

## Contrast

WCAG ratio of the rank and corner pip against the stock under them. The lower pip
of Sundae and Tempo can also lie on a wave or a paper block; the last two columns
give the lowest ratio there.

| Suit | Riviera | Sundae | Tempo | Sundae, on a wave | Tempo, on paper |
|---|---:|---:|---:|---:|---:|
| Spades | 13.96 | 11.38 | 15.59 | 7.91 | 11.14 |
| Hearts | 5.37 | 5.26 | 4.70 | 3.76 | 3.45 |
| Diamonds | 5.74 | 6.74 | 7.12 | 4.88 | 5.02 |
| Clubs | 5.91 | 7.14 | 5.71 | 5.39 | 4.17 |

Every rank is above 4.5:1. Only the spades, and Tempo's diamonds and Sundae's clubs,
reach the preferred 7:1. Vermilion and tomato were darkened to pass 4.5:1.

## Separation between overlapping cards

Two cards of the same suit, so that only the outline separates them. Strongest
contrast of the edge against the stock, on its straight part and away from any rank or
pip, for the weakest of the four suits:

| Size | Riviera | Sundae | Tempo | Pro 4C |
|---|---:|---:|---:|---:|
| 30 × 42, DPR 1 | 3.29 | 3.32 | 3.54 | 3.26 |
| 30 × 42, DPR 2 | 10.41 | 9.85 | 11.27 | 10.14 |
| 52 × 70, DPR 1 | 8.88 | 8.61 | 9.76 | 8.56 |

The ivory and cream cards separate as well as Pro 4C. In Sundae's large corners
the thin outline falls to about 2.8:1 at 30 × 42 and DPR 1.

## Geometry and the index

The double rule, waves and paper shapes are in the one group that `Deck` leaves
out below 36 logical pixels (#1192). They keep at least 4 units from the rank and
corner pip, which a test checks for every face and for the T variant. They never touch
the outline, which a test checks in each suit. Riviera's cropped pip and the lower pips are not decoration and stay.

The ordinary replayer table never draws a card narrow enough to lose its decoration
(#1192), so the rule, waves and shapes are reduced there, down to about 38 pixels
of artwork, but not removed.

## In the replayer

![Two boards and a four-card hand in each pack, with gold and violet winning frames](proofs/concepts-1193-replayer.png)

Rendered by the replayer's offscreen path from the synthetic double-board hand
(#1116), magnified twice. Left to right: Riviera, Sundae, Tempo. Every
frame stays visible, but the violet one stands out least on Sundae's lavender spades:
a second reason to review that colour. Frames have small corners, so dark gaps show
at the corners of Sundae's rounder cards.

## Without colour, and on other felts

Greyscale, then simulated protanopia, deuteranopia and tritanopia. In greyscale,
hearts, diamonds and clubs have nearly the same tone in Riviera and Sundae, as in
the shipped packs: the pip's shape tells them apart.

| Closest pair of inks (CIE76) | Riviera | Sundae | Tempo | Pro 4C |
|---|---|---|---|---|
| Normal vision | 45 ♠♣ | 52 ♠♦ | 44 ♠♣ | 58 ♠♣ |
| Protanopia | 33 ♠♣ | 24 ♥♣ | 35 ♠♣ | 13 ♥♣ |
| Deuteranopia | 29 ♠♣ | 14 ♥♣ | 32 ♠♣ | 24 ♥♣ |
| Tritanopia | 18 ♦♣ | 22 ♦♣ | 21 ♦♣ | 19 ♦♣ |

Sundae's stocks are closer than its inks: lavender and periwinkle are 7 apart in
normal vision, 2 under protanopia and 4 under deuteranopia.

![The three packs in greyscale and three colour-vision simulations](proofs/concepts-1193-vision.png)

![The three packs on dark and light felt](proofs/concepts-1193-felts.png)

## Sources and rights

The editable sources are `tools/deck_sources/{riviera,sundae,tempo}_4c.json`. All
ranks, suits and backs are new geometry drawn for fpdb-3: no typeface was outlined
and no third-party artwork was used. The licence is AGPL-3.0-only.

Each source already generates its 52 faces and a back. To look at one, write it
outside `gfx/cards`:

```bash
python tools/generate_card_decks.py tools/deck_sources/riviera_4c.json --output /tmp/gfx/cards/riviera_4c --back /tmp/gfx/cards/backs/riviera_4c.svg
```

```bash
python tools/deck_review_sheet.py /tmp/sheet.png riviera_4c --graphics /tmp/gfx
```

An accepted design ships by generating it into `gfx/cards`, naming it in the deck
picker and adding it to the #1190 face matrix.

## Not verified

- Windows and Linux screens; every image here comes from macOS.
- The hand viewers, a live HUD, an interactive replayer window and an installed build.
- Recognition by colour-blind players: the simulations are not a user test.
