from collections import Counter
from pathlib import Path

from tools.corpus import fetch, run


def test_public_fixture_reference_reaches_corpus_and_keeps_78_hands_417_players():
    path = "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt"
    report = run.run(
        [run.Selection("fpdb-native-fixtures", path)],
        registry=fetch.load_registry(),
        repository=Path(__file__).resolve().parents[1],
        stats=True,
    )
    assert len(report["cases"]) == 78
    assert Counter(c["decisions"]["status"] for c in report["cases"]) == {"pass": 78}
    assert sum(c["decisions"]["checked_players"] for c in report["cases"]) == 417
    assert Counter(c["financial"]["status"] for c in report["cases"]) == {"pass": 78}
    assert Counter(c["financial"]["source_coverage"] for c in report["cases"]) == {"pokerstars_standard_lines": 78}
