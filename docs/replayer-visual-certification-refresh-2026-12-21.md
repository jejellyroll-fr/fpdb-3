# Replayer certification refresh — 2026-12-21

## Verdict: FAIL

I reran the local synthetic campaign after the recent replayer geometry changes in `development` (`16125b0c0`). The corrected Obsidian skin and the shape-matched synthetic skin still produce identical geometry, so the remaining measured collisions belong to the shared scene layout. The compact scene at 560×426 logical pixels still has card/amount/panel collisions and markers outside the canvas. At the actual 900×620 minimum window used by the certification, the ten-seat case has no measured geometry problems.

## Environment and command

| Item | Value |
| --- | --- |
| Revision | `development` at `16125b0c0` |
| Host | macOS 27.0.0, arm64, Python 3.12.14, Qt 6.11.1, offscreen platform |
| Font / scale | Helvetica / 1.0 |
| Work area | 800×800 logical pixels (offscreen) |
| Looks | built-in, synthetic, original Obsidian draft, corrected Obsidian |
| Captures | 280 tables, 70 comparison sheets; every table rendered twice |
| Reproducibility | 0 changed pixel digests on the second render |

```bash
python -m tools.replayer_certification --root /tmp/fpdb-1116-root --out /tmp/fpdb-1116-evidence all \
  --skin obsidian-original=d1b59f8e0e13:contrib/replay-skin-obsidian \
  --skin obsidian-corrected=333cc583a5ad:gfx/replay-skins/obsidian
```

The generated `index.json` and PNG evidence were reviewed in `/tmp/fpdb-1116-evidence`. The directory is local, outside the repository, and contains only generated hands and images.

## Observed results

| Case | Result |
| --- | --- |
| Synthetic vs corrected Obsidian geometry | Identical across the 70 scene cases |
| 560×426 compact scenes | **FAIL:** 23 measured geometry findings: 18 covered items, 3 items outside the canvas, 2 bets nearer another seat |
| 10-max and PLO side-pot scenes | Cards, board, panels, and amounts still collide in the compact scene; some occur on built-in and corrected Obsidian |
| 8-max Stud8/Razz compact scenes | Card/panel collision in Stud8; dealer button outside the canvas in Razz |
| Windows at 900×620 minimum | No measured geometry problems in the ten-seat built-in or corrected Obsidian capture |
| Half-screen windows at 960×1040 | Long player names remain clipped: the longest needs 197 px and has 118 px; `dave_the_grinder_88` needs 137 px and has 118 px |
| English/French action controls | Some controls are only partly visible in the horizontal control row, but the campaign confirms they remain reachable by scrolling |

Native-size inspection confirmed that the compact 10-max image has the $75 bet over the board, cards crossing a neighboring panel, and the bet nearer another seat. The Stud8 image has seven-card overlaps with the neighboring seat area. In the half-screen window, the longest tournament nickname is visibly truncated. The corresponding corrected Obsidian images show the same layout failures as the synthetic skin.

## Coverage limits

This refresh is an offscreen macOS run. It does not certify native window placement, keyboard focus in real windows, Windows Snap at 100/125/150%, Linux, or native font rasterization. The compact 560×426 scene is distinct from the 900×620 window result and remains a real failure in the tool's strict geometry checks. The older `docs/replayer-visual-certification.md` retains the detailed scenario catalogue and original Obsidian asset comparison.

## Follow-up comparison — compact amount placement

A later four-look rerun used Python 3.13.13 / Qt 6.11.1 on the current development snapshot and the compact amount-placement PR branch. Each campaign rendered 280 tables into 70 sheets twice, with no changed render digests. The built-in, synthetic, original Obsidian, and corrected Obsidian assets were included.

| Snapshot | Geometry findings | Details |
| --- | ---: | --- |
| Current development | 23 | 18 covered items, 3 outside the canvas, 2 bets nearer another seat |
| Compact amount-placement branch | 11 | 6 covered items, 3 outside the canvas, 2 bets nearer another seat |

Synthetic and corrected Obsidian geometry remained identical. The two remaining wrong-seat alerts appear only with the original Obsidian assets: one compact double-board Omaha amount and one full-size Stud amount. The compact ten-seat card/panel overlap remains on synthetic and corrected Obsidian, so the campaign verdict stays **FAIL** and issue #1116 remains open.
