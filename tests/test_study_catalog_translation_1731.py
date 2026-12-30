"""Study Explorer uses the shipped French catalog for its JSON study packs."""

import gettext
from io import BytesIO
from pathlib import Path

from fpdb_3_legacy import i18n_compile
from fpdb_3_legacy.research_studies import load_study_registry
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.study_catalog_messages import STUDY_CATALOG_MESSAGES

ROOT = Path(__file__).resolve().parents[1]


def test_shipped_study_text_is_marked_and_translated():
    studies = load_study_registry().studies
    messages = {text for study in studies for text in
                (study.title, study.description, *(panel.title for panel in study.panels)) if text}
    assert messages <= set(STUDY_CATALOG_MESSAGES)
    catalog = i18n_compile.parse_po(ROOT / "locale/fpdb-fr_FR.po")
    assert messages <= catalog.keys()


def test_french_search_preserves_ids_and_accepts_unaccented_terms(tmp_path, monkeypatch):
    catalog = i18n_compile.parse_po(ROOT / "locale/fpdb-fr_FR.po")
    translation = gettext.GNUTranslations(BytesIO(i18n_compile.generate_mo(catalog)))
    monkeypatch.setattr("builtins._", translation.gettext, raising=False)
    model = StudyExplorerModel(state_path=tmp_path / "history.json")
    english_ids = {row.study_id for row in model.browse_rows("defender")}
    french_rows = model.browse_rows("defenseur")
    assert french_rows
    assert {row.study_id for row in french_rows} & english_ids
    assert [row.study_id for row in french_rows] == [row.study_id for row in model.browse_rows("défenseur")]
    study = model.registry.get("srp_pfr_ip_flop")
    row = next(row for row in model.browse_rows() if row.study_id == study.id)
    assert translation.gettext(study.title) in row.accessible_name
    assert translation.gettext(study.description) in row.accessible_name
