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
