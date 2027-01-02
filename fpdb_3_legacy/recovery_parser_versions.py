"""Versions of parsers supported by local recovery review."""

import re

from fpdb_3_legacy import __version__

# Increment when changes can affect the recovered facts or parser acceptance.
_REVISIONS = {"PokerStars": ("stars-r", 1)}


def parser_version(name):
    revision = _REVISIONS.get(name)
    return f"{revision[0]}{revision[1]}" if revision else __version__


def newer_parser_version(name, previous, current):
    revision = _REVISIONS.get(name)
    if not revision or not isinstance(previous, str) or not isinstance(current, str):
        return False
    pattern = re.escape(revision[0]) + r"(\d{1,12})\Z"
    old = re.fullmatch(pattern, previous)
    new = re.fullmatch(pattern, current)
    return bool(old and new and int(new[1]) > int(old[1]))
