# Auto Import and HUD controls

The Auto Import tab has separate controls for importing and the HUD. Either
can run alone. Stopping Auto Import leaves the HUD open and displays a warning
that new hands will not arrive. Stopping or losing the HUD leaves imports
running. Start the HUD again to receive subsequent hands.

The **Do not start HUD with Auto Import** option controls the initial launch
behavior. It does not stop a HUD that was started separately. Existing profiles
retain the previous default of starting both when Auto Import starts.

The HUD must own the single-instance lock before this importer sends hand
notifications. Notifications from a GUI or headless launch carry a per-launch
token, so a different HUD cannot consume them. A failed launch leaves the
importer running. Closing the tab or application stops the HUD owned by that
tab. Another process's HUD is never stopped.

Import-only mode remains available from the headless command line. Existing
room restrictions continue to apply. Hands imported while the HUD is stopped
remain in the database and are not replayed to the HUD when it restarts.

## Import intervals

The Auto Import tab lets you save separate polling intervals in seconds for
the running HUD and for background import. Both values must be between 1 and
86400. Existing profiles use their original `interval` for both modes. Keep
**Use the HUD interval when the HUD is stopped** selected to retain this
behavior, or clear it to save a separate `backgroundInterval` attribute on the
`<import>` element.

The effective interval follows the owned HUD's actual state, including startup
failure or exit. Changes saved while importing are picked up on the next poll.
The GUI skips a scheduled cycle while its previous worker is still running.
Headless mode waits for a cycle to finish before starting its next interval.
The displayed interval is the saved value for the current HUD state.

For a one-off headless override, run
`python -m fpdb_3_legacy.GuiAutoImport --quiet --interval 15`.
The command-line value takes precedence over both configured intervals for
that run and is never saved. Omitting it uses the profile settings.
