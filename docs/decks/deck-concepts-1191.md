# Four-colour card concepts (#1191)

Status: the three designs ship as selectable packs, `pro_4c`, `solid_4c` and
`jumbo_4c`, each with a matching back. The default deck is unchanged
(`simple`, back `back04`). See [Shipped packs](#shipped-packs); the sections
before it are the original concept review.

![Three four-colour card concepts shown as standard faces, 52 percent overlap, 30 by 42 thumbnails, and a seven-card Stud strip](proofs/three-candidates-1191.svg)

The sheet uses the requested A♠ K♥ Q♦ J♣ row, a six-card PLO6 overlap strip
with 52% of each preceding card exposed, 30 × 42 viewer thumbnails, and a
seven-card Stud strip. It also shows both T and 10. Suit marks are separate
vector paths so their silhouettes remain distinct without color. Rank text is
proof lettering only; a production pack needs licensed outlined paths.

## Existing deck comparison

These are the current source faces, rendered at the same native 140 × 190 SVG
canvas for a direct visual comparison. Each row is A♠ K♥ Q♦ J♣.

| Existing pack | Current faces |
|---|---|
| `simple_4color` | <img src="../../gfx/cards/simple_4color/s_a.svg" width="56" alt="simple_4color ace of spades"> <img src="../../gfx/cards/simple_4color/h_k.svg" width="56" alt="simple_4color king of hearts"> <img src="../../gfx/cards/simple_4color/d_q.svg" width="56" alt="simple_4color queen of diamonds"> <img src="../../gfx/cards/simple_4color/c_j.svg" width="56" alt="simple_4color jack of clubs"> |
| `simple_flat_4color` | <img src="../../gfx/cards/simple_flat_4color/s_a.svg" width="56" alt="simple_flat_4color ace of spades"> <img src="../../gfx/cards/simple_flat_4color/h_k.svg" width="56" alt="simple_flat_4color king of hearts"> <img src="../../gfx/cards/simple_flat_4color/d_q.svg" width="56" alt="simple_flat_4color queen of diamonds"> <img src="../../gfx/cards/simple_flat_4color/c_j.svg" width="56" alt="simple_flat_4color jack of clubs"> |
| `colour` | <img src="../../gfx/cards/colour/s_a.svg" width="56" alt="colour ace of spades"> <img src="../../gfx/cards/colour/h_k.svg" width="56" alt="colour king of hearts"> <img src="../../gfx/cards/colour/d_q.svg" width="56" alt="colour queen of diamonds"> <img src="../../gfx/cards/colour/c_j.svg" width="56" alt="colour jack of clubs"> |

## Initial review

| Concept | Strength | Risk | Initial decision |
|---|---|---|---|
| Pro 4C | Familiar pale face; colored rank and pip stay together in the exposed left corner; the quiet lower-right pip remains secondary. | The condensed rank and the secondary pip need actual 30 × 42 glyph review. | **Recommend as first candidate** for Qt review. |
| Solid 4C | Strongest separation between faces in a crowded PLO6 strip; white index and pip do not rely on suit color alone. | Full-bleed color is visually heavier; check the color-vision simulations and light felt. | Keep as alternate for players who prefer colored faces. |
| Jumbo 4C | The left rail and large rank survive overlap; useful direction for Stud and PLO6. | Rail, watermark and pip compete at 30 × 42; likely needs a compact variant with the watermark removed. | Revise the compact composition before review. |

The initial rank and suit ink ratios below use WCAG relative luminance against
the stated face fills. They clear 4.5:1 for every suit, but do not reach the
preferred 7:1 for every suit. These are color-token checks, not a claim that
the small rendered glyphs have been certified.

| Suit | Pro/Jumbo ink on `#FBF8EE` | Solid white index on suit fill |
|---|---:|---:|
| Spades `#172033` | 15.31:1 | 16.27:1 |
| Hearts `#C5223D` | 5.38:1 | 5.72:1 |
| Diamonds `#1758C7` | 6.07:1 | 6.45:1 |
| Clubs `#087650` | 5.32:1 | 5.65:1 |

## Shipped packs

![The three packs above simple_4color, simple_flat_4color and colour: four large cards, a six-card hand at 52 percent exposure, viewer thumbnails, a seven-card Stud strip and the back](proofs/packs-1191-comparison.png)

Drawn by the production `Deck` loader at DPR 2. The columns are A K Q J at
70 × 95, the six-card hand at 52% exposed width (52 × 70), the same cards at
30 × 42 apart and overlapped, a Stud strip at 36 × 50, and the back.

| Pack | What changed from the concept | Decision |
|---|---|---|
| Pro 4C | Taller condensed rank, corner pip enlarged, lower-right pip in full ink instead of a tint. | **Accept, and first candidate for a future default.** |
| Solid 4C | Hearts, diamonds and clubs darkened for contrast. The lower corner carries a mirrored index. A light edge separates the cards. | **Accept** as the alternative for players who want coloured faces. |
| Jumbo 4C | Rank about 1.5 times as tall as Pro's; the watermark is a flat pale tint cut at the face edge, clear of the index. | **Accept.** Its index is the largest of the three in Stud and PLO6. |

The project owner approved all three designs on 22 December 2026. The default
stays `simple`; changing it is a separate decision.

Vector proofs of A K Q J, to zoom or print:
[Pro 4C](proofs/pro_4c-four.svg), [Solid 4C](proofs/solid_4c-four.svg),
[Jumbo 4C](proofs/jumbo_4c-four.svg). The sheets on this page are PNG because
they show the pixels the application draws.

**Against the existing packs.** Overlapped at 52%, `simple_flat_4color` loses
most of its suit mark, and `colour` cuts its ranks and never draws a suit.
`simple_4color` keeps both, with a rank about half the height of Pro's. The new
packs keep the whole rank and pip in the exposed strip.

**T or 10.** Both fit the strip. At 30 × 42 the T is the more open glyph, and
the 10 is what `simple_4color` and `simple_flat_4color` draw, so the packs draw
10. `--ten-as-t` builds the T variant under the same `*_10.svg` names.

**Contrast** (WCAG, rank and pip against the face):

| Suit | Pro / Jumbo | Solid |
|---|---:|---:|
| Spades | 15.31:1 | 13.48:1 |
| Hearts | 5.38:1 | 6.85:1 |
| Diamonds | 6.07:1 | 7.32:1 |
| Clubs | 5.32:1 | 6.71:1 |

**Without colour.** The sheet below repeats the three packs in greyscale, then
simulated protanopia, deuteranopia and tritanopia. In greyscale, hearts,
diamonds and clubs have nearly the same tone in every pack, and under
tritanopia diamonds and clubs come close; the pip's shape is what tells
them apart, so it stays in the index at every size.

![The three packs in greyscale and three colour-vision simulations](proofs/packs-1191-vision.png)

### Sources and rights

The editable sources are `tools/deck_sources/*.json`. Ranks, pips, watermarks
and backs are original geometry drawn for fpdb-3: no typeface was outlined and
no third-party artwork was used. The licence is the project's, AGPL-3.0-only.
Every pack carries its version, credit, licence and hashes in
`generated-manifest.json`.

Rebuild a pack and its back, or add `--check` to compare without writing:

```bash
python tools/generate_card_decks.py tools/deck_sources/pro_4c.json --output gfx/cards/pro_4c --back gfx/cards/backs/pro_4c.svg
```

Redraw the comparison sheet:

```bash
python tools/deck_review_sheet.py sheet.png pro_4c solid_4c jumbo_4c simple_4color simple_flat_4color colour
```

### Not verified

- Rendering on Windows and Linux screens. The images above come from macOS.
- The packs inside the Replayer, the cash and tournament hand viewers, a live
  HUD, and an installed build. The deck picker was checked.
- Recognition by colour-blind players: the simulations are not a user test.
