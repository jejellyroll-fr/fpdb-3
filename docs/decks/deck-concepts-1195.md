# Expressive card concepts (#1195): Orbit, Prism and Pop!

Status: **proofs for review.** No pack is selectable and the default deck is
unchanged. The decisions below are recommendations; the project owner's accept,
revise or defer is pending for each design.

![Orbit, Prism and Pop! above Pro 4C: four large cards, a six-card hand at 52 percent exposure, viewer thumbnails, a seven-card Stud strip and the back](proofs/concepts-1195-comparison.png)

Drawn by the production `Deck` loader at DPR 2, with the shipped Pro 4C as a
reference. The columns are A♠ K♥ Q♦ J♣ at 70 × 95, those four plus T♠ 8♥ at 52%
exposed width (52 × 70), the same six at 30 × 42 apart and overlapped, a Stud
strip at 36 × 50, and the back.

Vector proofs with the same rows on the same felt:
[Orbit](proofs/orbit_4c-review.svg), [Prism](proofs/prism_4c-review.svg),
[Pop!](proofs/pop_4c-review.svg).

## Recommendations

| Concept | What works | Reservation | Recommended | Owner decision |
|---|---|---|---|---|
| Orbit | Highest rank contrast of the three (17.87:1); each suit is a different body: moon, Mars, ringed planet, aurora. | Every rank is white, so only the pip gives the suit. The corner pip is the largest of the three for that reason. | Accept | Pending |
| Prism | Closest to a classic deck; the facets never break a pip's silhouette. | Diamonds are violet, as the issue asks, not blue. Spades and hearts come close under simulated protanopia. | Accept | Pending |
| Pop! | Stock, ink and burst all change with the suit, so it shows at any overlap. | The busiest of the three. Red on coral has the lowest contrast (4.73:1), and the four stocks are nearly one grey without colour. The bursts differ in shape and in the ink of their pip, but share one yellow. | Accept, review the coral | Pending |

The blue diamond is used throughout Orbit; the concept image showed some in red.

## Small cards

![All thirteen ranks of each pack at 30 by 42, drawn directly and reduced from 70 by 90, magnified three times](proofs/concepts-1195-small.png)

DPR 1, magnified three times. For each pack the first row is drawn at 30 × 42, as
in the hand viewers. The second is drawn at 70 × 90 and scaled down, as the
replayer does for small Open Face boards, but with the decoration kept.

Below 36 logical pixels `Deck` leaves out the one marked group (#1192). It holds:

- **Orbit:** the stars, and the craters, dust belts, ring and aurora on the lower pip.
- **Prism:** the facets of the stock and of the lower pip.
- **Pop!:** the halftone, and the keyline and offset print behind the index.

What stays is a whole shape: both pips, and Pop!'s burst with its keyline.
The ordinary replayer table never draws a card narrow enough to lose its decoration
(#1192), so there it is only reduced.

## Contrast

WCAG ratio of the rank, then the corner pip, against the stock under them:

| Suit | Orbit | Prism | Pop! | Pop!, pip on the burst |
|---|---:|---:|---:|---:|
| Spades | 17.87 / 11.87 | 15.53 / 12.13 | 10.76 | 10.96 |
| Hearts | 17.87 / 6.65 | 9.11 / 6.79 | 4.73 | 5.81 |
| Diamonds | 17.87 / 7.50 | 9.72 / 6.95 | 7.00 | 7.73 |
| Clubs | 17.87 / 9.81 | 7.97 / 5.42 | 5.34 | 5.34 |

Pop!'s ink is at least 7:1 on its white offset print. The lit and shaded parts of
Orbit's and Prism's lower pips are at least 3.4:1 on the stock, so no facet opens a
gap in a silhouette.

## Separation between overlapping cards

Two cards of one suit, so that only the outline separates them. Lowest of the four
suits, for the highest contrast between the edge and the stock:

| Size | Orbit | Prism | Pop! | Pro 4C |
|---|---:|---:|---:|---:|
| 30 × 42, DPR 1 | 3.44 | 3.26 | 3.62 | 3.26 |
| 30 × 42, DPR 2 | 7.59 | 10.02 | 10.07 | 10.14 |
| 52 × 70, DPR 1 | 6.94 | 8.58 | 8.92 | 8.56 |

Orbit's outline is light, because the cards are dark.

## In the replayer

![Two boards and a four-card hand in each pack, with gold and violet winning frames](proofs/concepts-1195-replayer.png)

Rendered by the replayer's offscreen path from the synthetic double-board hand
(#1116), and magnified. Left to right: Orbit, Prism, Pop! Both frames stay visible
on every pack. The violet one is close to Prism's diamonds, and the gold one to
Pop!'s bursts, but a frame surrounds the card and those marks do not.

## Without colour, and on other felts

Greyscale, then simulated protanopia, deuteranopia and tritanopia. In greyscale the
pip's shape tells the suits apart, as in the shipped packs.

| Closest pair of pip inks (CIE76) | Orbit | Prism | Pop! | Pro 4C |
|---|---|---|---|---|
| Normal vision | 46 ♠♦ | 49 ♠♣ | 50 ♠♣ | 58 ♠♣ |
| Greyscale | 4 ♥♦ | 1 ♥♦ | 2 ♥♣ | 0 ♥♣ |
| Protanopia | 28 ♥♣ | 16 ♠♥ | 13 ♥♣ | 13 ♥♣ |
| Deuteranopia | 26 ♠♣ | 16 ♥♣ | 26 ♠♣ | 24 ♥♣ |
| Tritanopia | 18 ♦♣ | 25 ♠♦ | 20 ♦♣ | 19 ♦♣ |

Pop!'s stocks are 19 apart or more in normal vision, 12 under protanopia, 10 under
deuteranopia and 7 under tritanopia. In greyscale they are 1 to 7 apart.

![The three packs in greyscale and three colour-vision simulations](proofs/concepts-1195-vision.png)

![The three packs on dark and light felt](proofs/concepts-1195-felts.png)

## Weight of the artwork

There is no raster image, gradient, filter or clip. Stars and halftone dots are one
path each. A face has at most 14 SVG elements, against 20 for Carbon, and weighs at
most 15 KB in Orbit, 4 KB in Prism and 23 KB in Pop!, before compression.

## Sources and rights

The editable sources are `tools/deck_sources/{orbit,prism,pop}_4c.json`. All ranks,
suits, bursts and backs are new geometry drawn for fpdb-3: no typeface was outlined
and no third-party artwork was used. The licence is AGPL-3.0-only.

Each source already generates its 52 faces and a back. To look at one, write it
outside `gfx/cards`:

```bash
python tools/generate_card_decks.py tools/deck_sources/orbit_4c.json --output /tmp/gfx/cards/orbit_4c --back /tmp/gfx/cards/backs/orbit_4c.svg
```

```bash
python tools/deck_review_sheet.py /tmp/sheet.png orbit_4c --graphics /tmp/gfx
```

An accepted design ships by generating it into `gfx/cards`, naming it in the deck
picker and adding it to the #1190 face matrix.

## Not verified

- Windows and Linux screens; every image here comes from macOS.
- The hand viewers, a live HUD, an interactive replayer window and an installed build.
- Recognition by colour-blind players: the simulations are not a user test.
