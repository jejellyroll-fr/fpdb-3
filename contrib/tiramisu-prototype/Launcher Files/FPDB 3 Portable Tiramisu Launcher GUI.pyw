import webbrowser
import ctypes
import datetime
import json
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from urllib.request import Request, urlopen

# Tell Windows 10/11 to give this window its own Taskbar icon instead of grouping under Python
try:
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("FPDB3.Tiramisu.Portable.Launcher")
except Exception:
    pass

# Prevent opening multiple copies if clicked while already open
try:
    _mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "FPDB3_Tiramisu_Launcher_SingleInstance")
    if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        hwnd = ctypes.windll.user32.FindWindowW(None, "FPDB-3 Portable Tiramisu Launcher")
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        sys.exit(0)
except Exception:
    pass

APP_DIR = Path(__file__).resolve().parent
CFG_FILE = APP_DIR / "launcher.cfg"
ICON_FILE = next(
    (p for p in [APP_DIR / "Tiramisu.ico", APP_DIR.parent / "Tiramisu.ico", Path.home() / "Desktop" / "FPDB" / "Tiramisu.ico"] if p.is_file()),
    APP_DIR / "Tiramisu.ico",
)
LOCAL_USER_VER = "v3.11.1"

def find_dev_paths():
    candidates = [
        APP_DIR,
        APP_DIR.parent,
        APP_DIR / "fpdb-3-development",
        APP_DIR.parent / "fpdb-3-development",
        Path.home() / "Desktop" / "FPDB" / "fpdb-3-development",
        Path.home() / "Downloads" / "fpdb-3-development",
    ]

    for base in candidates:
        pyw = base / ".venv" / "Scripts" / "pythonw.exe"
        app = base / "fpdb_3_legacy" / "fpdb.pyw"
        if pyw.is_file() or app.is_file():
            return base, pyw if pyw.is_file() else None, app if app.is_file() else None
    return None, None, None


def find_user_exe():
    search_roots = [
        APP_DIR.parent,
        APP_DIR.parent.parent,
        Path.home() / "Desktop" / "FPDB",
        Path.home() / "Downloads",
    ]
    seen = set()
    for root in search_roots:
        if not root.is_dir() or root in seen:
            continue
        seen.add(root)
        for match in root.rglob("fpdb.exe"):
            if "fpdb-pyinstaller" in str(match).lower():
                return match
    return None

def load_cfg():
    cfg = {"AUTO_CHECK": False, "AUTO_UPDATE": False, "DESKTOP_SHORTCUT": True, "ALERT_NOTIFY": True}
    if CFG_FILE.is_file():
        for line in CFG_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("AUTO_CHECK="):
                cfg["AUTO_CHECK"] = line.split("=", 1)[1].strip().upper() == "ON"
            elif line.startswith("AUTO_UPDATE="):
                cfg["AUTO_UPDATE"] = line.split("=", 1)[1].strip().upper() == "ON"
            elif line.startswith("DESKTOP_SHORTCUT="):
                cfg["DESKTOP_SHORTCUT"] = line.split("=", 1)[1].strip().upper() == "ON"
            elif line.startswith("ALERT_NOTIFY="):
                cfg["ALERT_NOTIFY"] = line.split("=", 1)[1].strip().upper() == "ON"
    return cfg

def save_cfg(auto_check, auto_update, desktop_shortcut=True, alert_notify=True):
    CFG_FILE.write_text(
        f"AUTO_CHECK={'ON' if auto_check else 'OFF'}\n"
        f"AUTO_UPDATE={'ON' if auto_update else 'OFF'}\n"
        f"DESKTOP_SHORTCUT={'ON' if desktop_shortcut else 'OFF'}\n"
        f"ALERT_NOTIFY={'ON' if alert_notify else 'OFF'}\n",
        encoding="utf-8",
    )

