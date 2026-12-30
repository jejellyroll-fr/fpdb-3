# Copyright 2011 Gimick bbtgaf@googlemail.com
# Updated 2024 - Modernized version with improved site detection
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as published by
# the Free Software Foundation, version 3 of the License.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program. If not, see <http://www.gnu.org/licenses/>.
# In the "official" distribution you can find the license in agpl-3.0.txt.

"""Modernized poker site detection module.

Detects installed poker sites by scanning common installation paths and
hand history directories. Supports multiple platforms (Windows, Linux, macOS)
and handles multiple hero names per site.

Features:
- Support for PokerStars (all regions: .com, .fr, .it, .es, .pt, .de, and the
  retired .uk client's folders on Windows and Wine) and the PokerStars on
  Betfair skin
- Winamax detection with account-specific paths
- iPoker network (all major skins including French FDJ, PMU, Italian, etc.)
- Americas Cardroom (ACR) and WPN network
- SealsWithClubs (SwC)
- Unibet (2026 Relax Gaming client, not the historical iPoker skin)
- Improved error handling and logging
- Cross-platform compatibility
- Multiple hero detection
- Archive folder filtering

Usage:
    detector = DetectInstalledSites()  # Detect all sites
    detector = DetectInstalledSites("PokerStars")  # Detect specific site
"""

from __future__ import annotations

import codecs
import fnmatch
import ntpath
import os
import platform
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from fpdb_3_legacy import Configuration
from fpdb_3_legacy.iPoker.dispatcher import IPOKER_SKINS
from fpdb_3_legacy.loggingFpdb import get_logger

log = get_logger("detect_installed_sites")

SITE_DETECTION_ERRORS = (AttributeError, KeyError, OSError, TypeError, ValueError)


# Platform-specific path helpers
def get_windows_paths() -> dict[str, str]:
    """Get Windows-specific paths."""
    return {
        "program_files": os.getenv("PROGRAMFILES", "C:\\Program Files"),
        "program_files_x86": os.getenv("PROGRAMFILES(X86)", "C:\\Program Files (x86)"),
        "local_appdata": os.getenv("LOCALAPPDATA", ""),
        "appdata": os.getenv("APPDATA", ""),
        "userprofile": os.getenv("USERPROFILE", ""),
    }


def get_linux_paths() -> dict[str, str]:
    """Get Linux-specific paths (Wine)."""
    home = Path.home()
    return {
        "wine_drive_c": str(home / ".wine" / "drive_c"),
        "wine_program_files": str(home / ".wine" / "drive_c" / "Program Files"),
        "wine_program_files_x86": str(home / ".wine" / "drive_c" / "Program Files (x86)"),
        "wine_users": str(home / ".wine" / "drive_c" / "users"),
    }


def get_mac_paths() -> dict[str, str]:
    """Get macOS-specific paths."""
    home = Path.home()
    return {
        "applications": "/Applications",
        "app_support": str(home / "Library" / "Application Support"),
        "documents": str(home / "Documents"),
    }


#: The encodings the text converters try, in their order (PokerStars, Unibet and
#: Betclic's ``codepage``); ISO-8859-1, their last, decodes any byte.
HISTORY_ENCODINGS = ("utf-8", "cp1252")


def _decode_history(data: bytes) -> str:
    """The start of a history file, decoded as its converter would read it.

    A hero name must reach the configuration as the importer will store it: a
    CP1252 "André" decoded as UTF-8 with replacement characters became "Andr�"
    and matched no player (#854). The read stops at a byte count, so a UTF-8
    character cut there is held back instead of failing the whole decode.
    """
    for encoding in HISTORY_ENCODINGS:
        try:
            return codecs.getincrementaldecoder(encoding)().decode(data, final=False)
        except UnicodeDecodeError:
            continue
    return data.decode("iso-8859-1")


class SiteDetector:
    """Base class for site-specific detectors."""

    def __init__(self, config: Any) -> None:
        """Initialize site detector with configuration."""
        self.config = config
        self.os_family = config.os_family
        self.platform = platform.system()

    def detect(self) -> dict[str, Any]:
        """Override in subclasses."""
        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _find_heroes_in_path(self, path: str, exclude_dirs: list[str] | None = None) -> list[str]:
        """Find hero directories in a given path, excluding common non-hero folders."""
        if exclude_dirs is None:
            exclude_dirs = [
                "archive",
                "backup",
                "old",
                "temp",
                "XMLHandHistory",
                "TournSummary",
                "Replayer",
                "Avatars",
                "Sounds",
            ]

        heroes = []
        if Path(path).exists():
            try:
                for item in os.listdir(path):
                    item_path = Path(path) / item
                    if (
                        item_path.is_dir()
                        and item.lower() not in [d.lower() for d in exclude_dirs]
                        and not item.startswith(".")
                    ):
                        heroes.append(item)
            except (OSError, PermissionError) as e:
                log.debug("Cannot access %s: %s", path, e)

        return heroes

    def _check_path_exists(self, *paths: str) -> str | None:
        """Check if any of the given paths exist and return the first one found."""
        for path in paths:
            if path and Path(path).exists():
                return path
        return None

    # How many of the newest files to read, and how much of each, to name the hero.
    HERO_FILES = 20
    HERO_BYTES = 16384

    @staticmethod
    def _text_files(folder: Path) -> list[Path]:
        """The ``.txt`` files directly in ``folder``; none when it cannot be listed."""
        try:
            return [path for path in folder.iterdir() if path.suffix.lower() == ".txt" and path.is_file()]
        except OSError as e:
            log.debug("Cannot list %s: %s", folder, e)
            return []

    def _hero_in_newest(self, files: Iterable[Path], pattern: re.Pattern[str]) -> str:
        """The ``NAME`` that ``pattern`` finds in the newest of ``files``, or "" when none says."""
        try:
            newest = sorted(files, key=lambda path: path.stat().st_mtime, reverse=True)
        except OSError as e:
            log.debug("Cannot stat hand-history files: %s", e)
            return ""
        for path in newest[: self.HERO_FILES]:
            try:
                with path.open("rb") as handle:
                    # Windows files carry CRLF; normalise before matching, as the
                    # converters do when reading.
                    head = _decode_history(handle.read(self.HERO_BYTES)).replace("\r\n", "\n")
            except OSError as e:
                log.debug("Cannot read %s: %s", path, e)
                continue
            match = pattern.search(head)
            if match:
                return match.group("NAME").strip()
        return ""


#: PokerStars skins whose client folder is not named after the skin. PokerStars
#: on Betfair (#733) keeps its histories under %LOCALAPPDATA%\Betfair.UK, per
#: PokerTracker 4's documentation for its 4.19 support of the skin.
POKERSTARS_VARIANT_FOLDERS: dict[str, str] = {"PokerStars on Betfair": "Betfair.UK"}


class PokerStarsDetector(SiteDetector):
    """PokerStars detector supporting all regions (.com, .fr, .it, .es, .pt, .de) and Betfair."""

    # Only the hero's hole cards are dealt face down to a history: "Dealt to
    # Hero [Qd 2d]". A stud opponent's upcard is one card a street ("Dealt to
    # bob [4h]", then "[4h] [5c]"), so two cards or more in one bracket are the
    # hero's (#854).
    RE_HERO = re.compile(r"^Dealt to (?P<NAME>.+?) \[[^\]\s]+(?: [^\]\s]+)+\]", re.MULTILINE)

    def detect(self) -> dict[str, Any]:
        """Detect PokerStars installation and heroes."""
        # Platform-specific variant names
        if self.platform == "Darwin":  # macOS
            pokerstars_variants = [
                "PokerStars",
                "PokerStarsFR",  # macOS uses no dot
                "PokerStarsIT",
                "PokerStarsES",
                "PokerStarsPT",
                "PokerStarsEU",
                "PokerStarsDE",
            ]
        else:  # Windows and Linux
            pokerstars_variants = [
                "PokerStars",
                "PokerStars.FR",
                "PokerStars.IT",
                "PokerStars.ES",
                "PokerStars.PT",
                "PokerStars.EU",
                "PokerStars.DE",
                "PokerStars on Betfair",
                # The retired UK client (#889): its folder may still hold
                # histories to import. No macOS spelling is known, so none
                # is guessed above.
                "PokerStars.UK",
                # The Romanian client (#990), in its own folder like the other
                # regional sites. No macOS spelling is known, so none is guessed.
                "PokerStars.RO",
            ]

        # Detecting all installed variants
        detected_variants = []
        for variant in pokerstars_variants:
            result = self._detect_variant(variant)
            if result["detected"]:
                detected_variants.append(result)

        # Return the first found for compatibility, but store all the variants detected
        if detected_variants:
            # Store all detected variants for future use
            self.all_detected_variants = detected_variants
            return detected_variants[0]

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _detect_variant(self, variant: str) -> dict[str, Any]:  # noqa: C901
        """Detect a specific PokerStars variant."""
        hhpath = None
        tspath = None
        folder = POKERSTARS_VARIANT_FOLDERS.get(variant, variant)

        if self.platform == "Windows":
            paths = get_windows_paths()
            # Modern Windows (Vista+)
            hhpath = self._check_path_exists(
                str(Path(paths["local_appdata"]) / folder / "HandHistory"),
                str(Path(paths["appdata"]) / folder / "HandHistory"),
                str(Path(paths["program_files"]) / folder / "HandHistory"),
                str(Path(paths["program_files_x86"]) / folder / "HandHistory"),
            )
            tspath = self._check_path_exists(
                str(Path(paths["local_appdata"]) / folder / "TournSummary"),
                str(Path(paths["appdata"]) / folder / "TournSummary"),
                str(Path(paths["program_files"]) / folder / "TournSummary"),
                str(Path(paths["program_files_x86"]) / folder / "TournSummary"),
            )

        elif self.platform == "Linux":
            paths = get_linux_paths()
            # Wine installation. A client that keeps its histories in the user's
            # AppData, as Betfair's does and the UK one did (#889), has them under
            # the Wine user's profile.
            wine_local = sorted(Path(paths["wine_users"]).glob(f"*/AppData/Local/{folder}"))
            hhpath = self._check_path_exists(
                str(Path(paths["wine_program_files"]) / folder / "HandHistory"),
                str(Path(paths["wine_program_files_x86"]) / folder / "HandHistory"),
                *(str(local / "HandHistory") for local in wine_local),
            )
            tspath = self._check_path_exists(
                str(Path(paths["wine_program_files"]) / folder / "TournSummary"),
                str(Path(paths["wine_program_files_x86"]) / folder / "TournSummary"),
                *(str(local / "TournSummary") for local in wine_local),
            )

        elif self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            # macOS paths - check both with and without dots for compatibility
            base_variant = variant.replace(".", "")  # Remove dots for macOS paths
            hhpath = self._check_path_exists(
                str(Path(paths["app_support"]) / variant / "HandHistory"),
                str(Path(paths["app_support"]) / base_variant / "HandHistory"),
                # Alternative paths that might exist
                str(Path(paths["documents"]) / variant / "HandHistory"),
                str(Path(paths["documents"]) / base_variant / "HandHistory"),
            )
            tspath = self._check_path_exists(
                str(Path(paths["app_support"]) / variant / "TournSummary"),
                str(Path(paths["app_support"]) / base_variant / "TournSummary"),
                str(Path(paths["documents"]) / variant / "TournSummary"),
                str(Path(paths["documents"]) / base_variant / "TournSummary"),
            )

        if hhpath:
            heroes = self._find_heroes_in_path(hhpath)
            if heroes:
                hero = heroes[0]  # Take first hero found
                final_hhpath = str(Path(hhpath) / hero)
                final_tspath = str(Path(tspath) / hero) if tspath else ""

                return {
                    "detected": True,
                    "hhpath": final_hhpath,
                    "heroname": hero,
                    "tspath": final_tspath,
                    "variant": variant,
                }
            files = self._text_files(Path(hhpath))
            if files:
                # Histories written straight into HandHistory, with no folder
                # per player: the folder itself is the one to import, and the
                # newest hands name the hero (#854).
                hero = self._hero_in_newest(files, self.RE_HERO)
                return {
                    "detected": True,
                    "hhpath": hhpath,
                    "heroname": hero,
                    "tspath": tspath or "",
                    "variant": variant,
                }

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}


