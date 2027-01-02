"""Study evidence preserves unavailable binary counts (#1595)."""

from types import SimpleNamespace

import pytest

from fpdb_3_legacy import research_evidence as evidence


@pytest.mark.parametrize(
    ("rows", "actions", "opportunities", "rate", "reason"),
    [
        ([(3, 10, None)], 3, 10, 0.3, None),
        ([(0, 10, None)], 0, 10, 0, None),
        ([(0, 0, "no_opportunity")], 0, 0, None, "no_opportunity"),
        ([(2, 0, "missing_denominator"), (1, 4, None)], 3, None, None, "missing_denominator"),
        ([(0, 4, "missing_numerator"), (1, 4, None)], None, 8, None, "missing_numerator"),
    ],
)
def test_tally_propagates_unavailable_counts(monkeypatch, rows, actions, opportunities, rate, reason):
    result = SimpleNamespace(rows=[SimpleNamespace(actions=a, opportunities=o, frequency_reason=r) for a, o, r in rows])
    monkeypatch.setattr(evidence, "run_query", lambda *_args: result)
    intervals = []
    sample = SimpleNamespace(uncertainty_available=True, interval=lambda *args, **kwargs: intervals.append(args))
    tally = evidence._tally(None, {}, "fold", sample, 0.1)
    assert (tally.actions, tally.opportunities, tally.rate, tally.frequency_reason) == (actions, opportunities, rate, reason)
    assert bool(intervals) == (reason is None)
    if reason is not None:
        assert "%" not in tally.as_text()


def test_invalid_binary_counts_are_rejected(monkeypatch):
    result = SimpleNamespace(rows=[SimpleNamespace(actions=5, opportunities=0, frequency_reason=None)])
    monkeypatch.setattr(evidence, "run_query", lambda *_args: result)
    with pytest.raises(ValueError, match="Invalid binary frequency"):
        evidence._tally(None, {}, "fold", SimpleNamespace(uncertainty_available=False), 0.1)
