# Draw exchange boundaries

The SQLite round-trip controls in
`tests/test_draw_boundary_roundtrip_1614.py` compare the source, stored hand,
text export and reparse.

- A walk before the first draw has no exchange rows.
- A fold after the second draw and a returned wager do not create a third draw.
- The PokerStars control excludes folded players from later draws and keeps
  the all-in player's observed third-draw PAT. Reimport and cache rebuild
  preserve the original exchange sequence.
- A Phenom hero with two visible replacements and unknown discarded identities
  retains three unknown slots and two replacements after SQL reload. Text
  export reports the unsupported partial exchange without inventing cards.

Run `python -m pytest -q tests/test_draw_boundary_roundtrip_1614.py`.
These controls use the bundled PokerStars fixture and synthetic Phenom hands.
Other room exports and server backends remain outside this check.