class WinamaxDetector(SiteDetector):
    """Winamax detector with account-specific path handling."""

    def detect(self) -> dict[str, Any]:
        """Detect Winamax installation."""
        for base_path in self._account_roots():
            found = self._first_account_with_history(base_path)
            if found is not None:
                account, history_path = found
                return {
                    "detected": True,
                    "hhpath": history_path,
                    "heroname": account,
                    "tspath": "",  # Winamax doesn't separate tournament summaries
                }

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _account_roots(self) -> list[str]:
        """Every place this platform's client may keep its accounts, best first.

        All of them are tried, and the search stops at the first that holds an
        actual history -- not at the first that merely exists. The client
        creates its tree as soon as it runs, so a root can be there and empty
        while the hands sit in another one; stopping at it would hide them, and
        report a client that is plainly installed as not detected.
        """
        if self.platform == "Windows":
            paths = get_windows_paths()
            return [
                # The current client keeps its accounts under a "documents"
                # folder, exactly as it does on macOS and Linux. Only the two
                # older layouts used to be probed, so a Windows player of the
                # current client was told Winamax was not installed and had to
                # type the path in by hand -- and, one level being easy to miss,
                # sometimes typed the parent of the history folder.
                str(Path(paths["appdata"]) / "Winamax" / "documents" / "accounts"),
                str(Path(paths["local_appdata"]) / "Winamax" / "documents" / "accounts"),
                str(Path(paths["appdata"]) / "Winamax" / "accounts"),
                str(Path(paths["local_appdata"]) / "Winamax" / "accounts"),
            ]

        if self.platform == "Linux":
            # The native app first, then every Wine prefix.
            paths = get_linux_paths()
            wine_users_path = Path(paths["wine_users"])
            return [
                str(Path.home() / ".config" / "winamax" / "documents" / "accounts"),
                *(str(path) for path in wine_users_path.glob("*/AppData/Roaming/Winamax/accounts")),
            ]

        if self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            return [
                str(Path(paths["app_support"]) / "Winamax" / "documents" / "accounts"),
                str(Path(paths["app_support"]) / "Winamax" / "accounts"),
            ]

        return []

    @staticmethod
    def _first_account_with_history(base_path: str) -> tuple[str, str] | None:
        """The first account under ``base_path`` with a history folder, if any."""
        try:
            accounts = os.listdir(base_path)
        except (FileNotFoundError, NotADirectoryError):
            # Ordinary, now that every candidate root is tried: most of them do
            # not exist on any one machine. Only a real access failure below is
            # worth a trace.
            return None
        except OSError:
            log.exception("Error detecting Winamax under %s", base_path)
            return None

        for account in accounts:
            history_path = Path(base_path) / account / "history"
            if history_path.exists():
                return account, str(history_path)
        return None


# Folders of an iPoker data directory that hold no player's hand histories.
IPOKER_NON_PLAYER_FOLDERS = ("cache", "logs", "plugins", "qml", "missions")


# Skins whose Windows data directory is not named after the skin itself.
# Detection probes %LOCALAPPDATA%/<skin>/data by default; these are the extra
# directory names to try for a given skin.
WINDOWS_IPOKER_DATA_DIR_ALIASES: dict[str, tuple[str, ...]] = {
    # New Entain France client (iPoker network since the 2026 migration).
    "Bwin.fr Poker": ("bwin Poker France",),
    # bet365.fr: the exact directory name is still to be confirmed on a real
    # install; IPOKER_CLIENT_NAME_PATTERNS below catches the other spellings.
    "Bet365.fr Poker": ("bet365 Poker France", "bet365.fr Poker", "bet365.fr", "bet365fr"),
    # ChampionPoker (#926): the client is named "Championpoker Poker", as its
    # macOS data folder is; IPOKER_CLIENT_NAME_PATTERNS catches other spellings.
    "ChampionPoker": ("Championpoker Poker", "Championpoker"),
}

# Skins whose client folder, uninstall entry or macOS container name is not
# known exactly. Each pattern is matched case-insensitively (fnmatch) against:
# the folders of %LOCALAPPDATA% and %APPDATA%, the DisplayName of the Windows
# uninstall entries and the App Paths executables, and the macOS containers.
# They are the iPoker dispatcher's own folder patterns, so a folder found here
# is one whose hands the importer files under the same skin. bet365.fr's
# require the French marker: the international "Bet365 Poker" client is never
# taken for it.
IPOKER_CLIENT_NAME_PATTERNS: dict[str, tuple[str, ...]] = {
    skin.site_name: skin.folder_patterns for skin in IPOKER_SKINS if skin.folder_patterns
}

# Folders that can hold the iPoker data directory inside a macOS sandbox
# container, under Data/Library/Application Support.
# Not confirmed yet (#717): bet365.fr's bundle id and folder name (no Mac to
# check on). Containers are found by IPOKER_CLIENT_NAME_PATTERNS or by
# MAC_IPOKER_CONTAINER_HINTS; these names are probed inside them, and any
# folder matching the patterns is taken when the container can be listed.
MAC_IPOKER_SUPPORT_DIRS: dict[str, tuple[str, ...]] = {
    "Bet365.fr Poker": ("bet365.fr Online Poker", "bet365.fr PLAY", "bet365.fr Poker", "bet365 Poker France"),
    # Confirmed on a real install (#926): container com.championpoker.poker,
    # hands in "Championpoker Poker/<account>/History/Data/Tables".
    "ChampionPoker": ("Championpoker Poker",),
}

# Containers that may belong to a skin even though their name lacks the
# French marker (one bundle id shared by every bet365 market, for instance).
# Only the MAC_IPOKER_SUPPORT_DIRS names are probed in those.
MAC_IPOKER_CONTAINER_HINTS: dict[str, tuple[str, ...]] = {
    "Bet365.fr Poker": ("*bet365*",),
}

UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL_KEY_WOW64 = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
APP_PATHS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"


def matches_any(name: str, patterns: Iterable[str]) -> bool:
    """Whether ``name`` matches one of the fnmatch ``patterns``, ignoring case."""
    folded = name.casefold()
    return any(fnmatch.fnmatchcase(folded, pattern.casefold()) for pattern in patterns)


def matching_subfolders(parent: str | Path, patterns: Iterable[str]) -> list[Path]:
    """The folders directly under ``parent`` whose name matches ``patterns``, sorted by name.

    A parent that is missing, empty or cannot be listed yields nothing.
    """
    patterns = tuple(patterns)
    if not parent or not patterns:
        return []
    try:
        with os.scandir(parent) as entries:
            found = [Path(entry.path) for entry in entries if entry.is_dir() and matches_any(entry.name, patterns)]
    except OSError:
        return []
    return sorted(found, key=lambda path: path.name.casefold())


def _registry_value(winreg: Any, key: Any, name: str) -> str:
    try:
        value, _kind = winreg.QueryValueEx(key, name)
    except OSError:
        return ""
    return value.strip() if isinstance(value, str) else ""


def _registry_subkeys(winreg: Any, key: Any) -> list[str]:
    names = []
    index = 0
    while True:
        try:
            names.append(winreg.EnumKey(key, index))
        except OSError:
            return names
        index += 1


def _folder_of_executable(value: str) -> str:
    """The folder of the executable a registry value names, as in ``"<dir>/client.exe",0``.

    A registry value is a Windows path whatever platform reads it, so it is
    split the Windows way.
    """
    path = value.strip()
    if path.startswith('"'):
        path = path[1:].split('"', 1)[0]
    else:
        path = path.split(",", 1)[0].strip()
    return ntpath.dirname(path) if path else ""


