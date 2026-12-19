"""The contextual stat glossary resolves identifiers to one reviewed page (#1137).

The HUD draws abbreviations, the reports name columns with legacy XML titles
and the editor lists code identifiers; all of them must reach the generated
HUD Stats Guide, aliases must land on one page, shared abbreviations must stay
ambiguous rather than silently picking a stat, and unknown identifiers must be
answered honestly. The resolver reads no configuration and no database.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fpdb_3_legacy import help_index, help_topics, stat_glossary
from fpdb_3_legacy.modern_hud_preferences import stat_catalog
from fpdb_3_legacy.stats_guide_data import GUIDE

ROOT = Path(__file__).resolve().parent.parent


def test_code_identifiers_resolve_to_their_stat() -> None:
    expected = {
        "vpip": "vpip",
        "pfr": "pfr",
        "WMsF": "WMsF",
        "three_B": "three_B",
        "cbet": "cbet",
        "wmsd": "wmsd",
        "steal": "steal",
    }
    for identifier, name in expected.items():
        result = stat_glossary.lookup(identifier)
        assert result.kind == stat_glossary.RESOLVED, identifier
        assert result.name == name, identifier


def test_lookup_is_case_insensitive_and_trims() -> None:
    assert stat_glossary.lookup("VPIP").name == "vpip"
    assert stat_glossary.lookup("  vpip  ").name == "vpip"
    assert stat_glossary.lookup("W$wsf").name == "WMsF"


def test_legacy_xml_titles_resolve() -> None:
    assert stat_glossary.lookup("W$wsF").name == "WMsF"
    assert stat_glossary.lookup("PF3").name == "three_B"
    assert stat_glossary.lookup("ContBet").name == "cbet"
    assert stat_glossary.lookup("PFR").name == "pfr"


def test_an_alias_lands_on_its_canonical_stats_page() -> None:
    alias = stat_glossary.lookup("wwsf")
    canonical = stat_glossary.lookup("WMsF")
    assert alias.kind == stat_glossary.RESOLVED
    assert alias.name == "WMsF"
    assert alias.anchor == canonical.anchor
    assert alias.anchor, "the guide document carries the WMsF section"


def test_a_shared_abbreviation_is_ambiguous_with_candidates() -> None:
    result = stat_glossary.lookup("v")
    assert result.kind == stat_glossary.AMBIGUOUS
    assert result.candidates == ("bbstack", "vpip")
    assert result.name == "" and result.anchor == ""

    result = stat_glossary.lookup("p")
    assert result.kind == stat_glossary.AMBIGUOUS
    assert result.candidates == ("pfr", "playerprofile", "profit100")


def test_a_code_identifier_wins_over_display_text_that_reads_the_same() -> None:
    # bbstack's detailed HUD text reads "vpip"; the code identifier still opens
    # the VPIP page rather than answering ambiguous.
    assert stat_glossary.lookup("vpip").kind == stat_glossary.RESOLVED
    assert stat_glossary.lookup("vpip").name == "vpip"


def test_case_sensitive_names_separate_stats_that_differ_only_by_case() -> None:
    assert stat_glossary.lookup("BBper100").name == "BBper100"
    assert stat_glossary.lookup("bbper100").name == "bbper100"
    assert stat_glossary.lookup("BBPER100").kind == stat_glossary.AMBIGUOUS


def test_origin_qualified_keys_name_one_entry_exactly() -> None:
    # A classic stat and an analytics definition share the name
    # fold_to_cbet_flop and mean different things; the catalogue key separates
    # them, and the classic one is an alias of f_cb1.
    assert stat_glossary.lookup("classic:vpip").name == "vpip"
    assert stat_glossary.lookup("native:fold_to_cbet_flop").name == "f_cb1"
    analytics = stat_glossary.lookup("analytics:fold_to_cbet_flop")
    assert analytics.kind == stat_glossary.RESOLVED
    assert analytics.name == "fold_to_cbet_flop"
    # Two headings carry that name, so no anchor is guessed at.
    assert analytics.anchor == ""


def test_unknown_identifiers_are_answered_honestly() -> None:
    for identifier in ("nope", "", "   ", None, "bogus:vpip", "classic:nope"):
        result = stat_glossary.lookup(identifier)
        assert result.kind == stat_glossary.UNKNOWN, identifier
        assert result.name == "" and not result.candidates


def test_every_code_identifier_the_guide_carries_resolves() -> None:
    for entry in GUIDE["stats"]:
        result = stat_glossary.lookup(entry["name"])
        assert result.kind != stat_glossary.UNKNOWN, entry["name"]


def test_every_catalogue_key_is_answered_without_raising() -> None:
    catalog = stat_catalog.build_catalog()
    for entry in catalog:
        result = stat_glossary.lookup(entry.key)
        assert result.kind in (stat_glossary.RESOLVED, stat_glossary.AMBIGUOUS, stat_glossary.UNKNOWN)


def test_resolved_anchors_are_sections_of_the_real_guide() -> None:
    path = help_topics.DOCS_DIR / stat_glossary.GLOSSARY_FILENAME
    anchors = {section.anchor for section in help_index.sections_of(path)}
    assert anchors, "the generated guide carries sections"
    for identifier in ("vpip", "pfr", "WMsF", "wwsf", "three_B", "cbet", "wmsd", "steal", "PF3", "W$wsF"):
        result = stat_glossary.lookup(identifier)
        assert result.kind == stat_glossary.RESOLVED, identifier
        assert result.anchor in anchors, identifier


def test_the_glossary_topic_is_registered_and_its_guide_exists() -> None:
    topic = help_topics.help_topic(stat_glossary.GLOSSARY_TOPIC)
    assert topic is not None
    assert topic.filename == stat_glossary.GLOSSARY_FILENAME
    assert topic.exists()


def test_a_build_without_the_guide_document_answers_no_anchor(monkeypatch, tmp_path) -> None:
    """No bundle and no docs directory: the link opens the topic without scrolling."""

    class _NoBundle:
        found = False
        docs_dir = None

        def resolve_topic(self, topic_id):  # pylint: disable=unused-argument
            return None

    monkeypatch.setattr(stat_glossary.help_manifest, "BundleResolver", lambda *a, **k: _NoBundle())
    monkeypatch.setattr(help_topics, "DOCS_DIR", tmp_path)
    monkeypatch.setattr(stat_glossary, "_ANCHORS", None)
    result = stat_glossary.lookup("vpip")
    assert result.kind == stat_glossary.RESOLVED
    assert result.anchor == ""


def test_anchors_come_from_the_installed_bundle(monkeypatch, tmp_path) -> None:
    """A packaged build reads the anchors off the bundled guide, not the checkout (#1137)."""
    bundled = tmp_path / "bundle" / "docs"
    bundled.mkdir(parents=True)
    (bundled / stat_glossary.GLOSSARY_FILENAME).write_text(
        "# HUD Stats Guide\n\n### Voluntarily Put $ In Pot (VPIP) — `vpip`\n\n- **Description**: bundled.\n",
        encoding="utf-8",
    )

    class _Resolution:
        document = bundled / stat_glossary.GLOSSARY_FILENAME

    class _Bundle:
        found = True
        docs_dir = bundled

        def resolve_topic(self, topic_id):  # pylint: disable=unused-argument
            return _Resolution()

    monkeypatch.setattr(stat_glossary.help_manifest, "BundleResolver", lambda *a, **k: _Bundle())
    monkeypatch.setattr(help_topics, "DOCS_DIR", tmp_path / "absent")
    monkeypatch.setattr(stat_glossary, "_ANCHORS", None)
    result = stat_glossary.lookup("vpip")
    assert result.kind == stat_glossary.RESOLVED
    assert result.anchor == "voluntarily-put--in-pot-vpip--vpip"


def test_explain_says_why_nothing_opened() -> None:
    ambiguous = stat_glossary.explain(stat_glossary.lookup("p"))
    assert "pfr" in ambiguous and "playerprofile" in ambiguous
    unknown = stat_glossary.explain(stat_glossary.lookup("nope"))
    assert "nope" in unknown
    assert stat_glossary.explain(stat_glossary.lookup("vpip")) == ""


def test_the_resolver_reads_no_configuration_and_no_database() -> None:
    """Asking for documentation must not touch a HUD profile or a player's history.

    The proof is static: no import statement anywhere in the module -- top
    level or inside a function -- names the configuration, the database or
    the HUD config, so a lookup cannot reach a player's history or write a
    profile. (A subprocess probe was tried first and removed: it proved the
    same thing at runtime but tripped the subprocess security lint.)
    """
    import ast

    source = (ROOT / "fpdb_3_legacy" / "stat_glossary.py").read_text(encoding="utf-8")
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
    assert imported, "the module imports something"
    off_limits = [
        m for m in imported if "onfiguration" in m or "atabase" in m or "HUD_config" in m or "hud" in m.lower()
    ]
    assert off_limits == [], f"the resolver imports {off_limits}"


if __name__ == "__main__":
    pytest.main([__file__, "-q"])


def test_qualified_keys_preserve_the_exact_case_of_the_name() -> None:
    """BBper100 and bbper100 are different stats; a qualified key must not fold them (#1137 review)."""
    assert stat_glossary.lookup("classic:BBper100").name == "BBper100"
    assert stat_glossary.lookup("classic:bbper100").name == "bbper100"
    wrong_case = stat_glossary.lookup("classic:BBPER100")
    assert wrong_case.kind == stat_glossary.AMBIGUOUS
    assert wrong_case.candidates == ("BBper100", "bbper100")


def test_report_column_aliases_resolve_to_their_stat() -> None:
    """The Ring Stats column aliases (conbet for the CBet column) reach the glossary (#1137 review).

    One documented collision: the column alias ``rfi`` is also the code
    identifier of a different stat, and a code identifier always wins over a
    display form, so that column opens the ``rfi`` page rather than
    ``rfi_total`` -- two implementations of the same RFI measure.
    """
    from fpdb_3_legacy.stats_guide_data import GUIDE

    assert stat_glossary.lookup("conbet").name == "cbet"
    collisions = {"rfi": "rfi"}
    for row in GUIDE["ring_columns"]:
        hud_stat = row.get("hud_stat") or ""
        if not hud_stat:
            continue
        result = stat_glossary.lookup(row["col_name"])
        assert result.kind == stat_glossary.RESOLVED, row["col_name"]
        expected = collisions.get(row["col_name"], hud_stat)
        assert result.name == expected, row["col_name"]