class TiramisuLauncher(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("FPDB-3 Portable Tiramisu Launcher")
        self.configure(bg="#14171c")
        self.resizable(False, False)

        if ICON_FILE.is_file():
            try:
                self.iconbitmap(default=str(ICON_FILE))
            except Exception:
                pass

        self.dev_dir, self.py_exe, self.dev_app = find_dev_paths()
        self.user_exe = find_user_exe()

        cfg = load_cfg()
        self.auto_check = cfg["AUTO_CHECK"]
        self.auto_update = cfg["AUTO_UPDATE"]
        self.desktop_shortcut = cfg["DESKTOP_SHORTCUT"]
        self.alert_notify = cfg["ALERT_NOTIFY"]
        self.update_lines = None

        self._build_ui()
        self._refresh_display()
        self._center_window()

        if self.desktop_shortcut:
            self._sync_shortcut(force_create=False)
        if self.auto_update:
            self.check_updates()
            
    def _fit_window(self):
        pass

    def _center_window(self):
        w, h = 760, 885
        x = (self.winfo_screenwidth() // 2) - (w // 2)
        y = max(10, (self.winfo_screenheight() // 2) - (h // 2))
        self.geometry(f"{w}x{h}+{x}+{y}")

    def _make_indented_row(self, parent, wrap_px=470):
        row = tk.Frame(parent, bg=self.c_card)
        row.pack(fill="x", pady=1)
        prefix = tk.Label(row, font=("Consolas", 8), bg=self.c_card, anchor="nw")
        prefix.pack(side="left", anchor="nw")
        val = tk.Label(row, font=("Consolas", 8), bg=self.c_card, anchor="nw", wraplength=wrap_px, justify="left")
        val.pack(side="left", fill="x", expand=True)
        return prefix, val

    def _build_ui(self):
        # Colors matching your terminal theme
        self.c_bg = "#14171c"
        self.c_card = "#1c2128"
        self.c_green = "#4ade80"
        self.c_cyan = "#38bdf8"
        self.c_warn = "#facc15"
        self.c_text = "#e5e7eb"
        self.c_muted = "#9ca3af"

        outer = tk.Frame(self, bg=self.c_bg, padx=18, pady=14)
        outer.pack(fill="both", expand=True)
        self.minsize(760, 885)

        # Header
        tk.Label(
            outer,
            text="FPDB-3 Portable Tiramisu Launcher",
            font=("Segoe UI", 13, "bold"),
            fg=self.c_green,
            bg=self.c_bg,
        ).pack(anchor="center")

        tk.Frame(outer, bg="#2d333b", height=1).pack(fill="x", pady=(8, 10))

        # Status Card
        self.status_frame = tk.Frame(outer, bg=self.c_card, padx=12, pady=10, highlightthickness=1, highlightbackground="#2d333b")
        self.status_frame.pack(fill="x", pady=(0, 12))

        self.lbl_user_build = tk.Label(self.status_frame, font=("Consolas", 9, "bold"), bg=self.c_card, anchor="w")
        self.lbl_user_build.pack(fill="x")

        self.lbl_dev_build = tk.Label(self.status_frame, font=("Consolas", 9, "bold"), bg=self.c_card, anchor="w")
        self.lbl_dev_build.pack(fill="x", pady=(2, 6))

        # Dedicated Section [5] Container (keeps [5] locked ABOVE [7] permanently)
        self.sec_check = tk.Frame(self.status_frame, bg=self.c_card)
        self.sec_check.pack(fill="x", pady=(4, 0))

        self.lbl_check_hdr = tk.Label(self.sec_check, font=("Consolas", 9, "bold"), bg=self.c_card, anchor="w")
        self.lbl_check_hdr.pack(fill="x")

        self.path_box = tk.Frame(self.sec_check, bg=self.c_card)
        self.p_user_pre, self.p_user_val = self._make_indented_row(self.path_box)
        tk.Label(
            self.path_box,
            text="  ------------------------------------------------------------------------------------",
            font=("Consolas", 8),
            fg=self.c_cyan,
            bg=self.c_card,
            anchor="w",
        ).pack(fill="x")
        self.p_app_pre, self.p_app_val = self._make_indented_row(self.path_box)
        self.p_venv_pre, self.p_venv_val = self._make_indented_row(self.path_box)

        tk.Frame(self.status_frame, bg="#2d333b", height=1).pack(fill="x", pady=(8, 4))

        # Dedicated Section [7] Container (User block on top, Dev block below)
        self.sec_upd = tk.Frame(self.status_frame, bg=self.c_card)
        self.sec_upd.pack(fill="x", pady=(6, 0))

        self.lbl_upd_hdr = tk.Label(self.sec_upd, font=("Consolas", 9, "bold"), bg=self.c_card, anchor="w")
        self.lbl_upd_hdr.pack(fill="x")

        self.upd_box = tk.Frame(self.sec_upd, bg=self.c_card)

        # --- User Version Sub-Block ---
        self.lbl_u_ver = tk.Label(self.upd_box, font=("Consolas", 8, "bold"), fg=self.c_cyan, bg=self.c_card, anchor="w")
        self.lbl_u_ver.pack(fill="x")
        self.lbl_u_stat = tk.Label(self.upd_box, font=("Consolas", 8), bg=self.c_card, anchor="w")
        self.lbl_u_stat.pack(fill="x")
        self.u_link_row = tk.Frame(self.upd_box, bg=self.c_card)
        self.u_link_row.pack(fill="x")
        self.lbl_u_dl_pre = tk.Label(
            self.u_link_row, text="", font=("Consolas", 8), fg=self.c_cyan, bg=self.c_card, anchor="w", padx=0, bd=0
        )
        self.lbl_u_dl_pre.pack(side="left", padx=(2, 0))
        self.lbl_u_link = tk.Label(
            self.u_link_row, text="", font=("Consolas", 8, "underline"), fg="#bae6fd", bg=self.c_card, anchor="w", padx=0, bd=0
        )
        self.lbl_u_link.pack(side="left")

        # --- Middle Divider ---
        tk.Label(
            self.upd_box,
            text="  ------------------------------------------------------------------------------------",
            font=("Consolas", 8),
            fg=self.c_cyan,
            bg=self.c_card,
            anchor="w",
        ).pack(fill="x", pady=0)

        # --- Dev Version Sub-Block ---
        self.lbl_d_ver = tk.Label(self.upd_box, font=("Consolas", 8, "bold"), fg=self.c_cyan, bg=self.c_card, anchor="w")
        self.lbl_d_ver.pack(fill="x")
        self.lbl_d_stat = tk.Label(self.upd_box, font=("Consolas", 8), bg=self.c_card, anchor="w")
        self.lbl_d_stat.pack(fill="x")
        self.d_link_row = tk.Frame(self.upd_box, bg=self.c_card)
        self.d_link_row.pack(fill="x")
        self.lbl_d_dl_pre = tk.Label(
            self.d_link_row, text="", font=("Consolas", 8), fg=self.c_cyan, bg=self.c_card, anchor="w", padx=0, bd=0
        )
        self.lbl_d_dl_pre.pack(side="left", padx=(2, 0))
        self.lbl_d_link = tk.Label(
            self.d_link_row, text="", font=("Consolas", 8, "underline"), fg="#bae6fd", bg=self.c_card, anchor="w", padx=0, bd=0
        )
        self.lbl_d_link.pack(side="left")

        # Action Buttons (all classic terminal green + clean section headers)
        btn_style = {

            "font": ("Segoe UI", 9, "bold"),
            "fg": self.c_green,
            "bg": "#22272e",
            "activebackground": "#2d333b",
            "activeforeground": "#86efac",
            "relief": "flat",
            "anchor": "w",
            "padx": 12,
            "pady": 4,
            "cursor": "hand2",
        }

        tk.Label(outer, text="Run", font=("Segoe UI", 8, "bold"), fg=self.c_muted, bg=self.c_bg).pack(anchor="w", pady=(2, 1))
        self._add_btn(outer, "[1]  User Version 3.11.1 (Prebuilt .exe)", self.launch_user, btn_style)
        self._add_btn(outer, "[2]  Dev Version (Live Python .venv)", self.launch_dev, btn_style)
        self._add_btn(outer, "[3]  Both Side-by-Side (Separate Processes comparison)", self.launch_both, btn_style)

        tk.Label(outer, text="File path", font=("Segoe UI", 8, "bold"), fg=self.c_muted, bg=self.c_bg).pack(anchor="w", pady=(6, 1))
        self._add_btn(outer, "[4]  Run Health / Path Check Now", self.force_show_paths, btn_style)
        self._add_btn(outer, "[5]  Toggle Auto-Path Check on Startup (ON/OFF)", self.toggle_auto_check, btn_style)

        tk.Label(outer, text="Updates", font=("Segoe UI", 8, "bold"), fg=self.c_muted, bg=self.c_bg).pack(anchor="w", pady=(6, 1))
        self._add_btn(outer, "[6]  Check GitHub for Updates Now (Notify Only)", self.check_updates, btn_style)
        self._add_btn(outer, "[7]  Toggle Auto-Update Notify on Startup (ON/OFF)", self.toggle_auto_update, btn_style)

        tk.Frame(outer, bg="#2d333b", height=1).pack(fill="x", pady=(8, 6))

        bottom_bar = tk.Frame(outer, bg=self.c_bg)
        bottom_bar.pack(fill="x", pady=(4, 0))

        tk.Label(
            bottom_bar,
            text="Choose an option: [1 - 8]",
            font=("Consolas", 9, "bold"),
            fg=self.c_green,
            bg=self.c_bg,
        ).pack(side="left", pady=4)

        exit_style = dict(btn_style)
        exit_style["anchor"] = "center"
        exit_style["fg"] = self.c_muted
        exit_style["padx"] = 18
        tk.Button(bottom_bar, text="[8]  Exit", command=self.destroy, **exit_style).pack(side="right")

        cfg_wrap = tk.Frame(bottom_bar, bg=self.c_bg)
        cfg_wrap.pack(expand=True)

        # Box 1: Desktop Shortcut
        desk_box = tk.Frame(cfg_wrap, bg="#22272e", padx=8, pady=2, highlightthickness=1, highlightbackground="#2d333b")
        desk_box.pack(side="left", padx=(0, 6))
        self.var_shortcut = tk.BooleanVar(value=self.desktop_shortcut)
        tk.Checkbutton(
            desk_box,
            text="Desktop Shortcut",
            variable=self.var_shortcut,
            command=self.toggle_desktop_shortcut,
            font=("Consolas", 8, "bold"),
            fg=self.c_muted,
            bg="#22272e",
            selectcolor="#14171c",
            activebackground="#22272e",
            activeforeground=self.c_text,
            cursor="hand2",
        ).pack()

        # Box 2: Alert Notification toggle
        alert_box = tk.Frame(
            cfg_wrap,
            bg="#22272e",
            padx=8,
            pady=2,
            highlightthickness=1,
            highlightbackground="#2d333b",
        )
        alert_box.pack(side="left", padx=(0, 6))

        self.var_alert = tk.BooleanVar(value=self.alert_notify)
        tk.Checkbutton(
            alert_box,
            text="Alert Notification",
            variable=self.var_alert,
            command=self.toggle_alert_notify,
            font=("Consolas", 8, "bold"),
            fg=self.c_muted,
            bg="#22272e",
            selectcolor="#14171c",
            activebackground="#22272e",
            activeforeground=self.c_text,
            cursor="hand2",
        ).pack()

        # Box 2: Subtle clickable helper pill for Taskbar pinning
        tip_btn = tk.Button(
            cfg_wrap,
            text="[?] Pin to Taskbar",
            command=self.show_taskbar_tip,
            font=("Consolas", 8),
            fg="#6b7280",
            bg="#1c2128",
            activebackground="#22272e",
            activeforeground=self.c_cyan,
            relief="flat",
            padx=8,
            pady=3,
            highlightthickness=1,
            highlightbackground="#2d333b",
            cursor="hand2",
        )
        tip_btn.pack(side="left")

        # Bind keyboard keys 1-8 for instant single-keypress control
        for key, fn in [
            ("1", self.launch_user),
            ("2", self.launch_dev),
            ("3", self.launch_both),
            ("4", self.force_show_paths),
            ("5", self.toggle_auto_check),
            ("6", self.check_updates),
            ("7", self.toggle_auto_update),
            ("8", self.destroy),
            ("<Escape>", self.destroy),
        ]:
            self.bind(key, lambda e, f=fn: f())

    def _add_btn(self, parent, text, cmd, style, accent=None):
        s = dict(style)
        if accent:
            s["fg"] = accent
        b = tk.Button(parent, text=text, command=cmd, **s)
        b.pack(fill="x", pady=2)
        return b

    def _refresh_display(self):
        if self.user_exe:
            self.lbl_user_build.config(text="User Build : FOUND", fg=self.c_green)
        else:
            self.lbl_user_build.config(text="User Build : NOT FOUND (extract fpdb-pyinstaller* in Downloads)", fg=self.c_warn)

        if self.py_exe and self.dev_app:
            self.lbl_dev_build.config(text="Dev Build  : READY", fg=self.c_green)
        else:
            self.lbl_dev_build.config(text="Dev Build  : MISSING .venv or fpdb.pyw", fg=self.c_warn)

        # Path check section
        if self.auto_check:
            self.lbl_check_hdr.config(text="[5] Auto-Path health check   : [ON]", fg=self.c_cyan)
            self._populate_paths()
            self.path_box.pack(fill="x", pady=(2, 0))
        else:
            self.lbl_check_hdr.config(text="[5] Auto-Path health check   : [OFF]", fg=self.c_warn)
            self.path_box.pack_forget()

         # Update section
        if self.auto_update:
            self.lbl_upd_hdr.config(text="[7] Auto-Update Notification : [ON]", fg=self.c_cyan)
        else:
            self.lbl_upd_hdr.config(text="[7] Auto-Update Notification : [OFF]", fg=self.c_warn)

        if self.update_lines:
            u_ver, u_stat, u_warn, u_link, d_ver, d_stat, d_warn, d_link = self.update_lines

            self.lbl_u_ver.config(text=u_ver)
            self.lbl_u_stat.config(text=u_stat, fg=self.c_warn if u_warn else self.c_cyan)
            if u_link:
                self.lbl_u_dl_pre.config(text="  -> Download     : ")
                self.lbl_u_link.config(text=u_link[0], cursor="hand2")
                self.lbl_u_link.bind("<Button-1>", lambda e, u=u_link[1]: webbrowser.open(u))
            else:
                self.lbl_u_dl_pre.config(text="")
                self.lbl_u_link.config(text="", cursor="")
                self.lbl_u_link.unbind("<Button-1>")

            self.lbl_d_ver.config(text=d_ver)
            self.lbl_d_stat.config(text=d_stat, fg=self.c_warn if d_warn else self.c_cyan)
            if d_link:
                self.lbl_d_dl_pre.config(text="  -> Download     : ")
                self.lbl_d_link.config(text=d_link[0], cursor="hand2")
                self.lbl_d_link.bind("<Button-1>", lambda e, u=d_link[1]: webbrowser.open(u))
            else:
                self.lbl_d_dl_pre.config(text="")
                self.lbl_d_link.config(text="", cursor="")
                self.lbl_d_link.unbind("<Button-1>")

            self.upd_box.pack(fill="x", pady=(2, 0))
        else:
            self.upd_box.pack_forget()
        self._fit_window()
          
    def _populate_paths(self):
        if self.user_exe:
            self.p_user_pre.config(text="  -> [OK] User EXE : ", fg=self.c_cyan)
            self.p_user_val.config(text=str(self.user_exe), fg=self.c_cyan)
        else:
            self.p_user_pre.config(text="  -> [!!] User EXE : ", fg=self.c_warn)
            self.p_user_val.config(text="NOT found in Desktop\\FPDB or Downloads", fg=self.c_warn)

        if self.py_exe:
            self.p_venv_pre.config(text="  -> [OK] Dev .venv: ", fg=self.c_cyan)
            self.p_venv_val.config(text=str(self.py_exe), fg=self.c_cyan)
        else:
            self.p_venv_pre.config(text="  -> [!!] Dev .venv: ", fg=self.c_warn)
            self.p_venv_val.config(text="NOT found!", fg=self.c_warn)

        if self.dev_app:
            self.p_app_pre.config(text="  -> [OK] Dev App  : ", fg=self.c_cyan)
            self.p_app_val.config(text=str(self.dev_app), fg=self.c_cyan)
        else:
            self.p_app_pre.config(text="  -> [!!] Dev App  : ", fg=self.c_warn)
            self.p_app_val.config(text="fpdb_3_legacy\\fpdb.pyw NOT found!", fg=self.c_warn)

    def force_show_paths(self):
        self.dev_dir, self.py_exe, self.dev_app = find_dev_paths()
        self.user_exe = find_user_exe()
        self._populate_paths()
        self.path_box.pack(fill="x", pady=(2, 0))
        self._fit_window()

    def toggle_auto_check(self):
        self.auto_check = not self.auto_check
        save_cfg(self.auto_check, self.auto_update, self.desktop_shortcut, self.alert_notify)
        self._refresh_display()

    def toggle_auto_update(self):
        self.auto_update = not self.auto_update
        save_cfg(self.auto_check, self.auto_update, self.desktop_shortcut, self.alert_notify)
        if self.auto_update:
            self.check_updates()
        else:
            self.update_lines = None
            self._refresh_display()

    def toggle_desktop_shortcut(self):
        self.desktop_shortcut = self.var_shortcut.get()
        save_cfg(self.auto_check, self.auto_update, self.desktop_shortcut, self.alert_notify)
        self._sync_shortcut(force_create=True)

    def _sync_shortcut(self, force_create=True):
        gui_file = Path(__file__).resolve()
        target_exe = self.py_exe if self.py_exe else (APP_DIR.parent / "FPDB 3 Portable Tiramisu Launcher.bat")
        args_str = f'"{gui_file}"' if self.py_exe else ""

        ps_cmd = (
            "$desk = [Environment]::GetFolderPath('Desktop'); "
            "$lnk = Join-Path $desk 'FPDB-3 Portable Tiramisu Launcher.lnk'; "
        )
        if self.desktop_shortcut:
            cond = "" if force_create else "if (-not (Test-Path $lnk)) { "
            end_cond = "" if force_create else " }"
            ps_cmd += (
                f"{cond}$ws = New-Object -ComObject WScript.Shell; $s = $ws.CreateShortcut($lnk); "
                f"$s.TargetPath = '{target_exe}'; $s.Arguments = '{args_str}'; "
                f"$s.WorkingDirectory = '{gui_file.parent}'; "
                f"if (Test-Path '{ICON_FILE}') {{ $s.IconLocation = '{ICON_FILE},0' }}; "
                "$s.Save(); "
                "Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public class Lnk { [DllImport(\"shell32.dll\")] public static extern int SHGetPropertyStoreFromParsingName([MarshalAs(UnmanagedType.LPWStr)] string pszPath, IntPtr pbc, int flags, ref Guid riid, out IPropertyStore ppv); [ComImport, Guid(\"886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99\"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)] public interface IPropertyStore { int GetCount(out uint c); int GetAt(uint i, out PropertyKey p); int GetValue(ref PropertyKey k, out PropVariant v); int SetValue(ref PropertyKey k, ref PropVariant v); int Commit(); } [StructLayout(LayoutKind.Sequential)] public struct PropertyKey { public Guid fmtid; public uint pid; } [StructLayout(LayoutKind.Explicit)] public struct PropVariant { [FieldOffset(0)] public ushort vt; [FieldOffset(8)] public IntPtr ptr; } public static void SetId(string path, string id) { Guid g = new Guid(\"886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99\"); IPropertyStore store; SHGetPropertyStoreFromParsingName(path, IntPtr.Zero, 2, ref g, out store); PropertyKey k = new PropertyKey { fmtid = new Guid(\"9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3\"), pid = 5 }; PropVariant v = new PropVariant { vt = 31, ptr = Marshal.StringToCoTaskMemUni(id) }; store.SetValue(ref k, ref v); store.Commit(); } }'; "
                f"[Lnk]::SetId($lnk, 'FPDB3.Tiramisu.Portable.Launcher'); ie4uinit.exe -show{end_cond}"
            )
        else:
            ps_cmd += "if (Test-Path $lnk) { Remove-Item $lnk -Force }"

        subprocess.Popen(["powershell", "-NoProfile", "-Command", ps_cmd], creationflags=0x08000000)

    def show_taskbar_tip(self):
        win = tk.Toplevel(self)
        win.title("Pin to Taskbar")
        win.configure(bg=self.c_bg)
        win.resizable(False, False)
        win.transient(self)
        win.grab_set()

        if ICON_FILE.is_file():
            try:
                win.iconbitmap(str(ICON_FILE))
            except Exception:
                pass

        box = tk.Frame(win, bg=self.c_card, padx=16, pady=14, highlightthickness=1, highlightbackground="#2d333b")
        box.pack(padx=14, pady=14)

        tk.Label(
            box,
            text="How to Pin to Windows Taskbar",
            font=("Segoe UI", 10, "bold"),
            fg=self.c_green,
            bg=self.c_card,
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        msg = (
            "Windows blocks apps from auto-pinning themselves.\n"
            "Windows is a right clean shirt.\n"
            "To pin this launcher permanently in 3 seconds:\n\n"
            "  1. Keep [✓] Desktop Shortcut checked.\n"
            "  2. Right-click the Desktop icon -> Pin to taskbar.\n"
            "  3. Uncheck Desktop Shortcut here if you want\n"
            "     a clean Desktop (your Taskbar icon stays!)."
        )
        tk.Label(
            box,
            text=msg,
            font=("Consolas", 8),
            fg=self.c_text,
            bg=self.c_card,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(0, 10))

        tk.Button(
            box,
            text="Got it",
            command=win.destroy,
            font=("Segoe UI", 8, "bold"),
            fg=self.c_green,
            bg="#22272e",
            activebackground="#2d333b",
            activeforeground=self.c_green,
            relief="flat",
            padx=16,
            pady=4,
            cursor="hand2",
        ).pack(anchor="e")

        win.update_idletasks()
        x = self.winfo_x() + (self.winfo_width() // 2) - (win.winfo_width() // 2)
        y = self.winfo_y() + (self.winfo_height() // 2) - (win.winfo_height() // 2)
        win.geometry(f"+{x}+{y}")

    def toggle_alert_notify(self):
        self.alert_notify = self.var_alert.get()
        save_cfg(self.auto_check, self.auto_update, self.desktop_shortcut, self.alert_notify)
        if self.alert_notify:
            self._flash_taskbar()

    def _flash_taskbar(self):
        try:
            class FLASHWINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", ctypes.c_uint),
                    ("hwnd", ctypes.c_void_p),
                    ("dwFlags", ctypes.c_uint),
                    ("uCount", ctypes.c_uint),
                    ("dwTimeout", ctypes.c_uint),
                ]

            hwnd = ctypes.windll.user32.GetParent(self.winfo_id())
            if not hwnd:
                hwnd = self.winfo_id()

            # 2 = FLASHW_TRAY, 12 = FLASHW_TIMERNOFG (pulses until focused)
            info = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, 2 | 12, 5, 0)
            ctypes.windll.user32.FlashWindowEx(ctypes.byref(info))
        except Exception:
            pass

    def check_updates(self):
        self.update_lines = (
            "  -> User version : Checking GitHub...",
            "  -> Status       : Please wait...",
            False,
            None,
            "  -> Dev version  : Checking GitHub...",
            "  -> Status       : Please wait...",
            False,
            None,
        )
        self._refresh_display()
        threading.Thread(target=self._fetch_github_worker, daemon=True).start()

    def _fetch_github_worker(self):
        headers = {"User-Agent": "FPDB3-Tiramisu-Launcher"}
        gh_rel = "Unavailable"
        gh_dev = "Unavailable"

        try:
            url_rel = "https : // api . github . com / repos / jejellyroll-fr / fpdb-3 / releases / latest".replace(" ", "")
            with urlopen(Request(url_rel, headers=headers), timeout=6) as resp:
                gh_rel = json.loads(resp.read().decode("utf-8")).get("tag_name", "Unavailable")
        except Exception:
            pass

        try:
            url_dev = "https : // api . github . com / repos / jejellyroll-fr / fpdb-3 / branches / development".replace(" ", "")
            with urlopen(Request(url_dev, headers=headers), timeout=6) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                gh_dev = data["commit"]["commit"]["committer"]["date"][:10]
        except Exception:
            pass

        local_dev_date = "Unknown"
        if self.dev_app and self.dev_app.is_file():
            ts = self.dev_app.stat().st_mtime
            local_dev_date = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d")

        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        rel_page = "https : // github . com / jejellyroll-fr / fpdb-3 / releases / latest".replace(" ", "")
        dev_page = "https : // github . com / jejellyroll-fr / fpdb-3 / tree / development".replace(" ", "")

        # --- User Status ---
        u_ver_line = f"  -> User version : {gh_rel} (Local: {LOCAL_USER_VER})"
        if gh_rel == "Unavailable":
            u_stat_line = f"  -> Status       : GitHub unreachable (Last checked: {now_str})"
            u_warn, u_link = True, None
        elif gh_rel.lower() not in (LOCAL_USER_VER.lower(), LOCAL_USER_VER.lstrip("v").lower()):
            u_stat_line = f"  -> Status       : Newer User release available ({gh_rel}) (Last checked: {now_str})"
            u_warn, u_link = True, (f"GitHub Releases ({gh_rel})", rel_page)
        else:
            u_stat_line = f"  -> Status       : Up to date (Last checked: {now_str})"
            u_warn, u_link = False, None

        # --- Dev Status ---
        d_ver_line = f"  -> Dev version  : {gh_dev} (Local: {local_dev_date})"
        if gh_dev == "Unavailable":
            d_stat_line = f"  -> Status       : GitHub unreachable (Last checked: {now_str})"
            d_warn, d_link = True, None
        elif local_dev_date != "Unknown" and gh_dev > local_dev_date:
            d_stat_line = f"  -> Status       : Newer Dev commit available ({gh_dev}) (Last checked: {now_str})"
            d_warn, d_link = True, ("GitHub development branch", dev_page)
        else:
            d_stat_line = f"  -> Status       : Up to date (Last checked: {now_str})"
            d_warn, d_link = False, None

        self.update_lines = (
            u_ver_line, u_stat_line, u_warn, u_link,
            d_ver_line, d_stat_line, d_warn, d_link,
        )
        self.after(0, self._refresh_display)

        if self.alert_notify and (u_link or d_link):
            self.after(100, self._flash_taskbar)

    def launch_user(self):
        if not self.user_exe:
            self.lbl_user_build.config(text="User Build : ERROR - fpdb.exe not found!", fg=self.c_warn)
            return
        subprocess.Popen([str(self.user_exe)], cwd=str(self.user_exe.parent))
        self.destroy()

    def launch_dev(self):
        if not (self.py_exe and self.dev_app):
            self.lbl_dev_build.config(text="Dev Build  : ERROR - .venv or fpdb.pyw missing!", fg=self.c_warn)
            return
        subprocess.Popen([str(self.py_exe), str(self.dev_app)], cwd=str(self.dev_dir))
        self.destroy()

    def launch_both(self):
        if self.user_exe:
            subprocess.Popen([str(self.user_exe)], cwd=str(self.user_exe.parent))
            time.sleep(1.5)
        if self.py_exe and self.dev_app:
            subprocess.Popen([str(self.py_exe), str(self.dev_app)], cwd=str(self.dev_dir))
        self.destroy()


if __name__ == "__main__":
    app = TiramisuLauncher()
    app.mainloop()