def ipoker_skin_of(path: str) -> str | None:
    """The iPoker skin the importer files the hands under ``path`` under, if any names it."""
    path_lower = path.lower()
    return next((skin.site_name for skin in IPOKER_SKINS if skin.matches(path_lower)), None)


def routed_to(skin: str, candidates: Iterable[str]) -> list[str]:
    """The ``candidates`` whose hands would not be filed under another skin than ``skin``.

    A folder found by name pattern or through the registry may sit under a
    generic one ("<install>/bet365/data"): offering it would import the French
    hands under the international room.
    """
    kept = []
    for candidate in candidates:
        owner = ipoker_skin_of(candidate)
        if owner is None or owner == skin:
            kept.append(candidate)
        else:
            log.info("Skipping %s for %s: its hands would be filed under %s", candidate, skin, owner)
    return kept


def windows_registry_install_dirs(patterns: Iterable[str], winreg: Any = None) -> list[str]:
    """Install folders of the Windows programs whose name matches ``patterns``.

    Reads the uninstall entries of HKCU and HKLM (32-bit view included): the
    DisplayName is matched, then InstallLocation, or the folder of DisplayIcon,
    is taken. Also reads the App Paths executables. Nothing is hardcoded: the
    registry says where the client was installed, whatever drive or folder the
    user picked. Returns an empty list off Windows or when nothing can be read.
    """
    patterns = tuple(patterns)
    if winreg is None:
        try:
            import winreg  # noqa: PLC0415 - only exists on Windows
        except ImportError:
            return []
    if not patterns:
        return []

    found: list[str] = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for root in (UNINSTALL_KEY, UNINSTALL_KEY_WOW64):
            found.extend(_uninstall_locations(winreg, hive, root, patterns))
        found.extend(_app_paths_locations(winreg, hive, patterns))
    return list(dict.fromkeys(found))


def _uninstall_locations(winreg: Any, hive: Any, root: str, patterns: tuple[str, ...]) -> list[str]:
    found = []
    try:
        with winreg.OpenKey(hive, root) as uninstall:
            for subkey in _registry_subkeys(winreg, uninstall):
                try:
                    with winreg.OpenKey(uninstall, subkey) as entry:
                        if not matches_any(_registry_value(winreg, entry, "DisplayName") or subkey, patterns):
                            continue
                        location = _registry_value(winreg, entry, "InstallLocation") or _folder_of_executable(
                            _registry_value(winreg, entry, "DisplayIcon"),
                        )
                except OSError:
                    continue
                if location:
                    found.append(location)
    except OSError:
        return []
    return found


def _app_paths_locations(winreg: Any, hive: Any, patterns: tuple[str, ...]) -> list[str]:
    found = []
    try:
        with winreg.OpenKey(hive, APP_PATHS_KEY) as app_paths:
            for subkey in _registry_subkeys(winreg, app_paths):
                if not matches_any(subkey, patterns):
                    continue
                try:
                    with winreg.OpenKey(app_paths, subkey) as entry:
                        location = _registry_value(winreg, entry, "Path") or _folder_of_executable(
                            _registry_value(winreg, entry, ""),
                        )
                except OSError:
                    continue
                if location:
                    found.append(location)
    except OSError:
        return []
    return found


