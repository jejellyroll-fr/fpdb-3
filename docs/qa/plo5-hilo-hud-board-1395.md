# PLO5 Hi/Lo HUD board investigation (#1395)

## Overlay lifecycle regression

The production `Flop_Mucked` window can retain a timer from a previous
showdown when the next hand arrives before its timeout. That timer could hide
the new board prematurely. Updates and destruction now cancel the previous
hand's timers, and late events for retired timers are ignored.

`tests/qt/test_muck_timeout_1395.py` creates the actual seat and common windows
with a synthetic HUD anchor. It exercises two consecutive five-card Omaha
Hi/Lo showdowns, delivery of the retired timeout, the current timeout and a
following hand with insufficient shown seats. The original report has not
been reproduced, and this lifecycle defect does not establish its cause.

## Native Qt control

The sanitized Stars 5_omaha8 fixture already used by the board-import
regression is imported into a temporary SQLite database. The test checks the
stored five-card board through both HUD readers:

- `Hud.get_cards()` returns the primary board as `common`;
- `Hud.get_board_cards()` returns no additional boards;
- `HudReadService._cards()` returns the same five cards;
- `HudReadService._boards()` returns no additional boards.

The regression then passes the read-service result into
`Flop_Mucked.update_contents()` and checks each of the five rendered slots by
pixel color. It verifies visibility after an update, changes the board to a
different synthetic hand, and checks that every slot shows only the new board.
It also checks that the frame remains inside the screen's available area. The
same check runs against a four-card `omahahilo` control at DPR 1 and 2. These
assertions exercise overlay update and painting; this test does not construct
the production overlay window.

The existing multi-board Qt test separately checks that two board rows render
in order and that switching back to common cards clears the extra row.

## Environment and result

Observed on the local macOS development environment:

| Setting | Value |
|---|---|
| OS / architecture | macOS 27.0.1 arm64 |
| Python / Qt | Python 3.12.14 / Qt 6.11.1 |
| QPA / style | Native default / `macos` |
| Primary screen | 1512 × 982 logical px |
| Available screen area | 1512 × 859 logical px |
| Device pixel ratio | 2.0 |
| Logical DPI | 72 × 72 |
| Test card size | 30 × 42 logical px (100% test scale) |

Both PLO5 (`5_omaha8`) and four-card (`omahahilo`) single-board overlay cases
pass at DPR 1 and 2. The stored category is asserted before the read-path
checks. The four import/read tests pass, and the existing multi-board
render-and-clear test passes at DPR 1 and 2. Ruff and `git diff --check` pass.

## Remaining evidence

This verifies the current source path and native Qt screen placement with a
synthetic visible HUD anchor. It does not certify the installed FPDB bundle or
the reporter's table geometry, timeout, or muck settings. The checked-in PLO5
fixture establishes one complete stored single board; it does not establish
whether the original report was a preflop all-in or a normal showdown. No
sanitized fixtures for both qualifying runout types, nor the reporter's room,
build, table size, display scaling, timeout, and muck settings, were available
for this run. Keep #1395 open until those scenarios and the integrated build
are confirmed. Timeout and diagnostic event behavior are covered separately by
the HUD diagnostics tests for #1339; this test does not claim an end-to-end
timeout certification.

The hand-scoped timeout regression also exercises replacing a visible board,
delivering a retired timer event, moving to a hand without a showdown, and
destroying an overlay before its timer registry is initialized. This is a
synthetic Qt lifecycle check. The original room/build, runout types and HUD
trace remain unverified until the reporter's sanitized evidence is available.

Commands used:

```bash
rtk uv sync --frozen --extra test --extra macos
rtk .venv/bin/python -m pytest -m qt -q tests/test_hud_multi_board_import.py
rtk .venv/bin/python -m pytest -q tests/test_hud_multi_board_import.py -m 'not qt'
rtk .venv/bin/python -m pytest -m qt -q tests/qt/test_card_pixmaps.py -k multiple_board_rows_render_in_order_and_clear_on_single_board
```

## Synthetic runout controls

`tests/qt/test_hilo_runout_overlay_1395.py` imports four invented hands covering
four- and five-card Hi/Lo, each with a preflop all-in runout and a normal
showdown. It verifies the stored all-in street, compares both HUD readers,
and checks the actual overlay's board and seat-card pixels. All four cases
and the timeout regression passed with native macOS Qt Cocoa.

These controls do not reproduce the reporter's environment or establish the
original incident's cause. A sanitized trace of that incident is still needed.
