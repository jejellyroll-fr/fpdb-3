# Study Explorer 2.0 · Design review

These are proposals for the FPDB desktop client. The reference build is [b2ffee758](https://github.com/jejellyroll-fr/fpdb-3/tree/b2ffee758a3c92d81ef950611f50193ca445c0d5). The examples contain synthetic results, favorites and recent selections. No hand histories or database are needed.

[Six annotated views in French (PDF)](FPDB-Study-Explorer.pdf) · [Interactive prototype (HTML)](FPDB-Study-Explorer.html)

Download the HTML and open it locally. Try Guided → Cash → When do I c-bet?, or search for RFI. Resize the window and return from a study. The HTML illustrates navigation. It does not execute analytics or implement every dashboard view.

## A · Browse

![Browse a study by effective stack](browse.png)

## B · Guided

![Cash game discovery by question](guided.png)

## Search and applied context

![Cash game search](cash-search.png)

![Study filters](filters.png)

## Half screen

| Choose a study | Inspect it |
| --- | --- |
| ![Study list](compact-list.png) | ![Study detail](compact-detail.png) |

## Dashboard example

![Synthetic Hero and Field comparison](dashboard.png)

## Implementation notes

- The Qt registry remains authoritative for games, supported variants, study and panel IDs, availability and sample rules. The mockup simplifies Omaha labels. Preserve PLO4, PLO5 and compatible shared populations in the application.
- Keep Biggest Differences vs Field easy to discover. The placement inside the prototype menu is provisional.
- Use the existing theme tokens and translation mechanism. The browser breakpoints and illustrations are illustrative. Evaluate the assembled Qt window with real font metrics.
- Keep reference comparisons, source decisions and portable dashboard definitions within their respective work items. No live HUD, database, import or packaging changes are implied by these assets.