class iPokerDetector(SiteDetector):  # noqa: N801
    """iPoker network detector supporting all major skins including French, Italian, Spanish."""

    def __init__(self, config: Any, hero_names: Iterable[str] = ()) -> None:
        """Initialize iPoker detector.

        ``hero_names`` are screen names to try first when a skin's folder can
        be checked but not listed (see :meth:`_probe_known_heroes`).
        """
        super().__init__(config)
        self.all_detected_skins: list[dict[str, Any]] = []  # Store all detected skins
        self.hero_names = [name for name in hero_names if name]
        # Skins whose data folder exists but that macOS refused to list, with that folder.
        self.protected_skins: dict[str, str] = {}

    def detect(self) -> dict[str, Any]:
        """Detect iPoker installations."""
        ipoker_skins = [
            # French Skins
            "PMU Poker",
            "FDJ Poker",
            "En ligne",  # Parions Sport en ligne (FDJ)
            "Parions Sport en ligne",
            "Betclic Poker",
            "Betclic PokerX",
            "BetclicPoker",
            "Poker770",
            "NetBet Poker",
            "Barrière Poker",
            "Winamax Poker",  # old iPoker skin
            "Bwin.fr Poker",
            "PartyPoker.fr",
            "Bet365.fr Poker",
            # UK Skins
            "Red Star Poker",
            "RedStar Poker",
            "Titan Poker",
            "Bet365 Poker",
            "William Hill Poker",
            "Paddy Power Poker",
            "Betfair Poker",
            "Coral Poker",
            "Genting Poker",
            "Mansion Poker",
            "Winner Poker",
            "Ladbrokes Poker",
            "Sky Poker",
            # Italian Skins
            "Sisal Poker",
            "Lottomatica Poker",
            "Eurobet Poker",
            "Snai Poker",
            "Goldbet Poker",
            "Gioco Digitale",
            "Gioco Digitale Poker",
            # Spanish Skins
            "Casino Barcelona Poker",
            "Sportium Poker",
            "Marca Apuestas Poker",
            "Marca Poker",
            # German/Austrian Skins
            "Everest Poker",
            "Bet-at-home Poker",
            "Mybet Poker",
            "bwin Poker",  # Sometimes uses iPoker
            # Nordic Skins
            "Betsson Poker",
            "Betsson",
            "betsson",
            "Betsafe Poker",
            "NordicBet Poker",
            "Nordicbet Poker",
            # Other European Skins
            "Unibet Poker",
            "Maria Casino Poker",
            "LeoVegas Poker",
            "Mr Green Poker",
            "Redbet Poker",
            "Expekt Poker",
            "Coolbet Poker",
            "ChampionPoker",
            # Network/Generic
            "iPoker",
            "Playtech Poker",
            "iPoker Network",
            # Additional skins that might exist
            "Chilipoker",
            "Poker Heaven",
            "Blue Square Poker",
            "Dafa Poker",
            "Dafabet Poker",
            "Fun88 Poker",
            "Bet-at-home",
            "NetBet",
            "NetBet.fr",
            "NetBet.it",
            "Betclic.fr",
            "Betclic.it",
            "PMU.fr",
            "FDJ.fr",
            # Alternative names
            "PMUPoker",
            "FDJPoker",
            "BetclicPoker",
            "RedStarPoker",
            "TitanPoker",
            "WilliamHill",
            "PaddyPower",
            "BetfairPoker",
            "CoralPoker",
            "GentingPoker",
            "MansionPoker",
            "WinnerPoker",
            "LadbrokesPoker",
            "SkyPoker",
        ]

        # Detect all iPoker skins
        self.all_detected_skins = []
        self.protected_skins = {}

        # First try individual skin folders
        for skin in ipoker_skins:
            result = self._detect_skin(skin)
            if result["detected"]:
                self.all_detected_skins.append(result)

        # Then try PokerClient folder structure
        result = self._detect_pokerclient()
        if result["detected"]:
            self.all_detected_skins.append(result)

        # Return the first detected skin for backward compatibility
        if self.all_detected_skins:
            return self.all_detected_skins[0]

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def get_all_detected_skins(self) -> list[dict[str, Any]]:
        """Get all detected iPoker skins."""
        return self.all_detected_skins

    def _detect_skin(self, skin: str) -> dict[str, Any]:  # noqa: C901, PLR0912
        """Detect a specific iPoker skin."""
        base_path = None

        if self.platform == "Windows":
            paths = get_windows_paths()
            candidates = []
            for folder in (skin, *WINDOWS_IPOKER_DATA_DIR_ALIASES.get(skin, ())):
                candidates.append(str(Path(paths["local_appdata"]) / folder / "data"))
                candidates.append(str(Path(paths["appdata"]) / folder / "data"))
            candidates.extend(self._windows_pattern_candidates(skin, paths))
            base_path = self._check_path_exists(*candidates)

        elif self.platform == "Linux":
            paths = get_linux_paths()
            # Wine paths for Windows clients
            wine_paths = []
            wine_users_path = Path(paths["wine_users"])
            wine_paths.extend([str(p) for p in wine_users_path.glob(f"*/AppData/Local/{skin}/data")])

            # Also check Program Files in Wine
            wine_pf = str(Path(paths["wine_program_files"]) / skin / "data")
            wine_pf_x86 = str(Path(paths["wine_program_files_x86"]) / skin / "data")

            base_path = wine_paths[0] if wine_paths else self._check_path_exists(wine_pf, wine_pf_x86)

        elif self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            # Check for sandboxed apps in Containers
            home = Path.home()
            containers_path = str(home / "Library" / "Containers")

            # Special handling for known macOS iPoker apps
            if skin == "PMU Poker":
                # PMU Poker on macOS uses a sandboxed container
                # Check both "PMU PLAY" (modern) and "PMU Online Poker" (legacy/alternative)
                pmu_container = self._check_path_exists(
                    str(
                        Path(containers_path)
                        / "fr.pmu.poker.macos"
                        / "Data"
                        / "Library"
                        / "Application Support"
                        / "PMU PLAY"
                    ),
                    str(
                        Path(containers_path)
                        / "fr.pmu.poker.macos"
                        / "Data"
                        / "Library"
                        / "Application Support"
                        / "PMU Online Poker"
                    ),
                )
                if pmu_container:
                    base_path = pmu_container
            elif skin == "Bwin.fr Poker":
                # Bwin.fr Poker on macOS uses a sandboxed container
                bwin_container = self._check_path_exists(
                    str(
                        Path(containers_path)
                        / "com.entainpt.bwinpokerfr.app"
                        / "Data"
                        / "Library"
                        / "Application Support"
                        / "Bwin.fr Online Poker"
                    ),
                    str(
                        Path(containers_path)
                        / "com.entainpt.bwinpokerfr.app"
                        / "Data"
                        / "Library"
                        / "Application Support"
                        / "Bwin.fr PLAY"
                    ),
                )
                if bwin_container:
                    base_path = bwin_container
            elif skin == "PartyPoker.fr":
                # PartyPoker.fr on macOS uses a sandboxed container
                party_container = self._check_path_exists(
                    str(
                        Path(containers_path)
                        / "com.entainpt.partypokerfr.app"
                        / "Data"
                        / "Library"
                        / "Application Support"
                        / "PartyPoker.fr Online Poker"
                    ),
                    str(
                        Path(containers_path)
                        / "com.entainpt.partypokerfr.app"
                        / "Data"
                        / "Library"
                        / "Application Support"
                        / "PartyPoker.fr PLAY"
                    ),
                )
                if party_container:
                    base_path = party_container
            elif skin in MAC_IPOKER_SUPPORT_DIRS:
                base_path = self._mac_container_candidate(skin, containers_path, paths)
            elif skin in ["FDJ Poker", "En ligne", "Parions Sport en ligne"]:
                # FDJ/En ligne on macOS uses a sandboxed container
                fdj_container = str(
                    Path(containers_path)
                    / "fr.fdj.poker.macos"
                    / "Data"
                    / "Library"
                    / "Application Support"
                    / "En Ligne",
                )
                if Path(fdj_container).exists():
                    base_path = fdj_container
            else:
                # For other skins, check standard locations
                base_path = self._check_path_exists(
                    str(Path(paths["app_support"]) / skin / "data"),
                    str(Path(paths["documents"]) / skin / "data"),
                    # Some iPoker clients on macOS might use different structures
                    str(Path(paths["app_support"]) / skin),
                    str(Path(paths["documents"]) / skin),
                )

        if base_path and Path(base_path).exists():
            try:
                # Look for player folders (can be numeric or alphanumeric)
                for item in os.listdir(base_path):
                    # Skip common non-player folders
                    if item in IPOKER_NON_PLAYER_FOLDERS:
                        continue
                    result = self._player_folder_result(skin, Path(base_path) / item)
                    if result:
                        return self._found(skin, base_path, result)
            except PermissionError:
                # Not a fault of fpdb: on macOS 14+ another app's sandbox
                # container can be stat'ed but not listed until the user lets
                # the app running fpdb "access data from other apps". Say what
                # to do instead of dumping a traceback.
                self.protected_skins[skin] = base_path
                result = self._probe_known_heroes(skin, base_path)
                if result:
                    return self._found(skin, base_path, result)
                log.warning(
                    "Cannot read the %s folder %s: permission denied. On macOS, allow the app that "
                    "launches fpdb (your terminal, or fpdb itself) in System Settings > Privacy & "
                    "Security > Full Disk Access, then detect the sites again.",
                    skin,
                    base_path,
                )
            except OSError:
                log.exception("Error detecting iPoker (%s)", skin)

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _windows_pattern_candidates(self, skin: str, paths: dict[str, str]) -> list[str]:
        """Data directories of ``skin`` found by name pattern and in the registry.

        For a skin whose client folder is not known exactly: any folder of
        %LOCALAPPDATA% or %APPDATA% matching its patterns, then the install
        folders the Windows registry records for it.
        """
        patterns = IPOKER_CLIENT_NAME_PATTERNS.get(skin)
        if not patterns:
            return []
        candidates: list[str] = []
        for root in (paths["local_appdata"], paths["appdata"]):
            candidates.extend(str(folder / "data") for folder in matching_subfolders(root, patterns))
        for location in windows_registry_install_dirs(patterns):
            install = Path(location)
            candidates.append(str(install / "data"))
            candidates.extend(
                str(install / folder / "data") for folder in (skin, *WINDOWS_IPOKER_DATA_DIR_ALIASES.get(skin, ()))
            )
        return routed_to(skin, candidates)

    def _mac_container_candidate(self, skin: str, containers_path: str, paths: dict[str, str]) -> str | None:
        """The data folder of ``skin`` in its macOS sandbox container, else in Application Support."""
        patterns = IPOKER_CLIENT_NAME_PATTERNS.get(skin, ())
        support_dirs = MAC_IPOKER_SUPPORT_DIRS.get(skin, ())
        containers = matching_subfolders(containers_path, (*patterns, *MAC_IPOKER_CONTAINER_HINTS.get(skin, ())))
        candidates: list[str] = []
        for container in containers:
            support = container / "Data" / "Library" / "Application Support"
            candidates.extend(str(support / name) for name in support_dirs)
            # macOS 14+ often refuses to list another app's container: then
            # only the names above can be checked.
            candidates.extend(str(folder) for folder in matching_subfolders(support, patterns))
        for name in (skin, *support_dirs):
            candidates.append(str(Path(paths["app_support"]) / name / "data"))
            candidates.append(str(Path(paths["app_support"]) / name))
        return self._check_path_exists(*routed_to(skin, candidates))

    def _found(self, skin: str, base_path: str, result: dict[str, Any]) -> dict[str, Any]:
        """Return a detected hero folder, recording ``skin`` as protected if its hands cannot be listed."""
        if result.get("listing_denied"):
            self.protected_skins[skin] = base_path
            log.warning(
                "Found the %s hands of %s in %s, but macOS does not let fpdb list that folder, so "
                "it cannot import them yet: allow the app that launches fpdb (your terminal, or "
                "fpdb itself) in System Settings > Privacy & Security > Full Disk Access.",
                skin,
                result["heroname"],
                result["hhpath"],
            )
        return result

    def _player_folder_result(self, skin: str, folder: Path) -> dict[str, Any] | None:
        """Describe ``folder`` as the hero folder of ``skin``, or None if it is not one.

        The result says ``listing_denied`` when its Tables folder exists but
        cannot be listed: the importer lists it too, so it will not read those
        hands until access is given.
        """
        if not folder.is_dir():
            return None
        hhpath = folder / "History" / "Data" / "Tables"
        tspath = folder / "History" / "Data" / "Tournaments"
        # Detected even if Tables folder doesn't exist yet
        # but that the History/Data structure exists
        if not hhpath.parent.exists():
            return None
        result = {
            "detected": True,
            "hhpath": str(hhpath),
            "heroname": folder.name,
            "tspath": str(tspath) if tspath.exists() else "",
            "skin": skin,
            "has_hands": False,
        }
        try:
            result["has_hands"] = len(os.listdir(hhpath)) > 0
        except PermissionError:
            # A folder macOS lets fpdb stat but not list.
            result["listing_denied"] = True
        except OSError:
            pass  # Not created yet: the client makes it with the first hand.
        return result

    def _probe_known_heroes(self, skin: str, base_path: str) -> dict[str, Any] | None:
        """Find the hero folder of ``skin`` by name when ``base_path`` cannot be listed.

        macOS lets fpdb stat a path inside another app's sandbox container
        (Bwin.fr, PMU...) even when it refuses to list it, so a hero folder
        cannot be discovered there, only checked. Try the screen names fpdb
        already knows.
        """
        for name in self._known_hero_names(skin):
            result = self._player_folder_result(skin, Path(base_path) / name)
            if result:
                return result
        return None

    def _known_hero_names(self, skin: str) -> list[str]:
        """Screen names to try for ``skin``: the given ones, then this skin's aliases, then every site's."""
        sites = getattr(self.config, "supported_sites", None)
        sites = sites if isinstance(sites, dict) else {}
        names = [*self.hero_names, *getattr(sites.get(skin), "hero_aliases", ())]
        for site in sites.values():
            names.extend(getattr(site, "hero_aliases", ()))
        # A name is joined to a path: keep only those that stay one folder deep.
        return [name for name in dict.fromkeys(names) if name and name not in {".", ".."} and Path(name).name == name]

    def _detect_pokerclient(self) -> dict[str, Any]:  # noqa: C901
        """Detect iPoker skins in PokerClient folder structure."""
        pokerclient_path = None

        if self.platform == "Windows":
            paths = get_windows_paths()
            pokerclient_path = str(Path(paths["local_appdata"]) / "PokerClient")
        elif self.platform == "Linux":
            paths = get_linux_paths()
            # Check Wine paths
            wine_users_path = Path(paths["wine_users"])
            wine_paths = [str(p) for p in wine_users_path.glob("*/AppData/Local/PokerClient")]
            if wine_paths:
                pokerclient_path = wine_paths[0]
        elif self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            pokerclient_path = self._check_path_exists(
                str(Path(paths["app_support"]) / "PokerClient"),
                str(Path(paths["documents"]) / "PokerClient"),
            )

        if not pokerclient_path or not Path(pokerclient_path).exists():
            return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

        try:
            # Map of PokerClient subfolder names to skin names
            skin_mapping = {
                "pmupoker": "PMU Poker",
                "pmu": "PMU Poker",
                "bwin.fr": "Bwin.fr Poker",
                "bwinfr": "Bwin.fr Poker",
                "partypoker.fr": "PartyPoker.fr",
                "partypokerfr": "PartyPoker.fr",
                "fdjpoker": "FDJ Poker",
                "fdj": "FDJ Poker",
                "betclicpokerfr": "Betclic Poker",
                "betclicpoker": "Betclic Poker",
                "betclic": "Betclic Poker",
                "betfairpoker": "Betfair Poker",
                "betfair": "Betfair Poker",
                "nordicbet.com": "NordicBet Poker",
                "nordicbet": "NordicBet Poker",
                "betsson.com": "Betsson Poker",
                "betsson": "Betsson Poker",
                "redstar": "Red Star Poker",
                "redstarpoker": "Red Star Poker",
                "williamhill": "William Hill Poker",
                "williamhillpoker": "William Hill Poker",
                "paddypower": "Paddy Power Poker",
                "paddypowerpoker": "Paddy Power Poker",
                "coral": "Coral Poker",
                "coralpoker": "Coral Poker",
                "ladbrokes": "Ladbrokes Poker",
                "ladbrokespoker": "Ladbrokes Poker",
                "skypoker": "Sky Poker",
                "sky": "Sky Poker",
                "titan": "Titan Poker",
                "titanpoker": "Titan Poker",
                "winner": "Winner Poker",
                "winnerpoker": "Winner Poker",
                "mansion": "Mansion Poker",
                "mansionpoker": "Mansion Poker",
                "genting": "Genting Poker",
                "gentingpoker": "Genting Poker",
                "bet365.fr": "Bet365.fr Poker",
                "bet365fr": "Bet365.fr Poker",
                "bet365": "Bet365 Poker",
                "bet365poker": "Bet365 Poker",
                "unibet": "Unibet Poker",
                "unibetpoker": "Unibet Poker",
                "betsafe": "Betsafe Poker",
                "betsafepoker": "Betsafe Poker",
                "netbet": "NetBet Poker",
                "netbetpoker": "NetBet Poker",
                "poker770": "Poker770",
                "championpoker": "ChampionPoker",
            }

            # Check each skin folder
            for folder_name, skin_name in skin_mapping.items():
                skin_path = str(Path(pokerclient_path) / folder_name / "data")
                if Path(skin_path).exists():
                    # Look for player folders
                    for item in os.listdir(skin_path):
                        item_path = str(Path(skin_path) / item)
                        # Skip common non-player folders
                        if item in ["cache", "logs", "plugins", "qml", "missions"]:
                            continue

                        if Path(item_path).is_dir():
                            # Check for History/Data structure
                            hhpath = str(Path(item_path) / "History" / "Data" / "Tables")
                            tspath = str(Path(item_path) / "History" / "Data" / "Tournaments")

                            if Path(hhpath).exists():
                                return {
                                    "detected": True,
                                    "hhpath": hhpath,
                                    "heroname": item,
                                    "tspath": tspath if Path(tspath).exists() else "",
                                    "skin": skin_name,
                                }
        except (OSError, PermissionError):
            log.exception("Error detecting iPoker in PokerClient folder")

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}


