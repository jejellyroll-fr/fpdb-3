# Deck overlap checks

Run the local Qt checks with

```bash
FPDB_RUN_DECK_OVERLAP_QA=1 QT_QPA_PLATFORM=offscreen python -m pytest -m qt tests/unit_legacy/test_deck_overlap_1190.py --junitxml=/tmp/fpdb-deck-overlap.xml
```

The test renders synthetic PLO6 rows using the replay scene at 0.52 card
spacing, with simple four-colour, Orbit, Prism and Pop! assets. It checks
30×42, 41×52 and 70×90 at DPR 1, 1.5, 2 and 3. Each exposed strip is compared
with a separately painted prefix, including any earlier artwork visible
through transparent areas. Additional checks cover two rows, unknown backs
and a deliberately substituted face. The existing `test_deck_pixmaps.py`
checks individual faces against their SVG sources.

The JUnit properties record the revision, OS, Qt version, platform plugin,
font and synthetic background. Record the command alongside results from each machine.
These checks do not certify rank readability, native window placement, HUD
or viewer integration. Native Windows and Linux runs and visual review
remain separate. Keep local captures outside Git.

## Scenes outside this check

Hold’em, PLO4, PLO5, Stud up and down cards, and Draw are not covered.
Light and dark felt, enlarged sizes, and other spacing settings still need
visual checks on the target platforms.
