"""Verify that independent iPoker evidence belongs to the session header."""

import pytest
from defusedxml.common import DefusedXmlException

from tools.audit_ipoker_results_1661 import verify_session_header


def _header():
    return (
        b"<general><tablename>Daily, 123</tablename><nickname>Aster &amp; Beryl</nickname>"
        b"<place>8</place><win>$113.92</win><buyin>$5+$0.50</buyin><currency>USD</currency></general>"
    )


def _verify(raw):
    verify_session_header(
        raw, player="Aster & Beryl", tournament="123", rank=8, prize="$113.92", buyin="$5+$0.50", currency="USD"
    )


def test_header_fields_are_checked_together():
    _verify(b"<session>" + _header() + b"<game><general><place>1</place></general></game></session>")


@pytest.mark.parametrize(
    "raw",
    [
        _header().replace(b"123", b"1234"),
        _header().replace(b"Aster &amp; Beryl", b"Other") + b"<game><nickname>Aster &amp; Beryl</nickname></game>",
        _header().replace(b"<place>8</place>", b"") + b"<game><place>8</place></game>",
        _header().replace(b"</general>", b"<win>$113.92</win></general>"),
        b"<game>" + _header() + b"</game>",
        _header().replace(b"<currency>USD</currency>", b"<currency>EUR</currency>"),
    ],
)
def test_mixed_or_ambiguous_evidence_is_rejected(raw):
    with pytest.raises(ValueError, match="session"):
        _verify(raw)


def test_entity_expansion_is_refused():
    raw = b'<!DOCTYPE general [<!ENTITY x "USD">]>' + _header().replace(b"USD", b"&x;")
    # Declarations outside the extracted header cannot supply entities.
    with pytest.raises((DefusedXmlException, SyntaxError)):
        _verify(raw)
