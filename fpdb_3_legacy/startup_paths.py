"""Pre-parse the data-location flags before the configuration module is imported.

``Configuration`` computes ``CONFIG_PATH`` (and with it the default database
and log folders) at import time, and the early ``ConfigInitializer`` call in
``fpdb.pyw`` runs during import too. Both therefore need to know about
``-c/--configFile`` and ``--data-dir`` before the full option parser runs.

This module only depends on the standard library so it can be imported first.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence

DATA_DIR_ENV = "FPDB_DATA_DIR"

_CONFIG_FLAGS = ("-c", "--configFile")
_DATA_DIR_FLAG = "--data-dir"


def _flag_value(args: Sequence[str], index: int) -> str | None:
    """Return the value of the flag at ``index``, in ``--flag value`` or ``--flag=value`` form."""
    _, sep, inline = args[index].partition("=")
    if sep:
        return inline or None
    if index + 1 < len(args):
        return args[index + 1]
    return None


def parse_startup_paths(argv: Sequence[str]) -> tuple[str | None, str | None]:
    """Return ``(config_file, data_dir)`` found in ``argv``, both absolute or None.

    ``argv`` is ``sys.argv[1:]``. Relative paths are resolved against the
    current working directory, as the option parser would do.
    """
    config_file: str | None = None
    data_dir: str | None = None
    for index, arg in enumerate(argv):
        name = arg.partition("=")[0]
        if name in _CONFIG_FLAGS:
            value = _flag_value(argv, index)
            if value:
                config_file = os.path.abspath(os.path.expanduser(value))
        elif name == _DATA_DIR_FLAG:
            value = _flag_value(argv, index)
            if value:
                data_dir = os.path.abspath(os.path.expanduser(value))
    return config_file, data_dir


def config_dir_override(environ: Mapping[str, str]) -> str | None:
    """Return the absolute folder named by ``FPDB_DATA_DIR``, or None when unset."""
    value = environ.get(DATA_DIR_ENV, "").strip()
    if not value:
        return None
    return os.path.abspath(os.path.expanduser(value))


def apply_data_dir(data_dir: str | None) -> None:
    """Expose ``--data-dir`` to ``Configuration`` through the environment.

    Must run before ``fpdb_3_legacy.Configuration`` is imported.
    """
    if data_dir:
        os.environ[DATA_DIR_ENV] = data_dir
