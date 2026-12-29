# Cards & table · FPDB desktop design proposal

29 December 2026 · [Reviewed code](https://github.com/jejellyroll-fr/fpdb-3/tree/3ea6426552a76c9181da2c8a79dbf14843693461) · [Technical analysis in French](analysis-fr.md) · [Interactive prototype](prototype.html)

Download the standalone HTML file and open it locally. All hands are synthetic. At action 9, choose **Cartes et table**, change the felt and cancel. Reopen, select **Jeu commun**, change faces, then return to **Replayer** and select **Reprendre le jeu commun**. Apply and verify that the same decision remains visible. Resize the window to try compact mode.

These are proposed screens. The sample decks, simulated classic felt, navigation and example values are illustrative. Preserve the complete inventory, the native Qt controls and accessibility, existing preferences, all review actions and the local skin folder option. HUD size and a separate muck deck are proposed extensions. Existing installed-build and native QA gates remain open.

| Replay | Appearance |
| --- | --- |
| [![Replay](replayer.png)](replayer.png) | [![Common deck](shared.png)](shared.png) |
| [![Table and deck](table.png)](table.png) | [![Cash list](cash.png)](cash.png) |
| [![Tournament list](tour.png)](tour.png) | [![HUD](hud.png)](hud.png) |
| [![Mucked cards](muck.png)](muck.png) | [![DrillDown and AutoNotes](notes.png)](notes.png) |

[Compact replay · 768 × 860](compact.png)

## Provenance

Obsidian artwork by Beezus Fuffoon, [attribution and layers](../../../gfx/replay-skins/obsidian/README.md). [Card assets](../../../gfx/cards) from FPDB-3. The prototype includes the original SVG assets and licence notice. See the [project licence](../../../LICENSE). The HTML and PNGs are for design review only. Keep this documentation branch separate from implementation PRs.
