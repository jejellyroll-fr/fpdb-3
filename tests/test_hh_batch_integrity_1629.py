"""The batch adapter checks native evidence as well as parsed hands."""

from copy import deepcopy

import pytest

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_batch.contracts import IdentityPlan, IdRegistry, TransformContext
from fpdb_3_legacy.hh_batch.integrity import _HEADER, verify_batch, verify_file
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers import analytics_golden as golden


@pytest.mark.parametrize("title", ["Hand", "Game", "Home Game", "Home Game Hand", "Zoom Hand", "Rush Hand"])
def test_native_pokerstars_header_variants(title):
    text = f"PokerStars {title} #74655014750: Hold'em No Limit\n"
    assert _HEADER.findall(text) == ["74655014750"]


def test_native_parser_evidence_and_mutations(tmp_path):
    path = golden.golden_files()[0]
    text = path.read_text(encoding="utf-8")
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), path)
    context = TransformContext(IdentityPlan(), IdRegistry())
    source = parsed.hands
    assert not verify_file(source, source, context, before_text=text, after_text=text, file_ordinal=1)
    copied = deepcopy(source)
    copied[0].collectees = {}
    findings = verify_file(source, copied, context, before_text=text, after_text=text, file_ordinal=1)
    assert findings and all(item.file_ordinal == 1 for item in findings)
    assert verify_file([], [], context, before_text="", after_text="", file_ordinal=1)


def test_native_headers_must_match_both_parses(tmp_path):
    path = golden.golden_files()[0]
    text = path.read_text(encoding="utf-8")
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), path)
    context = TransformContext(IdentityPlan(), IdRegistry())
    hand_id = str(parsed.hands[0].handid)
    changed = text.replace("#" + hand_id + ":", "#999999999999:", 1)
    assert changed != text
    for before, after in ((changed, text), (text, changed), (changed, changed)):
        findings = verify_file(parsed.hands, parsed.hands, context, before_text=before, after_text=after, file_ordinal=1)
        assert {finding.code for finding in findings} == {"integrity.hand_id_mismatch"}


def test_batch_checks_order_and_conflicting_repeated_hands():
    context = TransformContext(IdentityPlan(), IdRegistry({"hand": {"100": "200"}}))
    first = "PokerStars Hand #100: example\n"
    second = "PokerStars Hand #100: changed\n"
    output = "PokerStars Hand #200: example\n"
    assert not verify_batch([([], [], first, output, 1)], context)
    findings = verify_batch([([], [], first, output, 1), ([], [], second, output, 2)], context)
    assert {item.code for item in findings} == {"integrity.conflicting_hand_id"}
    assert verify_batch([([], [], first, first, 1)], context)
