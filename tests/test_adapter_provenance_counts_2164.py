"""Import reports include decisions from each provenance-aware adapter."""

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from tests.test_ipoker_source_identity_2163 import history as ipoker_history
from tests.test_pokertracker_provenance_2164 import history as tracker_history
from tests.test_stars_room_boundaries_2163 import history as stars_history
from tests.test_winamax_identity_2164 import history as winamax_history


def test_report_counts_each_adapter_once(tmp_path, importer):
    samples = (
        ("stars.txt", stars_history("PokerStars", 1001), SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)),
        ("winamax.txt", winamax_history(1), None),
        ("tracker.txt", tracker_history().replace("12345678-9", "123456790"), None),
        ("ipoker.xml", ipoker_history(), None),
    )
    for name, text, declaration in samples:
        path = tmp_path / name
        path.write_text(text)
        assert importer.addImportFile(str(path), source_declaration=declaration)
    result = importer.runImport()
    assert result[:3] == (4, 0, 0), (result[:5], importer.provenance_report(),
                                      [(name, item.site.filter_name) for name, item in importer.filelist.items()])
    report = importer.provenance_report()
    assert report["decisions"] == 4
    assert report["unresolved"] == 3
    assert report["by_reason"] == {"declared": 1, "format_compatibility": 2, "explicit_header": 1}
