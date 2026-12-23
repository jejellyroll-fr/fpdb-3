# Deck face rendering matrix (#1190)

## Automated render coverage

`tests/unit_legacy/test_deck_pixmaps.py::TestRealArtworkAtEveryTarget` renders each of the 52 rank/suit identities from the shipped `simple`, `simple_4color`, `simple_flat_4color`, `colour`, `goodall`, `pro_4c`, `solid_4c`, `jumbo_4c`, `eclipse_4c`, `circuit_4c`, `carbon_4c`, `riviera_4c`, `sundae_4c`, `tempo_4c`, `orbit_4c`, `prism_4c`, `pop_4c`, `kyoto_4c`, `vitrail_4c`, and `rodeo_4c` decks through the production `Deck.card()` path. It compares each result pixel-for-pixel with an independently aspect-fitted `QSvgRenderer` reference at 30×42, 41×52, 70×90, and 140×180 logical pixels, at both DPR 1 and DPR 2. Each deck instance is reused for its 52 faces, avoiding repeated inventory scans. Below 36 pixels the reference leaves out the decoration a face marks as removable (#1192). The 8,320 renders catch missing/misnamed assets, wrong face selection, physical-size errors, and stretching or placement differences at these sizes.

Existing tests in the same module cover transparent corners and insets, card backs, deterministic rerenders, and light/dark backgrounds. `tests/qt/test_card_pixmaps.py` covers the viewer/replayer draw sites and DPR 1/2 muck composition.

## Local visual review performed

- Host: macOS 27.0.1 arm64, Python 3.12.14, Qt 6.11.1, native macOS style.
- Display: 1512×982 logical pixels, 1512×859 available, DPR 2.
- Evidence source: local synthetic SVG proof sheets from #1191 and the repository's static deck assets; no hand histories or player data.
- The #1191 sheet was rendered with Qt and visually inspected at native size. It demonstrates A♠ K♥ Q♦ J♣, a six-card PLO strip at 52% exposed width, 30×42 thumbnails, and a seven-card Stud strip. It is a concept sheet, not a screen from the Deck loader or an integrated viewer.
- The shipped #1191 packs were drawn through `Deck` with `tools/deck_review_sheet.py` (offscreen platform, macOS) and inspected: [comparison](../decks/proofs/packs-1191-comparison.png), [greyscale and colour-vision simulation](../decks/proofs/packs-1191-vision.png). Widths 20 to 65 px were checked at DPR 1 and 2 on green, dark and light felt.
- The #1192 packs were drawn the same way, and through the Replayer's offscreen renderer: see [the design review](../decks/deck-concepts-1192.md).
- So were the #1193 packs: see [their design review](../decks/deck-concepts-1193.md).
- And the #1195 packs: see [their design review](../decks/deck-concepts-1195.md).
- And the #1194 packs: see [their design review](../decks/deck-concepts-1194.md).

## Status and gaps

The face matrix is structural render evidence. It does not certify suit/rank legibility in every asset at native thumbnail size, all backs/unknown placeholders, 0.52 overlap in each game layout, cash/tournament/HUD/Replayer integration, hidden-card privacy in exported frames, theme contrast, narrow-window clipping, or Windows/Linux rendering. Those cases remain **NOT VERIFIED** pending integrated captures and available platform runs. The test matrix also does not replace a human review of all 884 deck/identity combinations.

No default deck is changed by this work.
