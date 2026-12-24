# Wave 10 PT4 isolation

The initial development revision was `468d6683b1bcf8c81cd861b2ee5cef947df723b9`.
The original workspace was clean. All campaign edits were made in newly
created temporary worktrees. Existing worktrees and PT4 branches were never
checked out or modified by this campaign. No PT4 comparison script, workflow,
connection, extraction or private audit directory was used. No service was
stopped or restarted. Database parity used newly provisioned temporary
instances and dedicated ports. User credentials were not read.

The protected paths include `Stats.py`, `DerivedStats.py`,
`derived_stats_postflop.py`, `derived_stats_preflop.py`, `stats_guide_data.py`,
`docs/hud-stats-guide.md`, PT4 adapters, PT4 tests and PT4 audit tools. The
full path list was recorded at campaign start. The campaign diff was checked
against that list. Shared `Hand.py` preserves SQL NULL bounties on reload,
with separate native and existing bounty tests. The new importer adds a site
through the normal configuration and schema migrations. Neither change
modifies the PT4 comparison logic.

The read-only `gen_stats_guide.py --check` reported the guide up to date.
The generator computes its documented synthetic formula comparisons in memory.
No PT4 audit tool was invoked. Final reference and worktree comparisons are
recorded in the execution manifest.
