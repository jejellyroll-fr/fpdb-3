"""Preview saved and exported editor definitions across labelled game variants."""

from hashlib import sha256

import pytest

from fpdb_3_legacy import stat_editor as editor
from fpdb_3_legacy import stat_packs
from tests.helpers.declared_history import add_declared_fixture
from tests.test_decision_source_pilots_1456 import PILOTS, ROOT
from tests.test_facing_price_research_pilots_1456 import pilot_db


@pytest.mark.parametrize("pilot,street,action,response", [
    (PILOTS[0], "river", 17, "calls"),
    (PILOTS[1], "river", 17, "folds"),
    (PILOTS[2], "fourth", 8, "calls"),
], ids=("NLHE", "PLO4", "STUD"))
def test_editor_variant_roundtrip(pilot_db, legacy_config, tmp_path, pilot, street, action, response):
    from fpdb_3_legacy.Importer import Importer

    actor, _seat, _street, _action, _bettor, price = next(d for d in pilot.decisions if d[3] == action)
    assert sha256((ROOT / pilot.path).read_bytes().replace(b"\r\n", b"\n")).hexdigest() == pilot.digest
    pilot_db.recreate_tables()
    importer = Importer(None, {"testData": False, "threads": 1}, legacy_config)
    importer.database.disconnect()
    importer.database = pilot_db
    try:
        assert add_declared_fixture(importer, ROOT / pilot.path, "PokerStars", "PokerStars.COM")
        assert importer.runImport()[0] == 1
    finally:
        importer.database = None
        importer.close()
    data = {"name": "user.price", "metric": "frequency", "format": "percentage",
            "filters": {"player": actor, "street": street, "to_call": [price, price]},
            "numerator": {"action_taken": response}, "display": {"label": "Price", "min_sample": 1}}
    draft = editor.draft_definition(data)
    pack = editor.save_draft(data, "price", tmp_path / "local")
    archive = tmp_path / "price.fpdbstats"
    stat_packs.export_pack(pack.id, archive, tmp_path / "local")
    restored = stat_packs.install_pack(archive, tmp_path / "other").definitions[0]
    previews = [editor.preview(pilot_db, definition, None) for definition in (draft, pack.definitions[0], restored)]
    for preview in previews:
        assert (preview["candidates"], preview["eligible"], preview["numerator"], preview["excluded"]) == (1, 1, 1, 0)
        assert preview["decisions"][0][0][1:] == (actor, action)
        assert preview["display"] == [({}, "100%")]
    assert previews[0] == previews[1] == previews[2]


__all__ = ['pilot_db']
