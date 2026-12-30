# Saved Study Explorer layouts

Open a study and choose **Save layout…**. Name the layout, select and reorder
panels, and choose a visualization or table for each panel. Matrix panels
accept one or two query dimensions. Hand-strength panels also accept a
composition dimension. The population selector keeps Hero and Field separate.
Set a minimum sample or retain the panel defaults.

Chart selections that narrow the study appear as removable cross-filters.
Supported street and sizing filters are saved with the layout. Personal
context, player names, review tags and local cohorts cannot be shared. Clear
personal context before saving and remove unsupported cross-filters. The
original study remains available from Browse.

Use **Discovery → Saved layouts…** in Study Explorer or **Saved layouts…** on the dashboard to open a layout
in a separate window. **Edit or duplicate** creates a named copy. **Reset**
restores the original study panels for a local layout. If a referenced panel
is missing, the library shows the reason and can reset the layout when the
study is still installed.

**Export…** writes a versioned `.fpdbstudy` file. **Import…** validates the
file against the installed catalogue and refuses duplicate names. Gallery
layouts reference shipped studies and are read-only until duplicated.
**Prepare gallery submission…** writes a `.fpdbstudypack` and an
`index-entry.json` in a new folder. Submit those files to the pack gallery
using its normal contribution workflow. Gallery installation validates the
checksum, package version and study references before installing. The
package contains definitions and settings only.

The offline gallery format currently accepts shipped study definitions.
Custom study definitions and dependencies on separately installed stat packs
are not included in the package.

To measure cached panel redraws on the synthetic NLHE corpus, run
`PYTHONPATH=. python tools/benchmark_study_layouts.py --repetitions 20`.
The measurement includes an offscreen Qt grab and excludes the initial query.