class ACRDetector(SiteDetector):
    """Americas Cardroom (ACR) and WPN network detector."""

    def detect(self) -> dict[str, Any]:
        """Detect ACR/WPN installations."""
        wpn_skins = [
            "Americas Cardroom",
            "ACR Poker",
            "WinningPoker",
            "BlackChipPoker",
            "TruePoker",
            "Ya Poker",
        ]

        for skin in wpn_skins:
            result = self._detect_skin(skin)
            if result["detected"]:
                return result

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _detect_skin(self, skin: str) -> dict[str, Any]:
        """Detect a specific WPN skin."""
        hhpath = None
        tspath = None

        if self.platform == "Windows":
            # ACR typically installs to C:\ACR Poker\ or similar
            hhpath = self._check_path_exists(
                f"C:\\{skin}\\handHistory",
                "C:\\ACR Poker\\handHistory",
                f"C:\\Program Files\\{skin}\\handHistory",
                f"C:\\Program Files (x86)\\{skin}\\handHistory",
            )
            tspath = self._check_path_exists(
                f"C:\\{skin}\\TournamentSummary",
                "C:\\ACR Poker\\TournamentSummary",
                f"C:\\Program Files\\{skin}\\TournamentSummary",
                f"C:\\Program Files (x86)\\{skin}\\TournamentSummary",
            )

        elif self.platform == "Linux":
            paths = get_linux_paths()
            hhpath = self._check_path_exists(
                str(Path(paths["wine_drive_c"]) / skin / "handHistory"),
                str(Path(paths["wine_drive_c"]) / "ACR Poker" / "handHistory"),
                str(Path(paths["wine_program_files"]) / skin / "handHistory"),
                str(Path(paths["wine_program_files_x86"]) / skin / "handHistory"),
            )
            tspath = self._check_path_exists(
                str(Path(paths["wine_drive_c"]) / skin / "TournamentSummary"),
                str(Path(paths["wine_drive_c"]) / "ACR Poker" / "TournamentSummary"),
                str(Path(paths["wine_program_files"]) / skin / "TournamentSummary"),
                str(Path(paths["wine_program_files_x86"]) / skin / "TournamentSummary"),
            )

        elif self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            hhpath = self._check_path_exists(
                str(Path(paths["app_support"]) / skin / "handHistory"),
                str(Path(paths["app_support"]) / "ACR Poker" / "handHistory"),
            )
            tspath = self._check_path_exists(
                str(Path(paths["app_support"]) / skin / "TournamentSummary"),
                str(Path(paths["app_support"]) / "ACR Poker" / "TournamentSummary"),
            )

        if hhpath:
            heroes = self._find_heroes_in_path(hhpath)
            if heroes:
                hero = heroes[0]
                final_hhpath = str(Path(hhpath) / hero)
                final_tspath = str(Path(tspath) / hero) if tspath else ""

                return {
                    "detected": True,
                    "hhpath": final_hhpath,
                    "heroname": hero,
                    "tspath": final_tspath,
                    "skin": skin,
                }

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}


class SealsWithClubsDetector(SiteDetector):
    """SealsWithClubs (SwC) detector."""

    def detect(self) -> dict[str, Any]:  # noqa: C901
        """Detect SealsWithClubs installation."""
        hhpath = None

        if self.platform == "Windows":
            paths = get_windows_paths()
            hhpath = self._check_path_exists(
                str(Path(paths["userprofile"]) / "Documents" / "SwC Poker" / "Hand History"),
                str(Path(paths["userprofile"]) / "Documents" / "SealsWithClubs" / "Hand History"),
                "C:\\Program Files\\SealsWithClubs\\handhistories",
            )

        elif self.platform == "Linux":
            paths = get_linux_paths()
            wine_users_path = Path(paths["wine_users"])
            wine_paths = [str(p) for p in wine_users_path.glob("*/Documents/SwC Poker/Hand History")]
            if wine_paths:
                hhpath = wine_paths[0]
            else:
                hhpath = self._check_path_exists(
                    str(Path(paths["wine_program_files"]) / "SealsWithClubs" / "handhistories"),
                )

        elif self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            hhpath = self._check_path_exists(
                str(Path(paths["documents"]) / "SwC Poker" / "Hand History"),
                str(Path(paths["documents"]) / "SealsWithClubs" / "Hand History"),
                str(Path(paths["app_support"]) / "SealsWithClubs" / "Hand History"),
            )

        if hhpath and Path(hhpath).exists():
            # Check for hero folders first
            heroes = self._find_heroes_in_path(hhpath)
            if heroes:
                hero = heroes[0]  # Take first hero found
                hero_path = str(Path(hhpath) / hero)
                # Check if there are any .txt files in the hero folder
                try:
                    files = os.listdir(hero_path)
                    txt_files = [f for f in files if f.endswith(".txt")]
                    if txt_files:
                        return {
                            "detected": True,
                            "hhpath": hero_path,
                            "heroname": hero,
                            "tspath": "",  # SwC doesn't use separate tournament summaries
                        }
                except (OSError, PermissionError):
                    log.exception("Error detecting SealsWithClubs hero folder")

            # If no hero folders, check if there are .txt files directly in hhpath
            try:
                files = os.listdir(hhpath)
                txt_files = [f for f in files if f.endswith(".txt")]
                if txt_files:
                    return {
                        "detected": True,
                        "hhpath": hhpath,
                        "heroname": "Hero",  # SwC uses generic hero name
                        "tspath": "",
                    }
            except (OSError, PermissionError):
                log.exception("Error detecting SealsWithClubs")

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}


