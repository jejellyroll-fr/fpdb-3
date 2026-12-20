# The Tiramisu prototype: what it does and what became of it

The three original files in this folder are the work of **Beezus Fuffoon**, who thought of the launcher, gave it its name
and wrote it. They are kept as they were sent (archive of 20 December 2026), and nothing here is run or shipped by fpdb.
Its successor is the package `fpdb_3_legacy/tiramisu`.

Two files of the archive are not here:

- `Tiramisu.ico`: who drew it, and under which licence, is not known yet.
- `Preview.png`: a screenshot of a private desktop.

## What each option does

Read from the code, then run with disposable folders, with the programs it starts and its network requests recorded instead
of carried out. The window itself, the `.bat` and the icon need Windows and were only read.

| Key | Does | Note |
| --- | --- | --- |
| 1 | starts `fpdb.exe`, in its own folder | the first one found under a folder named `fpdb-pyinstaller…`, not the newest |
| 2 | starts `fpdb_3_legacy/fpdb.pyw` with the `.venv`'s `pythonw.exe`, in the checkout | |
| 3 | does 1, waits 1.5 s with the window frozen, then does 2 | when one of them is missing it starts the other alone and says nothing |
| 4 | looks for both again and shows the paths | saves nothing |
| 5 | turns the path check at startup on or off | saved as `AUTO_CHECK` |
| 6 | asks GitHub for the latest release and the last commit of `development` | two requests, 6 s each at most |
| 7 | the same check at every start, on or off | saved as `AUTO_UPDATE`; turning it on checks at once |
| 8, Esc | closes | |

The window closes as soon as 1, 2 or 3 has started something.

- **Environment:** the programs inherit the launcher's. Nothing tells fpdb to use another data folder.
- **Settings:** `launcher.cfg`, beside the program. Both toggles are off until the user changes them.
- **Network:** nothing at startup unless 7 is on. The only data sent is the name `FPDB3-Tiramisu-Launcher`.
- **The `.bat`:** creates a desktop shortcut on first run without asking, and rebuilds the icon cache. Without a `.venv` it
  uses any `pythonw.exe` of the `PATH`; without Python it starts `fpdb.exe` directly.

## What was decided

| Part | Decision | Why |
| --- | --- | --- |
| The name, the eight options, their keys, their order | keep | this is the design, and it is clear |
| Programs in their own process, in their own folder | keep | paths with spaces work |
| Update check that only informs | keep | |
| Both versions side by side | rewrite | both write to the same `HUD_config.xml` and the same database |
| Finding the versions | rewrite | it searches all of Downloads at each start, and a folder with only a `.venv` hides a complete one further down the list |
| Comparing versions | rewrite | the installed version is written in the code as `v3.11.1`; the date of the checkout is that of one file on disk |
| A version that is missing or does not start | fix | key 3 says nothing |
| Settings beside the program | rewrite | in a read-only folder, keys 5 and 7 fail without a message |
| The check's thread writes what the window shows | fix | |
| Window closing after a start | fix | the launcher can no longer say that a program stopped |
| Desktop shortcut | defer | only if the user asks for it |
| Icon | defer | waits for its origin |
| macOS and Linux | rewrite | paths and programs are those of Windows |

The README holds two lines left by the tool it was copied from ("Show Code", "Download diagram SVG"), in place of the folder
structure. They are part of the original and were left alone.
