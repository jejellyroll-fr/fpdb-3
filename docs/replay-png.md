# Anonymous PNG export of a public spot (#1117)

Parent epic: #1108 (replay sharing). This document describes
`fpdb_3_legacy/replay_png.py`, the epic's first visual deliverable: a
forum-readable PNG of one selected decision, rendered from the **sanitized**
scene only.

## The pipeline

```
selected frame ──#1113──▶ DecisionCutoff + PrefixHand ──#1111──▶ PublicHandView
                                                                      │ aliases
                        ┌─────────────────────────────────────────────┘
                        ▼
               anonymous spot hand (replay_png.build_spot_hand)
                        │  a real Hand subclass instance, every attribute
                        │  rebuilt from the allowlisted prefix and view
                        ▼
               #1115 offscreen render (replay_render.render_frame_image)
                        ▼
               SpotPng ──▶ png_bytes() / save() (atomic, neutral file name)
```

* **#1113** (`replay_prefix`) cuts the hand immediately before the selected
  decision: no ending, no future boards, no opponents' down cards, no
  showdown, no payouts, no private identifiers.
* **#1111** (`replay_share`) builds the allowlisted `PublicHandView` of that
  prefix -- fail-closed visibility checks -- and its deterministic
  `Hero` / `Villain N` seat aliases, numbered by seat.
* **The anonymous hand** is a real `HoldemOmahaHand` / `DrawHand` /
  `StudHand` instance (chosen by the game base), so the renderer's own
  `join_holecards` logic -- card backs included -- applies unchanged. Every
  attribute is rebuilt from allowlisted data: players are their seat
  aliases, actions keep only the fields the renderer reads, identifiers
  (hand id, site, table, time) are neutral, and no raw history rides along.
  Card backs come from the painter's canonical down-card model, never from
  stored cards.
* **#1115** (`replay_render`) paints the decision frame offscreen through
  the shared scene painter: no widget, no grabbed window, no live clock.
  The export passes additive, default-off inputs: an explicit public
  `header_info` line (variant, stakes, street, who is to act), `skin_from_env
  = False` (the built-in theme; no ambient skin reaches a shared image),
  `open_streets` (the cutoff street's opening is dealt even when the model
  would stop before it -- a stud street dealt but not yet bet on), and
  `hero_cards_visible` (the #1111 `hero_cards` option threaded to the
  painter: with `hero_cards=False` the hero's cards become unknown-card
  sentinels in the anonymous hand -- structure preserved, so the right
  number of backs is drawn -- and the painter stops special-casing the hero
  for card visibility; opponents' public face-up stud cards stay).

## Serial rendering (design constraint)

`render_frame_image` swaps the **process-global** gettext builtin and the
numeric-format locale for the duration of a render -- that swap is its
determinism guarantee. Because both are process-wide, `replay_png`
serializes every render through a module-level lock: concurrent export
requests queue, they never interleave, and the calling thread must be the
GUI thread (Qt resources are created there; `Deck` enforces it).

If a future need for concurrent renders appears -- batch export of several
spots -- that is a **design question**, not a workaround: the gettext/locale
scope would have to move out of the process-global state into an explicit
context passed to the renderer.

## Saving

* `SpotPng.png_bytes()` encodes the very image a preview shows, so the saved
  file carries exactly the preview's pixels at the requested resolution.
* `SpotPng.save(directory)` writes to a temporary file in the target
  directory and moves it into place with `os.replace`: a reader never sees
  a partial file. Write failures raise `PngRefused`; cancellation raises
  `RenderCancelled`; in both cases the temporary file is removed.
* The file name comes from `replay_share.suggested_filename(view, "png")` --
  public game facts only (limit, category, table size, kind), the same name
  the text export suggests.
* The PNG carries no text chunks (IHDR/pHYs/IDAT/IEND only), and no private
  identifier appears anywhere in the file bytes.

## Verified vs untested

Verified by `tests/qt/test_replay_png.py` (offscreen, deterministic):

* the decision frame renders at the requested resolution and DPR, aspect
  ratio preserved, preview pixels == saved pixels, byte-identical repeats;
* a Stud8 decision, a tournament, PLO, hold'em and a draw hand export with
  **synthetic private identifiers**: renaming every private field leaves
  the PNG byte-identical, and no sentinel appears in the file bytes, the
  metadata, the file name, the header or the anonymous hand's data;
* opponents keep only face-up stud cards; hold'em/PLO opponents get card
  backs only; the hero keeps their own cards;
* `ExportOptions(hero_cards=False)` is honored end to end: the text view
  drops the hero's reveals, the anonymous hand carries only unknown-card
  sentinels for the hero (structure preserved), and the rendered PNG
  differs from the hero_cards=True render **exactly in the hero card
  region** (pixel-diff bounded by the layout's own cards_rect); in stud the
  hero's up cards hide too, while opponents' public up cards remain;
* atomic save, reported write failures, cancellation without partial files;
* renders are serialized through the module lock (4 concurrent requests,
  peak concurrency 1);
* fail-closed refusals: unknown game base, unknown table size, shared
  seventh-street card, a stud prefix with no second betting street;
* the source hand is never mutated.

Untested / limits (honest):

* **Legibility on mobile and visual QA** need the #1116 fpdb-visual-qa
  procedure (fixtures, fonts, DPR, theme); this PR pins geometry and
  privacy, not aesthetics.
* No live forum post was made; the module performs no network I/O by
  design. The dialog wiring is #1118, which consumes `render_spot_png`.
* Multi-board (run-it-twice) hands are refused upstream by #1111; bomb-pot
  and splash-pot markers are carried as deal-time public facts but their
  double-board rendering is not exercised here.
* A stud prefix cut before the hand's second betting street (the bring-in)
  is refused: the renderer's player model needs one.
* Sit-out players are excluded from the image exactly as the text view
  excludes them.
