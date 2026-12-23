# Four-colour card deck design specification

**Status:** proposal for visual review. This document defines constraints for new packs; it does not replace or silently restyle the selectable legacy decks.

## Goals

- Make rank and suit recognizable on a 30×42 viewer card and in partially covered Omaha or Stud hands.
- Keep face assets deterministic, self-contained SVGs that `QSvgRenderer` can draw in source and packaged builds.
- Preserve the existing card identity mapping (`s_2` … `c_a`), loader API, backs, hidden-card behavior and explicit user deck choices.

## Master canvas and safe areas

| Property | Requirement |
|---|---|
| `viewBox` | `0 0 140 190` for all faces in a pack |
| Aspect ratio | 14:19; no art may force a different ratio |
| Outer inset | 4 units minimum from the canvas edge |
| Rounded corner | 12 units nominal; keep the outline inside the canvas |
| Corner index safe area | Rank and suit path stay within x=6…63 and y=6…82 |
| Overlap proof | At 52% exposed width, both corner marks remain visible; test all four suits and rank extremes |
| Rank and suit order | Rank above suit in both upright and rotated lower corner |

The 45% left safe area is the visible information zone when another card covers the right half. The index must be composed as one compact unit: no rank, pip or outline may cross x=63. T and 10 use the same encoded rank and both display variants must fit. Court ranks must remain distinct from 10 and from one another.

**Exceptions of the #1191 packs.** Cards overlap sideways, so x=63 is the limit
that matters: `pro`, `solid` and `jumbo` keep it but let the corner pip end
below y=82 (y=95, 92 and 136) to gain a larger rank. `pro` replaces the
rotated lower index with one large pip, and `jumbo` with a pale watermark, as
the issue asks.

**Exceptions of the #1193 packs.** `riviera`, `sundae` and `tempo` also keep
x=63 and end their corner pip lower (y=114, 116 and 118). `sundae` has a corner
radius of 24 units, on its faces and its back. `riviera` crops its lower pip at
the outline's inner edge; the crop is in the source path, so nothing is clipped.

**Exceptions of the #1195 packs.** `orbit`, `prism` and `pop` keep x=63 and
end their corner pip at y=121, 120 and 121. `prism` cuts its corners straight, 15
units along each side, on its faces and its back. `orbit` has dark stock and a light
outline, and `pop` tints its stock per suit. `pop` also prints a keyline and an
offset copy behind its index; both stay left of x=63 and are decoration, so a small
card draws the plain index.

**Exceptions of the #1194 packs.** `kyoto`, `vitrail` and `rodeo` keep x=63 and
end their corner pip lower (y=113, 112 and 112). `kyoto` has its second pip in a
seal at the upper right, and `rodeo` has it there without a seal. Their
illustration, rope and glass are all in the removable `fpdb-detail` group.

## Size variants

