# Tiramisu launcher prototype by Beezus Fuffoon

This folder preserves the revised Windows contribution received on 20 December 2026 for #1357 and #1356. FPDB does not run or package this folder. See #1371, #1372 and #1373 for the separate implementation.

The first delivery remains in [1d380f7](https://github.com/jejellyroll-fr/fpdb-3/commit/1d380f75bfd608c093a9ed3f1e5a135791183bc8). The [initial review](https://github.com/jejellyroll-fr/fpdb-3/blob/a26140504f2ab291731e9fffb7e41d7f08568930/contrib/tiramisu-prototype/REVIEW.md) describes that version.

## What changed in this delivery

- The contributor supplied an updated batch file, Tkinter GUI and README with the folder tree restored. These files and the replacement icon are preserved byte for byte. The optional Preview folder listed in the original README is omitted to keep desktop and hand details out of Git.
- The GUI now attempts to reuse a running launcher through a Windows mutex. This guard applies to the launcher only.
- Shortcut creation moved from the batch file to the GUI. The footer controls the desktop shortcut and taskbar alerts. Pinning instructions are in a separate dialog.
- The window is fixed at 760 × 885. Short screens may lose controls.

## Icon provenance

Beezus Fuffoon supplied a replacement generated with Google AI, then processed into a transparent master and a Windows icon, according to the accompanying creation record. The previous stock image is excluded. The packaged filename is `Launcher Files/Tiramisu.ico`. Its bytes match the separate provenance copy named `tiramisu-icon.ico`.

SHA-256 `505c39b514bcb67d763d387b05cd2ca807cc8fea2bdae83ae2f8445339c75611`

The generation notes, chat, source image and master are held separately. This records the contributor's account of origin. Review rights and attribution before bundling the icon in a product release.

## Behavior and integration decisions

**Use disposable data for review.** Key 3 starts separate processes that inherit their environment and can write to the same settings, imports and database. The README is an archived submission. Follow normal Windows security checks when assessing downloaded software.

| Key | Revised prototype | Project follow-up |
| --- | --- | --- |
| 1 | Launches a detected packaged executable in its folder | Verify the chosen installation and report startup errors (#1358) |
| 2 | Starts the development script through local pythonw in the checkout | Check the interpreter and script together. A partial candidate can hide a working one (#1358) |
| 3 | Starts available targets with a 1.5 s delay after the release. A missing target can leave a single launch | Require verified data separation before comparison and keep the UI responsive (#1359, #1360) |
| 4 | Refreshes paths without saving them | Keep the manual check and explain failures |
| 5 | Toggles the startup path display | The prototype still searches at startup even when the display is off |
| 6 | Queries GitHub for the latest release and development branch | Replace the fixed v3.11.1 string and local script modification time with verified identity (#1361) |
| 7 | Toggles startup notifications and checks immediately when enabled | Retain opt-in checks. Unknown revision must remain unknown |
| 8 or Escape | Closes the launcher | Keep an explicit exit option |

The batch file looks for Python and otherwise tries to start a packaged FPDB directly. The GUI closes after launching. It writes four preferences in `Launcher Files/launcher.cfg`. Path display and startup update checks default to off. Shortcut creation and alerts default to on. The GUI can create or remove a shortcut using PowerShell. Keep these desktop effects optional in the replacement. Its fallback shortcut path also omits the hyphen in the supplied batch filename.

## Checks on the revised files

- Compiled the Python source and decoded all seven ICO sizes from 16 to 256 px. Compared icon bytes with the separate source archive.
- Exercised selected Python handlers in isolation with a temporary configuration, simulated paths, intercepted process calls, fake GitHub responses and mocked GUI callbacks. Checked single and paired starts, one missing target, path refresh, four settings, both update notices and shortcut command construction.
- No desktop shortcut, network request or FPDB child process was created by these checks. Native Windows startup, mutex behavior, shortcut execution, icon display and taskbar flashing remain unverified.
