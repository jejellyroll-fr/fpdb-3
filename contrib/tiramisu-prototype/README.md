FPDB-3 Portable Tiramisu Launcher

A lightweight, zero-footprint Windows launcher for switching between the prebuilt User release (fpdb.exe) and the live development Python environment—or running both side-by-side for visual comparisons—with built-in path diagnostics, read-only GitHub update notifications, taskbar pulse alerts, and a one-click Desktop shortcut toggle.

Folder Structure

FPDB 3 Portable Tiramisu Launcher/
├── Launcher Files/
│   ├── Preview/
│   │   ├── Preview 0.png
│   │   ├── Preview Dev vs User concept redacted.png
│   │   └── Preview redacted.png
│   ├── FPDB 3 Portable Tiramisu Launcher GUI.pyw
│   └── Tiramisu.ico
├── FPDB 3 Portable Tiramisu Launcher.bat
└── README.md


(Note: launcher.cfg is generated automatically inside Launcher Files/ once you toggle startup checks or footer preferences).

Setup

1. Keep the Launcher Files folder alongside FPDB 3 Portable Tiramisu Launcher.bat (either inside fpdb-3-development or in its own standalone folder).
2. Double-click FPDB 3 Portable Tiramisu Launcher.bat.
	• Note: If Windows SmartScreen appears on first launch, click More info → Run anyway (or right-click the .bat → Properties → check Unblock).
3. On first run, the Launcher automatically creates a FPDB-3 Portable Tiramisu Launcher Desktop shortcut with Tiramisu.ico applied. You can toggle Desktop Shortcut on or off anytime from the bottom bar, or click [?] Pin to Taskbar for built-in instructions on pinning it permanently to your Windows Taskbar.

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
• [5] Toggle inline path health check on startup (ON/OFF, saved to Launcher Files\launcher.cfg)
• [6] Check GitHub (jejellyroll-fr/fpdb-3) for latest release tag & development commit date (read-only notification with clickable download links when updates exist)
• [7] Toggle automatic GitHub update notification on startup (ON/OFF, saved to Launcher Files\launcher.cfg)
• [8] Exit (Esc also exits)

Bottom Bar Controls

• Desktop Shortcut: Creates or removes the Desktop shortcut in real time (ON/OFF, saved to Launcher Files\launcher.cfg).
• Alert Notification: Pulses the Windows Taskbar button if an update is detected while the launcher is open in the background (ON/OFF, saved to Launcher Files\launcher.cfg).
• [?] Pin to Taskbar: Opens a built-in guide explaining how to pin the launcher permanently to your Windows Taskbar.

Notes

• Zero Background Footprint: No background tray processes or scheduled tasks are installed; the Launcher exits completely once closed or after launching FPDB-3.
• Read-Only Updates: Update checks ([6] and [7]) only read GitHub metadata and never overwrite local files or alter your .venv environment.
• To reset all saved preferences to defaults, simply delete Launcher Files\launcher.cfg.