Each face is one logical master. Compact, standard and large sizes scale the same playable geometry. A face may put decoration in one `<g id="fpdb-detail">` group, which holds no other group: `Deck` leaves it out below 36 logical pixels, counted at the size finally drawn (#1192). The rule applies to faces only, and the generator's proofs follow it by drawn width. A size-specific composition may not alter card identity, suit silhouette or the corner safe-area contract.

| Rendered card width | Variant | Minimum checks |
|---:|---|---|
| 20–35 px | Compact | Distinguish A, K, Q, J, T/10, 9 and 6; suit silhouette and rank both survive overlap |
| 36–64 px | Standard | Rank, corner pip and central pip pattern are legible at 30×42 |
| 65 px and above | Large | Preserve the standard hierarchy; add detail only when it does not compete with the rank or suit |

Use the real `Deck` Qt render path at 20, 30, 35, 36, 52, 64 and 65 px. Include overlapping PLO6 and seven-card Stud strips. Recheck at DPR 1 and 2; all measurements are logical pixels unless stated otherwise.

## Artwork and palette

- Draw suit marks as original vector paths with recognizable silhouettes. Do not rely on colour alone.
- Rank marks must be vector paths at runtime. If sourced from a typeface, convert the approved glyphs to paths during authoring and record the font, version, license and conversion provenance in the pack manifest.
- No runtime font dependency, external URL, image payload, script, browser-only feature, `clipPath` or SVG filter.
- White face stock, dark neutral outline, transparent outside the face. Keep the face independent of felt, chips and HUD themes.
- Candidate four-colour tokens for proofing (not yet a default): spades `#14213D`, hearts `#B00020`, diamonds `#005EB8`, clubs `#006B3C`.
- Relative-luminance contrast on white is 15.97:1, 7.33:1, 6.38:1 and 6.63:1 respectively. Rank contrast must be at least 4.5:1; target 7:1. Essential suit silhouettes must reach 3:1 against adjacent face regions.
- The generator test renders each ace SVG at 30×42 logical pixels and checks an actual opaque suit-colour glyph pixel against the white face. These checks cover the candidate palette token at small size; they do not certify recognition, grayscale, colour-vision simulation or the final authored artwork.
- Heart, diamond, club and spade must remain identifiable in grayscale and common colour-vision simulations. Check the actual small glyphs, not only the palette swatches. Document any exception before a design is approved.
- The approved two-colour fallback uses red hearts/diamonds and dark spades/clubs while preserving all four different shapes.

## Front, back and hidden information

- Face masters and card backs use separate templates and asset directories.
- A back contains no rank, suit, mirrored face index or other identifying mark. Every hidden card uses the same configured back regardless of face identity.
- State definitions: **front** shows the face; **back/hidden** shows the configured shared back; **folded** shows a neutral folded marker with no rank, suit or identity detail; **unknown** uses the existing explicit placeholder. A folded marker is not a hidden-card back and must not expose the original face.
- Folded cards, hidden cards and unknown-card placeholders remain governed by the existing loader and replayer rules; the art pack cannot reveal face identity through a back or fallback.
- A missing or invalid face falls back through the existing explicit placeholder path. It must not silently switch to another face or another user pack.

## Review matrix

Before multiplying a design into 52 files, compare contact sheets for A♠, K♥, Q♦, J♣, T♠ and 10♣, plus 6, 8 and 9. Review all of these conditions:

1. Compact, standard and large sizes at DPR 1 and 2.
2. 52% horizontal exposure over neutral, light and dark felt.
3. Grayscale and colour-vision simulation.
4. Two-colour fallback, one card back, folded card and placeholder.
5. Cash, tournament, HUD, Replayer, Hand Viewer and seven-card Stud composition.

Record the reviewer, date, accepted palette and any per-size simplification. A contact sheet is a design proof, not Qt or installed-build certification.

## Generator contract for #1189

The generator consumes editable sources outside selectable deck directories and emits exactly 52 stable files per approved pack. Its inputs are explicit rank paths, suit paths, palette tokens, layout templates and pack metadata. It must provide:

- A deterministic check-only mode and reproducible output hashes.
- A four-card proof and 52-face sheet at requested sizes.
- Validation for missing, duplicate, mismatched and blank faces; T and 10 map to the same rank identity.
- A manifest with pack/version, source hashes, generator version, attribution and licenses.
- No overwriting of unrelated decks, user packs or backs.

Generated assets must pass `QSvgRenderer` validation and the existing deck loader without changes to runtime card identity or packaging paths. New default selection waits for a separate visual review.

The initial tool accepts one JSON source manifest with `pack` (`id`, `version`, `license`, `attribution`), `palette`, `ranks`, `suits` and `courts` objects. `layout` selects a composition: `classic` (the default, and the only one that draws `courts`), `pro`, `solid`, `jumbo`, `eclipse`, `circuit`, `carbon`, `riviera`, `sundae`, `tempo`, `orbit`, `prism`, `pop`, `kyoto`, `vitrail` or `rodeo`. The `jumbo`, `circuit` and `riviera` layouts need `watermarks`, `outline_suits` and `cropped_suits` respectively. `orbit` and `prism` need `shades` and `lights`; `pop` needs `bursts`. The final three layouts need per-suit `scenes`: paths and colour tokens from back to front, stretched over the card inside its outline. Each layout also needs its listed per-suit palette tokens: `detail` for the decorated layouts, `rail` for `circuit` and `carbon`, `inlay` and `brush` for `carbon`, `wave` for `sundae`, `paper` for `tempo`, `shade` and `light` for `orbit` and `prism`, `shadow` and `burst` for `pop`, and `shade`, `tint`, `light`, `line` (plus `strand` for `rodeo`) for the illustrated layouts. `palette.face` and `palette.rank` take one colour or one per suit. An optional `back` object is written by `--back`, which refuses to replace a back it did not generate, and `ten_as_t` is drawn instead of 10 with `--ten-as-t`. Rank and suit path data use a normalized 100×100 coordinate system. The generator currently accepts only one playable path per rank or suit; size-specific paths are rejected until runtime and proof rendering support them consistently. Rank keys match the current loader (`2`…`10`, `j`, `q`, `k`, `a`) and suit keys are `s`, `h`, `d`, `c`. `T` remains an input alias for encoded rank 10 and does not create an extra face file. Generated packs are written to a new isolated output directory with a source hash and per-face hashes. Use `--check` to compare output bytes without writing, and `--proof-four` / `--sheet` / `--proof-review` for SVG contact proofs.
