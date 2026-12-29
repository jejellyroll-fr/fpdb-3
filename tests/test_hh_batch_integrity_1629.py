"""The batch adapter checks native evidence as well as parsed hands."""

from copy import deepcopy

from fpdb_3_legacy.anonymize_hh import _parse, _temp_config
from fpdb_3_legacy.hh_batch.contracts import IdentityPlan, IdRegistry, TransformContext
from fpdb_3_legacy.hh_batch.integrity import verify_batch, verify_file
from fpdb_3_legacy.parser_registry import get_parser_class
from tests.helpers import analytics_golden as golden


def test_native_parser_evidence_and_mutations(tmp_path):
    parsed = _parse(get_parser_class("PokerStars"), _temp_config(tmp_path), golden.golden_files()[0])
    context = TransformContext(IdentityPlan(), IdRegistry())
    source = parsed.hands
    assert not verify_file(source, source, context, before_text="", after_text="", file_ordinal=1)
    copied = deepcopy(source)
    copied[0].collectees = {}
    findings = verify_file(source, copied, context, before_text="", after_text="", file_ordinal=1)
    assert findings and all(item.file_ordinal == 1 for item in findings)
    assert verify_file([], [], context, before_text="", after_text="", file_ordinal=1)


def test_batch_checks_order_and_conflicting_repeated_hands():
    context = TransformContext(IdentityPlan(), IdRegistry({"hand": {"100": "200"}}))
    first = "PokerStars Hand #100: example\n"
    second = "PokerStars Hand #100: changed\n"
    output = "PokerStars Hand #200: example\n"
    assert not verify_batch([([], [], first, output, 1)], context)
    findings = verify_batch([([], [], first, output, 1), ([], [], second, output, 2)], context)
    assert {item.code for item in findings} == {"integrity.conflicting_hand_id"}
    assert verify_batch([([], [], first, first, 1)], context)
