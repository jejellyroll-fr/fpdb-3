# #976 slice-3 visual evidence

**Visual verdict: FAIL.** These are synthetic captures, not real player data.
The `audits/` directories are fpdb-visual-qa skill outputs. The
`supplemental/` directories are real-viewer capture harness output and are
explicitly **not** skill audits. `failed-attempts/` contains manifests and logs
only for NOT VERIFIED attempts; their images are not presented as evidence.

Native Cocoa DPR 2 captures reached 2800×1640 physical pixels from a 1400×820
logical window. Simulated DPR 2 is labelled separately and is not
physical-display evidence. Every final supplemental case and every failed attempt is
listed in the report's per-case appendix and in the raw manifests.

Representative native crops (both are from cases with recorded FAIL verdicts):

- [Cash Annotations, French, native Retina](crops/crop-cash-annotations-native/cash-dark_teal-fr_FR-1400x820-selected-native.png)
- [Tournament Annotations after horizontal scrolling, French, native Retina](crops/crop-tournament-annotations-native/tournament-dark_teal-fr_FR-1400x820-annotations-scrolled-native.png)

The tournament column is offscreen by default and reached through public
horizontal scrolling. Selection contrast fails in both themes and is identical
on baseline controls. See `docs/hand-review-certification-976.md` for all
findings, measurements, NOT VERIFIED cases, and maintainer decisions remaining.
