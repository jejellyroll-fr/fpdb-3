"""Independent regression probes for fpdb-3 PR #1746, head 8ae1b862f.

From the checkout root, with the file in that directory, run
    python -m unittest -v test_se14_comparability

Only Python's standard library and the benchmark module are needed.
The synthetic labels and hashes exercise summary validation. They do
not represent measured latencies, real hands or the historical corpus.
On the audited revision the two controls pass and five regressions fail.
"""
import unittest

from tools import benchmark_study_explorer as bench


def series():
    """Generate a full two-version grid with consistent metadata."""
    rows = []
    for name, study, _ in bench.SCENARIOS:
        sides = bench.REFERENCE_SAMPLES[name]
        for version in ("A", "B"):
            for rep in range(2):
                result = {
                    "scenario": name,
                    "study": study,
                    "panel": bench.scenario_contract()[name][1],
                    "panel_count": 2,
                    "viewport_measured": [1440, 1000],
                    "search_term": bench.SEARCH_TERMS[name],
                    "identities": {
                        side: {"count": n, "sha256": bench.digest([name, side])}
                        for side, (n, _) in sides.items()
                    },
                    "samples": {
                        side: {"opportunities": n, "actions": a}
                        for side, (n, a) in sides.items()
                    },
                    "component_init_ms": 1.0,
                    "search_ms": 1.5,
                    "preview_ms": 2.5,
                    "panel_ms": 10.0,
                    "search_sql_selects": 0,
                    "stale_results": 0,
                    "sql_selects": 2,
                    "dashboard_workers": 1,
                    "key_events": len(bench.SEARCH_TERMS[name]),
                    "wheel_events": 0,
                    "mouse_presses": 1,
                }
                rows.append(dict(scenario=name, version=version, repetition=rep, result=result))
    return rows


class TestComparability(unittest.TestCase):
    def setUp(self):
        self.rows = series()
        self.result = self.rows[0]["result"]

    def comparable(self):
        return bench.summarize_series(self.rows, ["A", "B"], 2)["comparable"]

    def test_control_complete_grid(self):
        self.assertTrue(self.comparable())

    def test_control_missing_field(self):
        del self.result["identities"]["field"]
        self.assertFalse(self.comparable())

    def test_wrong_nested_scenario(self):
        self.result["scenario"] = self.rows[-1]["scenario"]
        self.assertFalse(self.comparable(), "Worker scenario differs from the requested task")

    def test_wrong_study(self):
        self.result["study"] = self.rows[-1]["result"]["study"]
        self.assertFalse(self.comparable(), "Different study with unchanged samples")

    def test_different_panel(self):
        self.result["panel"] = "different_panel"
        self.assertFalse(self.comparable(), "Panel changed for one observation")

    def test_different_viewport(self):
        self.result["viewport_measured"] = [800, 600]
        self.assertFalse(self.comparable(), "Viewport changed for one observation")

    def test_fractional_event_count(self):
        self.result["key_events"] = 0.5
        self.assertFalse(self.comparable(), "Input event counters must be integers")




if __name__ == "__main__":
    unittest.main()
