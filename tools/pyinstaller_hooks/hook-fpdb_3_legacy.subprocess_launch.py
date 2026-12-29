"""Include the modules this launcher only reaches by name (``--hud``, ``--run-module``)."""

from PyInstaller import compat

# fpdb.pyw reaches HUD_main.pyw through runpy, so PyInstaller cannot see the
# platform import inside that data file.  The main executable nevertheless has
# to contain this graph: macOS launches the HUD through that same executable to
# preserve one TCC/code-signing identity.
hiddenimports = (
    [
        "fpdb_3_legacy.OSXTables",
        "fpdb.infrastructure.platform.macos",
    ]
    if compat.is_darwin
    else []
)

# The bulk anonymizer starts its worker by name (#1626). Include the
# desktop adapter and client for the installed smoke test and Qt API as well.
# The converter is loaded through the room registry by name.
hiddenimports += ["fpdb_3_legacy.PokerStarsToFpdb"]
hiddenimports += [
    f"fpdb_3_legacy.hh_batch.{name}"
    for name in (
        "worker",
        "client",
        "qt_job",
        "engine",
        "inventory",
        "identity",
        "policies",
        "policy_pokerstars",
        "integrity",
        "package",
    )
]
