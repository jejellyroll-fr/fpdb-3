"""Every string the guide reader shows is really translated in French (#1127).

An untranslated entry fails silently: ``msgfmt -c`` accepts an empty ``msgstr``,
and a ``#, fuzzy`` guess is dropped by gettext, so on a French screen both read
as English and no other gate sees it. #1169 shipped a catalogue in that state and
its own test now checks the built-in presets entry by entry; this is the same
guarantee for the guide reader.

The strings are read off ``help_reader.py``'s source rather than listed here, so
a string added to the module later cannot escape the guard. Qt is not imported:
this runs in the suite that has no desktop.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

from fpdb_3_legacy import i18n_compile

SOURCE = Path(__file__).resolve().parent.parent / "fpdb_3_legacy" / "help_reader.py"
LOCALE_DIR = Path(__file__).resolve().parent.parent / "locale"

#: A gettext named placeholder, as ``The guide %(filename)s is ...`` carries.
_PLACEHOLDER = re.compile(r"%\((\w+)\)s")


def _marked_strings() -> list[str]:
    """Every string the reader marks with ``_()``, in source order, without repeats."""
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))
    marked = [
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
    ]
    return sorted(dict.fromkeys(marked))


def test_the_guard_reads_the_strings_the_reader_shows() -> None:
    """A guard over an empty list would pass forever."""
    marked = _marked_strings()

    assert marked, "the reader marks no string; the extraction this test reads is stale"
    assert all(message.strip() == message and message for message in marked)


def test_every_string_the_reader_shows_is_translated_in_french() -> None:
    """Empty and fuzzy both read as English, so both count as missing here.

    ``i18n_compile.parse_po`` is what gettext would actually show: it leaves out
    an empty translation and a fuzzy one, so a guess msgmerge attached to a
    different string cannot pass as a translation.
    """
    messages = i18n_compile.parse_po(LOCALE_DIR / "fpdb-fr_FR.po")

    missing = [message for message in _marked_strings() if not messages.get(message)]

    assert missing == []


def test_every_french_translation_keeps_the_placeholders_its_source_names() -> None:
    """A translation that drops ``%(filename)s`` shows a page naming no file."""
    messages = i18n_compile.parse_po(LOCALE_DIR / "fpdb-fr_FR.po")

    dropped = [
        message
        for message in _marked_strings()
        if messages.get(message)
        and sorted(_PLACEHOLDER.findall(message)) != sorted(_PLACEHOLDER.findall(messages[message]))
    ]

    assert dropped == []
