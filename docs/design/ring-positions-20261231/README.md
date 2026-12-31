# Ring Player Stats · Positions

[Interactive HTML in French](FPDB-3-Positions.html) · [Wide view](positions.png) · [Study handoff](study.png) · [Regression probe](probe_positions.py.txt) · [Observed output](baseline.txt)

Download the HTML and open it locally. All hands are simulated. The mockup runs offline and has no access to FPDB. It illustrates the selected position, the list scoped to Hero and a preview of the hand sent to the Replayer. It does not execute a study or replay a hand. Both screenshots are design previews.

![Positions in a wide window](positions.png)

Select SB, open **Study Explorer**, choose **VPIP sans relance**, move to page 2 and select **Rejouer**. Close the preview to return to the same page. In the demo alone, VPIP and PFR share a denominator and every raiser belongs to the VPIP set. In FPDB use hand-level facts to select the cohort. Never infer membership from a displayed percentage gap. The demo threshold of 100 hands is illustrative. The product should use explicit per-metric coverage and existing thresholds.

![Filtered source hands and hand selection](study.png)

## Independent checks

Reference [development e88b8d039](https://github.com/jejellyroll-fr/fpdb-3/tree/e88b8d039c9ff2177a471d8f370098bba8858842). From a disposable checkout of that revision, use Python 3.11+ to run the downloaded probe against this trusted source tree.

```sh
python3 /path/to/probe_positions.py.txt .
```

The probe extracts the original SQLite rate expressions and selected Python functions by AST. It executes these in isolation with invented inputs. No Qt event loop, importer, full report query or external database is exercised. A nonzero exit is expected on the reference revision. Eight of seventeen assertions fail across two defects, while nine controls pass. Port these cases into normal repository tests for the revised API and test the full reports separately. No production code, generated catalogs, personal identifiers or database files are part of this design change.