class PartyGamingDetector(SiteDetector):
    """PartyGaming/PartyPoker network detector supporting all major skins."""

    def __init__(self, config: Any) -> None:
        """Initialize PartyGaming detector."""
        super().__init__(config)
        self.all_detected_skins: list[dict[str, Any]] = []  # Store all detected skins

    def detect(self) -> dict[str, Any]:
        """Detect PartyGaming installations."""
        partygaming_skins = [
            # PartyPoker main brand
            "PartyPoker",
            "Party Poker",
            # PartyGaming network skins
            "Bwin Poker",
            "Bwin.it Poker",
            "Bwin.es Poker",
            "Bwin.de Poker",
            # European skins
            "PartyPoker.it",
            "PartyPoker.es",
            "PartyPoker.de",
            # Other PartyGaming brands
            "Gamebookers Poker",
            "Empire Poker",
            "Intertops Poker",
            "MultiPoker",
            "PokerRoom",
            # Regional variants
            "PartyPoker NJ",
            "BorgataPoker",
            "Borgata Poker",
            # Legacy skins
            "PartyGaming",
            "Party Gaming",
        ]

        # Detect all PartyPoker skins
        self.all_detected_skins = []

        # First check C:\Programs for specific installations
        programs_result = self._detect_programs_installations()
        if programs_result:
            self.all_detected_skins.extend(programs_result)

        # Then check standard paths for other skins
        for skin in partygaming_skins:
            # Skip if already detected in C:\Programs
            if any(s["skin"] == skin for s in self.all_detected_skins):
                continue

            result = self._detect_skin(skin)
            if result["detected"]:
                self.all_detected_skins.append(result)

        # Return the first detected skin for backward compatibility
        if self.all_detected_skins:
            return self.all_detected_skins[0]

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def get_all_detected_skins(self) -> list[dict[str, Any]]:
        """Get all detected PartyPoker skins."""
        return self.all_detected_skins

    def _detect_skin(self, skin: str) -> dict[str, Any]:
        """Detect a specific PartyGaming skin."""
        hhpath = None
        tspath = None

        if self.platform == "Windows":
            paths = get_windows_paths()
            # PartyPoker typically installs to Program Files
            hhpath = self._check_path_exists(
                str(Path(paths["local_appdata"]) / skin / "HandHistory"),
                str(Path(paths["appdata"]) / skin / "HandHistory"),
                str(Path(paths["program_files"]) / skin / "HandHistory"),
                str(Path(paths["program_files_x86"]) / skin / "HandHistory"),
                # Alternative paths for PartyPoker
                str(Path(paths["userprofile"]) / "Documents" / skin / "HandHistory"),
                str(Path(paths["userprofile"]) / "My Documents" / skin / "HandHistory"),
                # Legacy paths
                f"C:\\{skin}\\HandHistory",
                "C:\\PartyGaming\\PartyPoker\\HandHistory",
                "C:\\Program Files\\PartyGaming\\PartyPoker\\HandHistory",
                "C:\\Program Files (x86)\\PartyGaming\\PartyPoker\\HandHistory",
                # C:\Programs paths (custom installation) - removed to avoid false positives
            )
            tspath = self._check_path_exists(
                str(Path(paths["local_appdata"]) / skin / "TournSummary"),
                str(Path(paths["appdata"]) / skin / "TournSummary"),
                str(Path(paths["program_files"]) / skin / "TournSummary"),
                str(Path(paths["program_files_x86"]) / skin / "TournSummary"),
                str(Path(paths["userprofile"]) / "Documents" / skin / "TournSummary"),
                str(Path(paths["userprofile"]) / "My Documents" / skin / "TournSummary"),
                f"C:\\{skin}\\TournSummary",
                "C:\\PartyGaming\\PartyPoker\\TournSummary",
                "C:\\Program Files\\PartyGaming\\PartyPoker\\TournSummary",
                "C:\\Program Files (x86)\\PartyGaming\\PartyPoker\\TournSummary",
                # C:\Programs paths - removed to avoid false positives
            )

        elif self.platform == "Linux":
            paths = get_linux_paths()
            # Wine installation paths
            wine_users_path = Path(paths["wine_users"])
            wine_docs_paths = [str(p) for p in wine_users_path.glob(f"*/Documents/{skin}/HandHistory")]

            hhpath = self._check_path_exists(
                str(Path(paths["wine_program_files"]) / skin / "HandHistory"),
                str(Path(paths["wine_program_files_x86"]) / skin / "HandHistory"),
                str(Path(paths["wine_drive_c"]) / skin / "HandHistory"),
                str(Path(paths["wine_program_files"]) / "PartyGaming" / "PartyPoker" / "HandHistory"),
                str(Path(paths["wine_program_files_x86"]) / "PartyGaming" / "PartyPoker" / "HandHistory"),
                *wine_docs_paths[:1],
            )

            wine_docs_ts_paths = [str(p) for p in wine_users_path.glob(f"*/Documents/{skin}/TournSummary")]

            tspath = self._check_path_exists(
                str(Path(paths["wine_program_files"]) / skin / "TournSummary"),
                str(Path(paths["wine_program_files_x86"]) / skin / "TournSummary"),
                str(Path(paths["wine_drive_c"]) / skin / "TournSummary"),
                str(Path(paths["wine_program_files"]) / "PartyGaming" / "PartyPoker" / "TournSummary"),
                str(Path(paths["wine_program_files_x86"]) / "PartyGaming" / "PartyPoker" / "TournSummary"),
                *wine_docs_ts_paths[:1],
            )

        elif self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            hhpath = self._check_path_exists(
                str(Path(paths["app_support"]) / skin / "HandHistory"),
                str(Path(paths["documents"]) / skin / "HandHistory"),
                str(Path(paths["app_support"]) / "PartyGaming" / "PartyPoker" / "HandHistory"),
                str(Path(paths["documents"]) / "PartyGaming" / "PartyPoker" / "HandHistory"),
            )
            tspath = self._check_path_exists(
                str(Path(paths["app_support"]) / skin / "TournSummary"),
                str(Path(paths["documents"]) / skin / "TournSummary"),
                str(Path(paths["app_support"]) / "PartyGaming" / "PartyPoker" / "TournSummary"),
                str(Path(paths["documents"]) / "PartyGaming" / "PartyPoker" / "TournSummary"),
            )

        if hhpath and Path(hhpath).exists():
            # Check if hhpath contains hero folders or hand history files directly
            try:
                items = os.listdir(hhpath)
                # Check if there are .txt files (hand histories) directly in the folder
                txt_files = [f for f in items if f.endswith((".txt", ".xml"))]
                if txt_files:
                    # Hand histories are directly in this folder
                    return {
                        "detected": True,
                        "hhpath": hhpath,
                        "heroname": "Hero",  # Generic hero name
                        "tspath": tspath if tspath and Path(tspath).exists() else "",
                        "skin": skin,
                    }
                # Look for hero folders
                heroes = self._find_heroes_in_path(hhpath)
                if heroes:
                    hero = heroes[0]  # Take first hero found
                    final_hhpath = str(Path(hhpath) / hero)
                    final_tspath = str(Path(tspath) / hero) if tspath else ""

                    return {
                        "detected": True,
                        "hhpath": final_hhpath,
                        "heroname": hero,
                        "tspath": final_tspath,
                        "skin": skin,
                    }
            except (OSError, PermissionError):
                log.exception("Error accessing PartyPoker path %s", hhpath)

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _detect_programs_installations(self) -> list[dict[str, Any]]:
        r"""Detect PartyPoker installations in C:\\Programs."""
        if self.platform != "Windows":
            return []

        detected = []
        programs_path = "C:\\Programs"

        if not Path(programs_path).exists():
            return []

        # Mapping of folder names to actual skin names
        folder_mapping = {
            "bwincom": {"subfolder": "bwincomPoker", "skin": "bwin Poker"},
            "PartyGaming": {"subfolder": "PartyPoker", "skin": "PartyPoker"},
            "PMU": {"subfolder": "PMUPoker", "skin": "PMU Poker (PartyPoker)"},
        }

        for folder, info in folder_mapping.items():
            base_path = str(Path(programs_path) / folder / info["subfolder"])
            if Path(base_path).exists():
                hhpath = str(Path(base_path) / "HandHistory")
                tspath = str(Path(base_path) / "TournSummary")

                if Path(hhpath).exists():
                    # Check if hhpath contains hero folders or hand history files directly
                    try:
                        items = os.listdir(hhpath)
                        # Filter out XMLHandHistory
                        items = [item for item in items if item != "XMLHandHistory"]

                        # Check if there are .txt files directly
                        txt_files = [
                            f for f in items if f.endswith((".txt", ".xml")) and Path(hhpath).joinpath(f).is_file()
                        ]
                        if txt_files:
                            # Hand histories are directly in this folder
                            detected.append(
                                {
                                    "detected": True,
                                    "hhpath": hhpath,
                                    "heroname": "Hero",
                                    "tspath": tspath if Path(tspath).exists() else "",
                                    "skin": info["skin"],
                                },
                            )
                        else:
                            # Look for hero folders
                            heroes = [item for item in items if Path(hhpath).joinpath(item).is_dir()]
                            if heroes:
                                hero = heroes[0]  # Take first hero
                                final_hhpath = str(Path(hhpath) / hero)
                                final_tspath = str(Path(tspath) / hero) if Path(tspath).exists() else ""

                                detected.append(
                                    {
                                        "detected": True,
                                        "hhpath": final_hhpath,
                                        "heroname": hero,
                                        "tspath": final_tspath,
                                        "skin": info["skin"],
                                    },
                                )
                    except (OSError, PermissionError):
                        log.exception("Error accessing %s", hhpath)

        return detected


class UnibetDetector(SiteDetector):
    """The current Unibet client (2026, Relax Gaming), not the historical iPoker skin "Unibet Poker".

    With "Store hand history locally" turned on, the client writes one file per
    table or tournament ("H<date> T<table or tournament> ....txt") and the
    tournament summaries ("TS<date> T<tournament> ....txt") to
    ``Documents/Unibet Poker/History/Exports/Automatic``, on Windows and macOS
    alike. Hands requested from the client's History tab land in the
    ``Manual`` folder beside it, which auto-import must not watch: they repeat
    hands the Automatic folder already holds.

    The hero is the one player whose name carries the account token,
    ``name[Unibet_<hex>]``, so the newest files name them.
    """

    AUTOMATIC = ("Unibet Poker", "History", "Exports", "Automatic")
    RE_HERO = re.compile(r"^Seat\s[0-9]+:\s(?P<NAME>[^\s\[]+)\[Unibet_[0-9a-fA-F]+\]", re.MULTILINE)

    def _documents_dirs(self) -> list[Path]:
        """Where the player's Documents folder may be."""
        candidates = [Path.home() / "Documents"]
        if self.platform == "Windows":
            profile = get_windows_paths()["userprofile"]
            if profile:
                # OneDrive commonly redirects Documents on Windows.
                candidates[:0] = [Path(profile) / "Documents", Path(profile) / "OneDrive" / "Documents"]
        return list(dict.fromkeys(candidates))

    def detect(self) -> dict[str, Any]:
        """Find the Automatic export folder and the hero who plays from it."""
        for documents in self._documents_dirs():
            folder = documents.joinpath(*self.AUTOMATIC)
            try:
                if not folder.is_dir():
                    continue
            except OSError as e:
                log.debug("Cannot access %s: %s", folder, e)
                continue
            log.info("Found Unibet hand histories at %s", folder)
            return {"detected": True, "hhpath": str(folder), "heroname": self._hero(folder), "tspath": str(folder)}
        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _hero(self, folder: Path) -> str:
        """The hero named in the newest hand-history files, or "" when none says."""
        return self._hero_in_newest(self._text_files(folder), self.RE_HERO)


