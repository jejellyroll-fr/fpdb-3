# Performance card decks (#1192): Eclipse, Circuit and Carbon

Status: the three designs ship as selectable packs, `eclipse_4c`, `circuit_4c`
and `carbon_4c`, each with a matching back. The project owner accepted all three
as drawn on 22 December 2026. The default deck is unchanged (`simple`, back
`back04`).

![Eclipse, Circuit and Carbon above Pro 4C: four large cards, a six-card hand at 52 percent exposure, viewer thumbnails, a seven-card Stud strip and the back](proofs/concepts-1192-comparison.png)

Drawn by the production `Deck` loader at DPR 2, with the shipped Pro 4C as a
reference. The columns are A♠ K♥ Q♦ J♣ at 70 × 95, those four plus T♠ 8♥ at 52%
exposed width (52 × 70), the same six at 30 × 42 apart and overlapped, a Stud
strip at 36 × 50, and the back.

Vector proofs with the same rows on the same felt:
[Eclipse](proofs/eclipse_4c-review.svg), [Circuit](proofs/circuit_4c-review.svg),
[Carbon](proofs/carbon_4c-review.svg).

## Recommendations

| Concept | What works | Reservation | Recommended | Decision |
|---|---|---|---|---|
| Eclipse | Coloured rank and pip on a near-black card; no rail to misread. | Neighbouring dark cards are separated by the outline alone. | Accept | **Accepted** |
| Circuit | Largest area of suit colour in the exposed strip; the only light stock of the three. | Under simulated protanopia and deuteranopia the spade and club rails come close. | Accept | **Accepted** |
| Carbon | Highest rank contrast; the narrow rail separates the cards. | The gold club rail is the nearest to a replayer highlight, and hearts and clubs share a hue under simulated protanopia. | Revise the gold, review the silver | **Accepted** as drawn |

## Rails and action indicators

![The three packs in replayer frames: a winning hand, two runs with gold and violet highlights, and a five-card Omaha hand](proofs/concepts-1192-replayer.png)

Rendered by the replayer's offscreen path from the synthetic certification hands
(#1116). Left to right: Eclipse, Circuit, Carbon.

The replayer frames a winning card on all four sides. A rail is on the left side
only and stays inside the card's outline. The table gives the distance (CIE76)
from each rail to the nearest colour used for seats, winning cards and runs; a
test keeps it at 15 or more.

| Suit | Circuit rail | Carbon rail |
|---|---|---|
| Spades | 62 | 21 (blinds) |
| Hearts | 38 | 39 |
| Diamonds | 34 | 30 |
| Clubs | 51 | **18** (winning card) |

On a winning club, Carbon's gold rail and the gold frame touch, so the left side
looks thicker. That is the main reason for the "revise" recommendation above.

The action history is a separate list, where colour is on text and never around
a card, so the test leaves it out. Measured the same way, two pairs come close:
Carbon's silver spade rail is almost the grey of posts and discards (distance 3)
and near the grey-blue of checks (10). Every other rail is at 20 or more from
every history colour. Silver is a neutral here, not a signal. Both colours are kept,
as accepted.

## Carbon and Circuit at maximum overlap

![Seven cards at 52 percent exposure, Circuit above Carbon, at 30 by 42 and 20 by 27, magnified four times](proofs/concepts-1192-overlap.png)

30 × 42 and 20 × 27 at DPR 1, magnified four times; 0.52 is the replayer's own
spacing for live cards. Folded cards go down to 0.50, which still clears the
index: it ends before 45% of the card. Circuit shows the suit as a colour field over most of the strip.
Carbon shows it as a thin line and a pip, so it relies more on the pip. Both
keep the whole rank and pip; at 20 × 27 the 10 is the tightest glyph in both.

## Compact mode

Each face keeps its decoration (arcs, speed marks or weave) in one marked group.
`Deck` leaves that group out when the card is drawn narrower than 36 logical
pixels. Rank, pips and rails do not change. Packs without the marker are drawn
exactly as before.

The replayer draws its cards at 70 × 90 and scales them down, so it tells `Deck`
the final width. This matters for Open Face Chinese boards (28 to 48 wide) and
the deck preview. The ordinary table never scales a card below about 38 pixels
of artwork, so it stays above the limit and keeps the decoration.

## Contrast

WCAG ratio of rank / corner pip against what lies under them: the rail for
Circuit, the stock for the others.

| Suit | Eclipse | Circuit | Carbon |
|---|---:|---:|---:|
| Spades | 17.57 / 17.57 | 11.48 / 11.48 | 17.60 / 10.83 |
| Hearts | 7.52 / 7.52 | 5.42 / 5.42 | 17.60 / 5.06 |
| Diamonds | 10.15 / 10.15 | 7.67 / 7.67 | 17.60 / 7.15 |
| Clubs | 12.57 / 12.57 | 7.20 / 7.20 | 17.60 / 7.38 |

Where a weave stroke passes under a Carbon pip the lowest ratio is 3.98:1, for
hearts, above the 3:1 target for suit shapes.

## Without colour, and on other felts

Greyscale, then simulated protanopia, deuteranopia and tritanopia. The pip's
shape is what separates suits whose tones meet.

![The three packs in greyscale and three colour-vision simulations](proofs/concepts-1192-vision.png)

![The three packs on dark and light felt](proofs/concepts-1192-felts.png)

## Sources and rights

The editable sources are `tools/deck_sources/{eclipse,circuit,carbon}_4c.json`.
Circuit's varsity ranks and angular suits are new. Eclipse reuses the ranks and
suits of Solid 4C, and Carbon those of Pro 4C (#1191). All of it is original
geometry drawn for fpdb-3: no typeface was outlined and no third-party artwork
was used. The licence is AGPL-3.0-only.

Rebuild a pack and its back, or add `--check` to compare without writing:

```bash
python tools/generate_card_decks.py tools/deck_sources/circuit_4c.json --output gfx/cards/circuit_4c --back gfx/cards/backs/circuit_4c.svg
```

Redraw the comparison sheet:

```bash
python tools/deck_review_sheet.py sheet.png eclipse_4c circuit_4c carbon_4c pro_4c
```

## Not verified

- Windows and Linux screens; every image here comes from macOS.
- The hand viewers, a live HUD, an interactive replayer window and an installed build.
- Recognition by colour-blind players: the simulations are not a user test.
