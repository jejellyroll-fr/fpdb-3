# HUD muck overlay diagnostics (#1339)

## Enable and collect

Start the HUD with `FPDB_HUD_TRACE=1` in its environment. The trace is opt-in;
without that variable the HUD trace logger has no file handler and the new
muck events are no-ops. Unset the variable and restart the HUD to disable it.

The HUD appends to:

| System | Trace file |
| --- | --- |
| macOS / Linux | `~/.fpdb/HUD_trace.log` |
| Windows | `%USERPROFILE%\.fpdb\HUD_trace.log` |

The current trace setup uses this home-directory path even when FPDB's data
directory is customized. A launch session and process id in each line separate
multiple HUD runs in the same file. The muck events use a keyed, per-launch
pseudonymous hand key shared with child HUD processes; they record category,
read source, board-key presence, run/card
counts, shown-seat counts, stage, exception type and final Qt visibility and
screen intersection. The key secret is inherited through the process
environment and is never logged. Muck events do not record card values,
player/table names, history text, or the database hand id. Other pre-existing
events in the full trace can contain identifiers, so review and redact the
file before sharing it; send only the smallest relevant `muck_event` excerpt.

Collect the hand time and a small excerpt covering the `read`,
`muck_decision`, `board_paint` and `render_result` events for the same
`hand_key`. Do not send the full trace unless requested. **Help → Version**
identifies the build and channel. **Help → Log Messages** shows the standard
application log. If `HUD-errors.txt` is relevant, copy it before the next HUD
launch because startup truncates that file.

Example (values and key redacted):

```text
muck_event hand_key=<local-key> stage=read category=5_omaha8 board_eligible=True cards_source=database board_source=database board_key=present visible_cards=5 known_seats=2
muck_event hand_key=<local-key> stage=muck_decision category=5_omaha8 board_eligible=True board_state=complete runs=1 visible_cards=(5,) known_seats=2 shown_seats=2
muck_event hand_key=<local-key> stage=board_paint decision=paint runs=1 visible_cards=(5,)
muck_event hand_key=<local-key> stage=board_window shown=1 qt_visible=True screen_intersects=True
```

`qt_visible=True` means Qt reports the window as visible. `screen_intersects`
means its final frame geometry intersects an available screen. Neither value
proves that a person saw the window.
