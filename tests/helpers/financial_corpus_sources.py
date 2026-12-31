"""Explicit source declarations for controlled corpus certification inputs."""

from pathlib import Path

from fpdb_3_legacy.hand_provenance import SourceDeclaration, SourceKind
from fpdb_3_legacy.Importer import Importer


def declare_native_stars_fixture(monkeypatch, root):
    """Declare only the pinned test input, leaving the real corpus runner unchanged."""
    fixture = (root / "regression-test-files/cash/Stars/Flop/NLHE-6max-USD-0.05-0.10-200911.txt").resolve()
    add_import_file = Importer.addImportFile

    def add_declared_file(importer, filename, site="auto", *, live=False, source_declaration=None):
        if Path(filename).resolve() == fixture and source_declaration is None:
            source_declaration = SourceDeclaration("PokerStars.COM", SourceKind.NATIVE)
        return add_import_file(importer, filename, site, live=live, source_declaration=source_declaration)

    monkeypatch.setattr(Importer, "addImportFile", add_declared_file)
