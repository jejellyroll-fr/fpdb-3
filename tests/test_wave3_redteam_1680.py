"""Independent decision reconciliation boundary."""

def test_reconciliation_compares_street_and_faced_amount():
    from dataclasses import replace

    from tests.test_wave2_reconciliation import _row
    from tools.corpus.wave2_reconciliation import reconcile

    row = _row(4, facing_amount=10)
    other_street = replace(row, key=replace(row.key, street="flop"))
    assert [d.field for d in reconcile([row], [other_street], fields=("facing_amount",))] == ["decision", "decision"]
    other_amount = replace(row, facts={**row.facts, "facing_amount": 20})
    assert [d.field for d in reconcile([row], [other_amount], fields=("facing_amount",))] == ["facing_amount"]
