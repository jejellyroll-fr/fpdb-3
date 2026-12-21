# PLO5 Hi/Lo HUD board investigation (#1395)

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
pixel color. It verifies the overlay is visible after creation and after a
repeat update, and that its frame remains inside the screen's available area.
The same check runs against the four-card Omaha Hi/Lo control at DPR 1 and 2.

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

Both PLO5 and four-card single-board overlay cases pass at DPR 1 and 2. The
four import/read tests pass, and the existing multi-board render-and-clear test
passes at DPR 1 and 2. Ruff and `git diff --check` pass.

## Remaining evidence

This verifies the current source path and native Qt screen placement with a
synthetic visible HUD anchor. It does not certify the installed FPDB bundle or
the reporter's table geometry, display scaling, timeout, or muck settings. The
available PLO5 control establishes a complete stored single board, but this
run does not establish whether the original report was a preflop all-in or a
normal showdown. No original hand history or reporter machine details were
available. Keep #1395 open until that runout type and the integrated build are
confirmed.

Commands used:

```bash
rtk uv sync --frozen --extra test --extra macos
rtk .venv/bin/python -m pytest -m qt -q tests/test_hud_multi_board_import.py
rtk .venv/bin/python -m pytest -q tests/test_hud_multi_board_import.py -m 'not qt'
rtk .venv/bin/python -m pytest -m qt -q tests/qt/test_card_pixmaps.py -k multiple_board_rows_render_in_order_and_clear_on_single_board
```
