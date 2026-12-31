"""Loaded research presets retain their cutoff and exact linked identities."""

from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser
from fpdb_3_legacy import research_browser as rb


def test_loaded_cutoff_and_identity_survive_builder_roundtrip(qtbot, legacy_config, fresh_db):
    browser = GuiResearchBrowser(legacy_config, None, None, db=fresh_db)
    qtbot.addWidget(browser)
    cutoff = {"start_time": "2026-05-01 12:00:00"}
    identities = [["GGPoker", "player,one"], ["PokerStars.COM", "other"]]
    browser._fill_builder({"metric": "opportunities", "filters": {"identity": identities}, "cutoff": cutoff})
    preset = browser.current_preset()
    assert preset["filters"]["identity"] == identities
    assert preset["cutoff"] == rb.cutoff_to_preset(rb.cutoff_from_preset(cutoff))
    assert rb.preset_to_query(preset).cutoff == rb.cutoff_from_preset(cutoff)
    browser._fill_builder({"metric": "opportunities", "filters": {}})
    assert "cutoff" not in browser.current_preset()
