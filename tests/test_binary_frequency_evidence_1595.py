from types import SimpleNamespace

import pytest

from fpdb_3_legacy import analytics_query as analytics
from fpdb_3_legacy.analytics_definitions import NO_DATA, DisplaySpec


@pytest.mark.parametrize(("actions", "opportunities", "expected"), [
    (3, 10, (3000, None)), (0, 10, (0, None)), (0, 0, (None, "no_opportunity")),
    (5, None, (None, "missing_denominator")), (None, 10, (None, "missing_numerator")),
])
def test_binary_frequency_distinguishes_zero_and_missing(actions, opportunities, expected):
    assert analytics.binary_frequency(actions, opportunities) == expected


@pytest.mark.parametrize(("actions", "opportunities"), [(5, 0), (11, 10), (-1, 10), (0, -1)])
def test_invalid_binary_counts_are_rejected(actions, opportunities):
    with pytest.raises(ValueError, match="Invalid binary frequency"):
        analytics.binary_frequency(actions, opportunities)


@pytest.mark.parametrize(("actions", "opportunities", "reason"), [
    (0, 0, "no_opportunity"), (5, None, "missing_denominator"), (None, 10, "missing_numerator"),
])
def test_query_export_and_display_preserve_unavailability(monkeypatch, actions, opportunities, reason):
    class Cursor:
        description = [("opportunities",), ("actions",)]

        def execute(self, *_args):
            pass

        def fetchall(self):
            return [(opportunities, actions)]

    compiled = SimpleNamespace(sql="SELECT", params=(), player_sql=None)
    monkeypatch.setattr(analytics, "compile_query", lambda *_: compiled)
    monkeypatch.setattr(analytics, "for_database", lambda _db, query: query)
    db = SimpleNamespace(backend=4, get_cursor=Cursor)
    row, = analytics.run_query(db, analytics.Query(metric="frequency")).rows
    assert row.value is None and row.frequency_bp is None and row.frequency_reason == reason
    assert row.as_dict()["frequency_reason"] == reason
    if reason == "missing_denominator":
        assert row.as_dict()["opportunities"] is None
    if reason == "missing_numerator":
        assert row.as_dict()["actions"] is None
    display = DisplaySpec(fmt="percentage")
    assert display.render(display.value_of(row)) == NO_DATA


def test_synthetic_import_frequency_and_empty_population(tmp_path, importer, fresh_db):
    from fpdb_3_legacy import stat_editor
    from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
    from tests.test_stars_room_boundaries_2163 import history

    source = tmp_path / "synthetic.txt"
    source.write_text(history("PokerStars", 1595), encoding="utf-8")
    assert importer.addImportFile(str(source), source_declaration=SourceDeclaration(
        "PokerStars.COM", SourceKind.NATIVE, id_namespace="stars-com"
    ))
    assert importer.runImport()[0] == 1
    query = analytics.Query(metric="frequency", filters={"street": "preflop"}, numerator={"response": "fold"})
    row, = analytics.run_query(fresh_db, query).rows
    assert (row.actions, row.opportunities, row.frequency_bp, row.frequency_reason) == (1, 1, 10000, None)
    empty = analytics.Query(metric="frequency", filters={"response": []}, numerator={"response": "fold"})
    row, = analytics.run_query(fresh_db, empty).rows
    assert row.frequency_reason == "no_opportunity" and row.frequency_bp is None
    definition = stat_editor.draft_definition({"name": "user.test", "metric": "frequency",
                                               "filters": {"response": []}, "numerator": {"response": "fold"},
                                               "display": {"label": "Test", "format": "percentage"}})
    preview = stat_editor.preview(fresh_db, definition, None)
    assert preview["unavailable_reasons"] == ["no_opportunity"]
