"""Pre-parse the data-location flags before the configuration module is imported.

``Configuration`` computes ``CONFIG_PATH`` (and with it the default database
and log folders) at import time, and the early ``ConfigInitializer`` call in
``fpdb.pyw`` runs during import too. Both therefore need to know about
``-c/--configFile`` and ``--data-dir`` before the full option parser runs.

This module only depends on the standard library so it can be imported first.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping, Sequence

DATA_DIR_ENV = "FPDB_DATA_DIR"

_CONFIG = "config"
_DATA_DIR = "data_dir"

# (kind, full option name, shortest spelling that optparse still resolves to
# it). "--data" alone is ambiguous with "--databaseName".
_LONG_FLAGS = (
    (_CONFIG, "--configFile", "--c"),
    (_DATA_DIR, "--data-dir", "--data-"),
)


def _long_flag_kind(name: str) -> str | None:
    """Return which flag ``name`` spells, accepting unambiguous abbreviations."""
    for kind, full, shortest in _LONG_FLAGS:
        if name.startswith(shortest) and full.startswith(name):
            return kind
    return None


def _path_arguments(argv: Sequence[str]) -> Iterator[tuple[str, int, str, str]]:
    """Yield ``(kind, index, prefix, value)`` for each path flag in ``argv``.

    ``argv[index]`` is ``prefix + value``: the prefix is empty when the value
    is its own argument, and ``--flag=`` or ``-c`` when it is attached.
    """
    for index, arg in enumerate(argv):
        if arg.startswith("--"):
            name, sep, inline = arg.partition("=")
            kind = _long_flag_kind(name)
            if kind is None:
                continue
            if sep:
                yield kind, index, name + sep, inline
            elif index + 1 < len(argv):
                yield kind, index + 1, "", argv[index + 1]
        elif arg.startswith("-c"):
            if len(arg) > 2:
                yield _CONFIG, index, "-c", arg[2:]
            elif index + 1 < len(argv):
                yield _CONFIG, index + 1, "", argv[index + 1]


def _absolute(value: str, base: str | None = None) -> str:
    """Expand ``~`` and make ``value`` absolute, relative to ``base`` or the cwd."""
    expanded = os.path.expanduser(value)
    if base is not None:
        expanded = os.path.join(base, expanded)
    return os.path.abspath(expanded)


def parse_startup_paths(argv: Sequence[str]) -> tuple[str | None, str | None]:
    """Return ``(config_file, data_dir)`` found in ``argv``, both absolute or None.

    ``argv`` is ``sys.argv[1:]``. Relative paths are resolved against the
    current working directory, as the option parser would do.
    """
    found: dict[str, str] = {}
    for kind, _, _, value in _path_arguments(argv):
        if value:
            found[kind] = _absolute(value)
    return found.get(_CONFIG), found.get(_DATA_DIR)


def absolutize_path_args(argv: Sequence[str], base: str) -> list[str]:
    """Return ``argv`` with the values of the path flags made absolute from ``base``.

    For launchers that change the working directory before running fpdb.
    """
    result = list(argv)
    for _, index, prefix, value in _path_arguments(argv):
        if value:
            result[index] = prefix + _absolute(value, base)
    return result


def config_dir_override(environ: Mapping[str, str]) -> str | None:
    """Return the absolute folder named by ``FPDB_DATA_DIR``, or None when unset."""
    value = environ.get(DATA_DIR_ENV, "").strip()
    if not value:
        return None
    return _absolute(value)


def apply_data_dir(data_dir: str | None) -> None:
    """Expose ``--data-dir`` to ``Configuration`` through the environment.

    Must run before ``fpdb_3_legacy.Configuration`` is imported.
    """
    if data_dir:
        os.environ[DATA_DIR_ENV] = data_dir