class BetclicDetector(SiteDetector):
    """The 2025+ in-house Betclic client, not the historical iPoker skin "Betclic Poker".

    Since its in-house software launched (December 2024), the client no longer
    saves hands to a fixed local folder: exports are requested from the site
    and land as ``<account id>_ExportHH_<date>.txt`` in whatever folder the
    browser downloads to (or wherever the player moves them). The detector
    therefore scans the usual download/document folders, plus the client's
    own data folders, for ``*_ExportHH_*.txt`` files whose first lines are a
    Betclic ``*** HEADER ***`` block.

    The hero is the one player whose seat carries the ``Hero`` tag, so the
    newest export files name them.
    """

    EXPORT_GLOB = "*_ExportHH_*.txt"
    RE_EXPORT_HEAD = re.compile(r"^\*\*\* HEADER \*\*\*\nSite: Betclic", re.MULTILINE)
    RE_HERO = re.compile(r"^Seat [0-9]+: (?P<NAME>.+) \([^)]*\) \[[^\]]*\bHero\b\]", re.MULTILINE)

    def _candidate_dirs(self) -> list[Path]:
        candidates: list[Path] = []
        home = Path.home()
        if self.platform == "Windows":
            paths = get_windows_paths()
            profile = Path(paths["userprofile"]) if paths["userprofile"] else home
            # OneDrive commonly redirects Documents and Downloads on Windows.
            candidates += [
                profile / "Downloads",
                profile / "Documents",
                profile / "OneDrive" / "Downloads",
                profile / "OneDrive" / "Documents",
            ]
            for root in (paths["local_appdata"], paths["appdata"]):
                if root:
                    candidates += list(Path(root).glob("Betclic*/HandHistory"))
                    candidates += list(Path(root).glob("Betclic*/History"))
        elif self.platform == "Darwin":
            paths = get_mac_paths()
            candidates += [
                home / "Downloads",
                Path(paths["documents"]),
                home / "Downloads" / "Betclic",
                Path(paths["app_support"]) / "Betclic Poker" / "HandHistory",
            ]
            containers = home / "Library" / "Containers"
            if containers.is_dir():
                candidates += list(containers.glob("*betclic*/Data/Documents"))
                candidates += list(containers.glob("*betclic*/Data/Downloads"))
        else:
            candidates += [home / "Downloads", home / "Documents"]
            share = home / ".local" / "share"
            if share.is_dir():
                candidates += list(share.glob("*betclic*/HandHistory"))
        return list(dict.fromkeys(candidates))

    def _export_files(self, folder: Path) -> list[Path]:
        try:
            files = [p for p in folder.glob(self.EXPORT_GLOB) if p.is_file()]
        except OSError as e:
            log.debug("Cannot list %s: %s", folder, e)
            return []
        confirmed = []
        for path in files:
            try:
                with path.open("rb") as handle:
                    # Windows exports carry CRLF; normalise before matching the
                    # header, as the hand-history converter does when reading.
                    head = handle.read(256).decode("utf-8", errors="replace").replace("\r\n", "\n")
            except OSError as e:
                log.debug("Cannot read %s: %s", path, e)
                continue
            if self.RE_EXPORT_HEAD.search(head):
                confirmed.append(path)
        return confirmed

    def detect(self) -> dict[str, Any]:
        """Find a folder holding Betclic ``*** HEADER ***`` exports, and the hero."""
        for folder in self._candidate_dirs():
            try:
                if not folder.is_dir():
                    continue
            except OSError as e:
                log.debug("Cannot access %s: %s", folder, e)
                continue
            files = self._export_files(folder)
            if not files:
                continue
            log.info("Found Betclic hand-history exports at %s", folder)
            return {"detected": True, "hhpath": str(folder), "heroname": self._hero(files), "tspath": str(folder)}
        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _hero(self, files: list[Path]) -> str:
        """The hero named in the newest export files, or "" when none says."""
        return self._hero_in_newest(files, self.RE_HERO)


class CPNDetector(SiteDetector):
    """CPN/Everygame network detector (anciennement Cake Poker Network)."""

    def detect(self) -> dict[str, Any]:
        """Detect CPN/Everygame installations."""
        cpn_skins = [
            # Network
            "Everygame Poker",
            "Everygame",
            # old Cake
            "Cake Poker",
            "Cake",
            # Skins netork CPN/Everygame
            "Juicy Stakes",
            "Juicy Stakes Poker",
            "JuicyStakes",
            # Skins EU
            "RedStar Poker",
            "Red Star Poker",
            "RedStar",
            # Skins US
            "Sportsbetting.ag Poker",
            "Sportsbetting Poker",
            "SportsBetting.ag",
            # other
            "BetOnline Poker",
            "BetOnline.ag",
            "Tiger Gaming",
            "TigerGaming",
            # Skins old
            "Doyles Room",
            "DoylesRoom",
            "Poker4Ever",
            "Poker 4 Ever",
            # Skins locals
            "PlayersOnly",
            "Players Only",
            "SunPoker",
            "Sun Poker",
            # Variants
            "CPN",
            "Cake Poker Network",
        ]

        for skin in cpn_skins:
            result = self._detect_skin(skin)
            if result["detected"]:
                return result

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def _detect_skin(self, skin: str) -> dict[str, Any]:
        """Detect a specific CPN/Everygame skin."""
        hhpath = None
        tspath = None

        if self.platform == "Windows":
            paths = get_windows_paths()
            # CPN/Everygame typically installs to Program Files or AppData
            hhpath = self._check_path_exists(
                str(Path(paths["local_appdata"]) / skin / "HandHistory"),
                str(Path(paths["appdata"]) / skin / "HandHistory"),
                str(Path(paths["program_files"]) / skin / "HandHistory"),
                str(Path(paths["program_files_x86"]) / skin / "HandHistory"),
                # Alternative paths for Everygame/Cake
                str(Path(paths["userprofile"]) / "Documents" / skin / "HandHistory"),
                str(Path(paths["userprofile"]) / "My Documents" / skin / "HandHistory"),
                # Legacy Cake paths
                f"C:\\{skin}\\HandHistory",
                "C:\\Cake Poker\\HandHistory",
                "C:\\Everygame Poker\\HandHistory",
                "C:\\Program Files\\Cake Poker\\HandHistory",
                "C:\\Program Files (x86)\\Cake Poker\\HandHistory",
                "C:\\Program Files\\Everygame Poker\\HandHistory",
                "C:\\Program Files (x86)\\Everygame Poker\\HandHistory",
            )
            tspath = self._check_path_exists(
                str(Path(paths["local_appdata"]) / skin / "TournSummary"),
                str(Path(paths["appdata"]) / skin / "TournSummary"),
                str(Path(paths["program_files"]) / skin / "TournSummary"),
                str(Path(paths["program_files_x86"]) / skin / "TournSummary"),
                str(Path(paths["userprofile"]) / "Documents" / skin / "TournSummary"),
                str(Path(paths["userprofile"]) / "My Documents" / skin / "TournSummary"),
                f"C:\\{skin}\\TournSummary",
                "C:\\Cake Poker\\TournSummary",
                "C:\\Everygame Poker\\TournSummary",
                "C:\\Program Files\\Cake Poker\\TournSummary",
                "C:\\Program Files (x86)\\Cake Poker\\TournSummary",
                "C:\\Program Files\\Everygame Poker\\TournSummary",
                "C:\\Program Files (x86)\\Everygame Poker\\TournSummary",
            )

        elif self.platform == "Linux":
            paths = get_linux_paths()
            # Wine installation paths
            hhpath = self._check_path_exists(
                str(Path(paths["wine_program_files"]) / skin / "HandHistory"),
                str(Path(paths["wine_program_files_x86"]) / skin / "HandHistory"),
                str(Path(paths["wine_drive_c"]) / skin / "HandHistory"),
                str(Path(paths["wine_program_files"]) / "Cake Poker" / "HandHistory"),
                str(Path(paths["wine_program_files_x86"]) / "Cake Poker" / "HandHistory"),
                str(Path(paths["wine_program_files"]) / "Everygame Poker" / "HandHistory"),
                str(Path(paths["wine_program_files_x86"]) / "Everygame Poker" / "HandHistory"),
            )
            tspath = self._check_path_exists(
                str(Path(paths["wine_program_files"]) / skin / "TournSummary"),
                str(Path(paths["wine_program_files_x86"]) / skin / "TournSummary"),
                str(Path(paths["wine_drive_c"]) / skin / "TournSummary"),
                str(Path(paths["wine_program_files"]) / "Cake Poker" / "TournSummary"),
                str(Path(paths["wine_program_files_x86"]) / "Cake Poker" / "TournSummary"),
                str(Path(paths["wine_program_files"]) / "Everygame Poker" / "TournSummary"),
                str(Path(paths["wine_program_files_x86"]) / "Everygame Poker" / "TournSummary"),
            )

        elif self.platform == "Darwin":  # macOS
            paths = get_mac_paths()
            hhpath = self._check_path_exists(
                str(Path(paths["app_support"]) / skin / "HandHistory"),
                str(Path(paths["documents"]) / skin / "HandHistory"),
                str(Path(paths["app_support"]) / "Cake Poker" / "HandHistory"),
                str(Path(paths["documents"]) / "Cake Poker" / "HandHistory"),
                str(Path(paths["app_support"]) / "Everygame Poker" / "HandHistory"),
                str(Path(paths["documents"]) / "Everygame Poker" / "HandHistory"),
            )
            tspath = self._check_path_exists(
                str(Path(paths["app_support"]) / skin / "TournSummary"),
                str(Path(paths["documents"]) / skin / "TournSummary"),
                str(Path(paths["app_support"]) / "Cake Poker" / "TournSummary"),
                str(Path(paths["documents"]) / "Cake Poker" / "TournSummary"),
                str(Path(paths["app_support"]) / "Everygame Poker" / "TournSummary"),
                str(Path(paths["documents"]) / "Everygame Poker" / "TournSummary"),
            )

        if hhpath:
            heroes = self._find_heroes_in_path(hhpath)
            if heroes:
                hero = heroes[0]  # Take first hero found
                final_hhpath = str(Path(hhpath) / hero)
                final_tspath = str(Path(tspath) / hero) if tspath else ""

                return {
                    "detected": True,
                    "hhpath": final_hhpath,
                    "heroname": hero,
                    "tspath": final_tspath,
                    "skin": skin,
                }

        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}


