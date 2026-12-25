"""Every finding code a stage can emit has its own message in the window (#1630)."""

from __future__ import annotations

import re
from pathlib import Path

from fpdb_3_legacy.hh_batch import messages
from fpdb_3_legacy.hh_batch.inventory import CONTRIBUTOR_GAMES
from fpdb_3_legacy.hh_batch.policy_pokerstars import _RETAINED

_PACKAGE = Path(messages.__file__).resolve().parent
_AREAS = "inventory|identity|privacy|integrity|save|worker|package"
_CODE = re.compile(rf"""["']((?:{_AREAS})\.[a-z][a-z_0-9]*)["']""")


def _emitted() -> set[str]:
    codes: set[str] = set()
    for source in _PACKAGE.glob("*.py"):
        if source.name != "messages.py":
            codes.update(_CODE.findall(source.read_text(encoding="utf-8")))
    return codes - {"package.zip"}


def test_every_emitted_code_has_its_own_message() -> None:
    missing = sorted(_emitted() - set(messages.FINDING_TEXTS))

    assert missing == []


def test_every_integrity_reason_has_its_own_message() -> None:
    # integrity.py builds its codes from a short reason: take them from its calls
    # and from the keys of the field comparison.
    source = (_PACKAGE / "integrity.py").read_text(encoding="utf-8")
    projection = source[source.index("\ndef _projection(") :]
    projection = projection[: projection.index("\ndef ", 1)]
    reasons = set(re.findall(r"""\.add\(\s*["']([a-z_]+)["']""", source))
    reasons.update(re.findall(r"""(?:take\(|out\[)["']([a-z]+)["'],""", projection))
    reasons.update(re.findall(r"""\(["']([a-z]+)["'], *["'][a-z]+["']\)""", projection))

    assert len(reasons) > 15
    assert sorted(reason for reason in reasons if f"integrity.{reason}" not in messages.FINDING_TEXTS) == []


def test_every_retained_category_has_a_label() -> None:
    assert sorted(set(_RETAINED) - set(messages.CATEGORY_LABELS)) == []


def test_every_contributor_game_has_a_name() -> None:
    assert sorted(set(CONTRIBUTOR_GAMES) - set(messages.GAME_LABELS)) == []
