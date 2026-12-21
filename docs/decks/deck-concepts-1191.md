# Four-colour card concepts (#1191)

Status: concept review. The proof does not add a selectable pack or change the
default deck.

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

## Evidence and next review

The SVG sheet was rendered with Qt 6.11.1 on macOS 27.0.1 arm64 at the native
2× display scale and visually checked at its included 30 × 42 and overlapping
sizes. It is still a static proof, not a render through fpdb's `Deck` loader.
No design is approved for shipping yet.

The next review should load these concepts through the real Qt `Deck` path at
20, 30, 35, 36, 52, 64 and 65 logical px, at DPR 1 and 2, then inspect the
grayscale and colour-vision simulations and the three felt values. Record
accept/revise/defer for each concept. The provisional recommendation is Pro
4C; keep the existing user choice and default unchanged until that review and
the outlined glyph rights are complete.