# Networks this module knows how to look for, in priority order. Kept at module
# level so callers that only need the list -- "does this site offer auto-detect?"
# -- can read it without building a DetectInstalledSites, whose constructor
# parses the configuration and sweeps the filesystem for every network.
SUPPORTED_SITES = (
    "PokerStars",
    "Winamax",
    "iPoker",
    "ACR",
    "SealsWithClubs",
    # Legacy sites (keeping for compatibility)
    "PartyPoker",
    "PartyGaming",
    "Merge",
    "Full Tilt Poker",
    "PacificPoker",
    "Cake",
    "CPN",
    "Everygame",
    "Bovada",
    "GGPoker",
    "Unibet",
    "KingsClub",
    "BetOnline",
    "Betclic",
)


def is_network_detectable(network_name: str) -> bool:
    """Return whether ``network_name`` has an auto-detection implementation."""
    return network_name in SUPPORTED_SITES


class DetectInstalledSites:
    """Main class for detecting installed poker sites."""

    def __init__(self, sitename: str = "All", hero_names: Iterable[str] = (), config=None) -> None:
        """Initialize site detector.

        ``hero_names`` are screen names to try in a folder that can be checked
        but not listed, such as a macOS sandbox container.
        """
        self.config = config if config is not None else Configuration.Config()
        self.sitestatusdict = {}
        self.sitename = sitename
        self.heroname = ""
        self.hhpath = ""
        self.tspath = ""
        self.detected = ""

        # Modern supported sites with priority order
        self.supported_sites = list(SUPPORTED_SITES)

        # Initialize detectors
        self.detectors = {
            "PokerStars": PokerStarsDetector(self.config),
            "Winamax": WinamaxDetector(self.config),
            "iPoker": iPokerDetector(self.config, hero_names),
            "ACR": ACRDetector(self.config),
            "SealsWithClubs": SealsWithClubsDetector(self.config),
            "PartyGaming": PartyGamingDetector(self.config),
            "PartyPoker": PartyGamingDetector(self.config),
            "CPN": CPNDetector(self.config),
            "Cake": CPNDetector(self.config),
            "Everygame": CPNDetector(self.config),
            "Unibet": UnibetDetector(self.config),
            "Betclic": BetclicDetector(self.config),
        }

        # Run detection
        if sitename == "All":
            for site in self.supported_sites:
                self.sitestatusdict[site] = self.detect(site)
        else:
            self.sitestatusdict[sitename] = self.detect(sitename)
            if sitename in self.sitestatusdict:
                result = self.sitestatusdict[sitename]
                self.heroname = result["heroname"]
                self.hhpath = result["hhpath"]
                self.tspath = result["tspath"]
                self.detected = result["detected"]

    def detect(self, site_name: str) -> dict[str, Any]:
        """Detect a specific poker site."""
        if site_name in self.detectors:
            try:
                result = self.detectors[site_name].detect()
                if result["detected"]:
                    log.info("Detected %s: %s at %s", site_name, result["heroname"], result["hhpath"])
            except SITE_DETECTION_ERRORS:
                log.exception("Error detecting %s", site_name)
                return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}
            else:
                if result["detected"]:
                    log.info("Detected %s: %s at %s", site_name, result["heroname"], result["hhpath"])
                return result
        else:
            # Fallback to legacy detection for unsupported sites
            return self._legacy_detect(site_name)

    def _legacy_detect(self, site_name: str) -> dict[str, Any]:
        """Legacy detection method for older sites."""
        # This would contain the old detection logic for sites not yet modernized
        # For now, return not detected
        log.debug("Legacy detection not implemented for %s", site_name)
        return {"detected": False, "hhpath": "", "heroname": "", "tspath": ""}

    def get_detected_sites(self) -> list[str]:
        """Get list of detected sites."""
        return [site for site, status in self.sitestatusdict.items() if status["detected"]]

    def get_site_info(self, site_name: str) -> dict[str, Any] | None:
        """Get detection info for a specific site."""
        return self.sitestatusdict.get(site_name)

    def get_all_pokerstars_variants(self) -> list[dict[str, Any]]:
        """Get all detected PokerStars variants."""
        if "PokerStars" in self.detectors:
            detector = self.detectors["PokerStars"]
            if hasattr(detector, "all_detected_variants"):
                return detector.all_detected_variants
        return []

    def get_all_ipoker_skins(self) -> list[dict[str, Any]]:
        """Get all detected iPoker skins."""
        if "iPoker" in self.detectors:
            detector = self.detectors["iPoker"]
            if hasattr(detector, "all_detected_skins"):
                return detector.all_detected_skins
        return []

    def get_protected_ipoker_skins(self) -> dict[str, str]:
        """Get the iPoker skins whose folder macOS refused to list, with that folder."""
        if "iPoker" in self.detectors:
            return dict(getattr(self.detectors["iPoker"], "protected_skins", {}))
        return {}

    def get_all_partypoker_skins(self) -> list[dict[str, Any]]:
        """Get all detected PartyPoker skins."""
        if "PartyPoker" in self.detectors:
            detector = self.detectors["PartyPoker"]
            if hasattr(detector, "all_detected_skins"):
                return detector.all_detected_skins
        elif "PartyGaming" in self.detectors:
            detector = self.detectors["PartyGaming"]
            if hasattr(detector, "all_detected_skins"):
                return detector.all_detected_skins
        return []

    @property
    def supportedSites(self) -> list[str]:
        """Compatibility property for legacy code that expects supportedSites."""
        return self.supported_sites


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]

    import argparse

    parser = argparse.ArgumentParser(description="FPDB Detect Installed Poker Sites utility")
    parser.add_argument("--list-detected", action="store_true", help="List all detected poker sites")
    parser.add_argument("--show-info", type=str, metavar="SITE", help="Show detailed information for specific site")
    parser.add_argument("--show-paths", action="store_true", help="Show installation paths for detected sites")
    parser.add_argument("--test-detection", action="store_true", help="Test site detection and show results")
    parser.add_argument("--supported-sites", action="store_true", help="List all sites that can be detected")
    parser.add_argument("--interactive", action="store_true", help="Run interactive site detection menu")

    args = parser.parse_args(argv)

    if not any(vars(args).values()):
        parser.print_help()
        return 0

    if args.interactive:
        return run_interactive_menu()

    # Initialize detector
    try:
        detector = DetectInstalledSites()

        if args.supported_sites:
            print("=== Supported Sites ===")
            supported = detector.supported_sites
            for site in supported:
                print(f"- {site}")
            print(f"\nTotal: {len(supported)} sites supported")
            return 0

        if args.test_detection or args.list_detected or args.show_paths:
            print("=== Detecting Installed Sites ===")
            detected_sites = detector.get_detected_sites()

            if detected_sites:
                print(f"Found {len(detected_sites)} installed sites:")
                for site in detected_sites:
                    print(f"✓ {site}")
                    if args.show_paths:
                        info = detector.get_site_info(site)
                        if info:
                            # Try different path keys that might exist
                            path = info.get("path") or info.get("Hhpath") or info.get("hhpath")
                            if path:
                                print(f"  Path: {path}")
                            else:
                                print("  Path: Not available")
                        else:
                            print("  Path: Not available")
            else:
                print("No poker sites detected on this system")

            return 0

        if args.show_info:
            print(f"=== Site Information: {args.show_info} ===")
            detected_sites = detector.get_detected_sites()

            if args.show_info in detected_sites:
                info = detector.get_site_info(args.show_info)
                if info:
                    for key, value in info.items():
                        print(f"{key.title()}: {value}")
                else:
                    print(f"No detailed information available for {args.show_info}")
            else:
                print(f"Site '{args.show_info}' not detected on this system")
                print("Use --list-detected to see available sites")

            return 0

        return 0

    except SITE_DETECTION_ERRORS as e:
        print(f"✗ Error during site detection: {e}")
        return 1


def run_interactive_menu():
    """Interactive site detection menu."""
    try:
        detector = DetectInstalledSites()

        while True:
            print("\n=== Site Detection Interactive Menu ===")
            print("1. Detect all installed sites")
            print("2. Show supported sites")
            print("3. Get site information")
            print("4. Show detection paths")
            print("5. Exit")

            try:
                choice = input("\nEnter your choice (1-5): ").strip()

                if choice == "1":
                    print("\nDetecting installed poker sites...")
                    detected_sites = detector.get_detected_sites()

                    if detected_sites:
                        print(f"\n✓ Found {len(detected_sites)} sites:")
                        for site in detected_sites:
                            print(f"  - {site}")
                    else:
                        print("\nNo poker sites detected")

                elif choice == "2":
                    print(f"\nSupported sites ({len(detector.supported_sites)}):")
                    for site in detector.supported_sites:
                        print(f"  - {site}")

                elif choice == "3":
                    detected_sites = detector.get_detected_sites()
                    if not detected_sites:
                        print("\nNo sites detected. Run detection first.")
                        continue

                    print(f"\nDetected sites: {', '.join(detected_sites)}")
                    site_name = input("Enter site name for details: ").strip()

                    if site_name in detected_sites:
                        info = detector.get_site_info(site_name)
                        if info:
                            print(f"\nInformation for {site_name}:")
                            for key, value in info.items():
                                print(f"  {key.title()}: {value}")
                        else:
                            print(f"No detailed info available for {site_name}")
                    else:
                        print(f"Site '{site_name}' not in detected sites")

                elif choice == "4":
                    print("\nDetection paths and results:")
                    detected_sites = detector.get_detected_sites()

                    for site in detected_sites:
                        info = detector.get_site_info(site)
                        print(f"\n{site}:")
                        if info:
                            path = info.get("path") or info.get("Hhpath") or info.get("hhpath")
                            if path:
                                print(f"  Path: {path}")
                            else:
                                print("  Path: Not available")
                        else:
                            print("  Path: Not available")

                elif choice == "5":
                    print("Exiting...")
                    break

                else:
                    print("Invalid choice. Please enter 1-5.")

            except KeyboardInterrupt:
                print("\nExiting...")
                break

        return 0

    except SITE_DETECTION_ERRORS as e:
        print(f"✗ Error in interactive menu: {e}")
        return 1


if __name__ == "__main__":
    import sys

    sys.exit(main())
