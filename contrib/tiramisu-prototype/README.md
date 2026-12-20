FPDB-3 Portable Tiramisu Launcher

A lightweight, portable Windows launcher for switching between the prebuilt User release (fpdb.exe) and the live development Python environment—or running both side-by-side for visual comparisons—with built-in path diagnostics and read-only GitHub update notifications.

Folder Structure

Show Code
Download diagram SVG
(Note: launcher.cfg is generated automatically inside launcher Files/ once you toggle startup checks on or off).

Setup

1. Keep the launcher Files folder alongside FPDB 3 Portable Tiramisu Launcher.bat (either inside fpdb-3-development or in its own standalone folder).
2. Double-click FPDB 3 Portable Tiramisu Launcher.bat.
	• Note: If Windows SmartScreen appears on first launch, click More info → Run anyway (or right-click the .bat → Properties → check Unblock).
3. On first run, the launcher automatically creates a FPDB-3 Portable Tiramisu Launcher Desktop shortcut with Tiramisu.ico applied.

How Path Detection Works

No hardcoded usernames or drive letters are used:
• Dev Build: Automatically checks the launcher's folder, parent folder, fpdb-3-development, Desktop\FPDB\fpdb-3-development, and Downloads\fpdb-3-development for .venv\Scripts\pythonw.exe and fpdb_3_legacy\fpdb.pyw.
• User Build: Automatically scans sibling/parent folders, Desktop\FPDB, and Downloads for any fpdb-pyinstaller* folder containing fpdb.exe.
• No-Python Fallback: If run on a fresh PC without Python/venv installed yet, the .bat bootstrapper gracefully falls back to launching fpdb.exe directly or showing a setup notice.

Controls (Mouse Click or Keys 1–8)

• [1] Launch User Release (fpdb.exe)
• [2] Launch Dev Build (fpdb_3_legacy\fpdb.pyw via .venv)
• [3] Launch Both Side-by-Side (separate processes for visual/feature comparison)
• [4] Run full path & environment health check
• [5] Toggle inline path health check on startup (ON/OFF, saved to launcher Files\launcher.cfg)
• [6] Check GitHub (jejellyroll-fr/fpdb-3) for latest release tag & development commit date (read-only notification with clickable download link when updates exist)
• [7] Toggle automatic GitHub update notification on startup (ON/OFF, saved to launcher Files\launcher.cfg)
• [8] Exit (Esc also exits)

Notes

• Update checks ([6] and [7]) are strictly read-only notifications—they never overwrite local files or alter your .venv environment.
• To reset saved toggle preferences to defaults, simply delete launcher Files\launcher.cfg.