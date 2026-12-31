"""The card and table draft of Configure → Cards and table (#1820), without Qt.

The precedence code runs on the draft as on a configuration, so these tests pin
what each mode stores, what Apply writes (only what changed, in one save), what
it leaves alone (unrelated settings, the felt for a card edit and the reverse),
and what happens when the save fails or another process wrote the file.
"""

from __future__ import annotations

import itertools
import shutil
from pathlib import Path

import pytest

from fpdb_3_legacy import Configuration
from fpdb_3_legacy import appearance_settings as settings
from fpdb_3_legacy import config_xml as cx
from fpdb_3_legacy import deck_preferences as prefs
from fpdb_3_legacy import replay_skin_preferences as skins

REPO = Path(__file__).resolve().parents[1]


def _draft(
    general: dict[str, str] | None = None, face: str = "colour", back: str = "back04"
) -> settings.AppearanceDraft:
    return settings.AppearanceDraft(general=dict(general or {}), shared_face=face, shared_back=back)


@pytest.fixture
def config(tmp_path) -> Configuration.Config:
    """A real configuration on a copy of the example file: these tests write it."""
    shutil.copyfile(REPO / "HUD_config.xml.example", tmp_path / "HUD_config.xml")
    return Configuration.Config(file=str(tmp_path / "HUD_config.xml"))


def _fresh(config: Configuration.Config) -> Configuration.Config:
    return Configuration.Config(file=config.file)


# -- provenance ------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("screen", "aspect", "share", "override"),
    list(
        itertools.product(prefs.SCREENS, (prefs.FACE, prefs.BACK), ("", "{s}.{a}", "{s}.all", "x.all"), (False, True))
    ),
)
def test_the_source_is_the_level_that_supplied_the_value(screen, aspect, share, override) -> None:
    general = {}
    if share:
        general[prefs.SHARE_ATTR] = share.format(s=screen, a=aspect)
    if override:
        general[settings.override_key(screen, aspect)] = "goodall"
    draft = _draft(general, face="rodeo_4c", back="carbon_4c")

    resolution = draft.effective(screen, aspect)

    assert resolution.value == getattr(prefs.resolve_deck_choice(draft, screen), aspect)
    if override:
        assert resolution == prefs.AspectResolution("goodall", prefs.SOURCE_OVERRIDE)
    elif share and not share.startswith("x."):
        assert resolution.source == prefs.SOURCE_SHARED
        assert resolution.value == draft.shared(aspect)
    else:
        assert resolution.source == prefs.SOURCE_CURRENT


def test_a_current_behaviour_that_shows_the_common_deck_still_says_current() -> None:
    draft = _draft(face="rodeo_4c")

    assert draft.effective(prefs.HUD, prefs.FACE) == prefs.AspectResolution("rodeo_4c", prefs.SOURCE_CURRENT)
    assert draft.effective(prefs.REPLAYER, prefs.FACE).source == prefs.SOURCE_CURRENT
    assert draft.effective(prefs.REPLAYER, prefs.BACK).value == prefs.DEFAULT_BACK


def test_the_issue_example_rodeo_carbon_with_replayer_back() -> None:
    """The issue's case: a shared Rodeo/Carbon plus replayer.back used to leave both lists on Simple/back04."""
    saved = _draft({prefs.SHARE_ATTR: "replayer.back"}, face="colour", back="back04")
    draft = settings.with_common(saved, face="rodeo_4c", back="carbon_4c")
    for screen in (prefs.HAND_VIEWER, prefs.TOUR_HAND_VIEWER):
        for aspect in (prefs.FACE, prefs.BACK):
            draft = settings.with_mode(draft, screen, aspect, prefs.MODE_COMMON)

    for screen in prefs.SCREENS:
        assert prefs.resolve_deck_choice(draft, screen) == prefs.DeckChoice("rodeo_4c", "carbon_4c"), screen


# -- modes and tokens ------------------------------------------------------------------------------------------------


def test_taking_one_aspect_out_of_an_all_token_keeps_the_other() -> None:
    tokens = frozenset({"hand_viewer.all", "hud.face", "custom.token"})

    result = prefs.with_share_token(tokens, prefs.HAND_VIEWER, prefs.BACK, enabled=False)

    assert result == frozenset({"hand_viewer.face", "hud.face", "custom.token"})


@pytest.mark.parametrize("mode", prefs.MODES)
def test_each_mode_stores_one_thing_and_leaves_the_other_aspect(mode) -> None:
    saved = _draft({prefs.SHARE_ATTR: "hand_viewer.all", "hand_viewer_card_back": "back03"})

    draft = settings.with_mode(
        saved, prefs.HAND_VIEWER, prefs.FACE, mode, "goodall" if mode == prefs.MODE_CUSTOM else None
    )

    assert draft.mode(prefs.HAND_VIEWER, prefs.FACE) == mode
    assert draft.custom(prefs.HAND_VIEWER, prefs.FACE) == ("goodall" if mode == prefs.MODE_CUSTOM else None)
    assert draft.mode(prefs.HAND_VIEWER, prefs.BACK) == saved.mode(prefs.HAND_VIEWER, prefs.BACK)
    assert draft.effective(prefs.HAND_VIEWER, prefs.BACK) == saved.effective(prefs.HAND_VIEWER, prefs.BACK)
    assert "hand_viewer.back" in draft.share


def test_a_custom_mode_needs_a_name_and_modes_are_checked() -> None:
    with pytest.raises(ValueError, match="needs a name"):
        settings.with_mode(_draft(), prefs.HUD, prefs.FACE, prefs.MODE_CUSTOM)
    with pytest.raises(ValueError, match="unknown mode"):
        settings.with_mode(_draft(), prefs.HUD, prefs.FACE, "shared")


def test_reset_puts_a_screen_back_on_its_current_behaviour_and_the_built_in_table() -> None:
    saved = _draft(
        {"replayer_deck_type": "goodall", prefs.SHARE_ATTR: "replayer.back", skins.SKIN_ATTR: "pack:obsidian"}
    )

    draft = settings.reset_screen(saved, prefs.REPLAYER)

    assert draft.general == {}
    assert settings.reset_screen(saved, prefs.HAND_VIEWER).skin == "pack:obsidian"  # the felt is the Replayer's


def test_keeping_the_hud_freezes_what_it_shows_today_and_releasing_undoes_it() -> None:
    saved = _draft(face="jumbo_4c", back="back04")
    changed = settings.with_common(saved, face="rodeo_4c")
    assert settings.affected_screens(saved, changed) == (prefs.HUD, prefs.REPLAYER)

    kept = settings.keep_screen(changed, saved, prefs.HUD)

    assert kept.custom(prefs.HUD, prefs.FACE) == "jumbo_4c"
    assert kept.custom(prefs.HUD, prefs.BACK) is None  # the back would not change: nothing to freeze
    assert settings.affected_screens(saved, kept) == (prefs.REPLAYER,)
    assert settings.release_screen(kept, saved, prefs.HUD) == changed


# -- what Apply writes -----------------------------------------------------------------------------------------------


def test_an_unchanged_draft_writes_nothing_even_with_stale_names() -> None:
    saved = _draft({"replayer_deck_type": "deck_that_is_gone"}, face="gone_too")

    assert settings.changed_fields(saved, saved) == ({}, {})
    assert settings.affected_screens(saved, saved) == ()


def test_the_felt_and_the_cards_are_independent() -> None:
    saved = _draft({skins.SKIN_ATTR: "pack:obsidian"})

    felt = settings.with_skin(saved, None)
    cards = settings.with_mode(saved, prefs.REPLAYER, prefs.FACE, prefs.MODE_CUSTOM, "goodall")

    assert settings.affected_screens(saved, felt) == (settings.TABLE,)
    assert settings.changed_fields(saved, felt) == ({skins.SKIN_ATTR: None}, {})
    assert settings.affected_screens(saved, cards) == (prefs.REPLAYER,)
    assert skins.SKIN_ATTR not in settings.changed_fields(saved, cards)[0]


def test_save_draft_writes_once_and_memory_xml_and_a_fresh_start_agree(config, monkeypatch) -> None:
    saves = []
    real_save = config.save
    monkeypatch.setattr(config, "save", lambda *args, **kwargs: (saves.append(1), real_save(*args, **kwargs)))
    saved = settings.read_draft(config)
    draft = settings.with_common(saved, face="rodeo_4c", back="carbon_4c")
    for aspect in (prefs.FACE, prefs.BACK):
        draft = settings.with_mode(draft, prefs.HAND_VIEWER, aspect, prefs.MODE_COMMON)
    draft = settings.with_mode(draft, prefs.TOUR_HAND_VIEWER, prefs.BACK, prefs.MODE_CUSTOM, "back03")
    draft = settings.with_skin(draft, "pack:obsidian")

    change = settings.save_draft(config, saved, draft)

    assert saves == [1]
    assert change is not None
    assert set(change.screens) == {prefs.HUD, prefs.REPLAYER, prefs.HAND_VIEWER, prefs.TOUR_HAND_VIEWER, settings.TABLE}
    fresh = _fresh(config)
    xml_general = cx.find_all(fresh.doc, "general")[0]
    for current in (config, fresh):
        for screen in prefs.SCREENS:
            assert prefs.resolve_deck_choice(current, screen) == prefs.resolve_deck_choice(draft, screen), screen
        assert skins.saved_skin(current) == "pack:obsidian"
        assert settings.read_draft(current) == draft
    assert cx.attr(xml_general, "tour_hand_viewer_card_back") == "back03"
    assert cx.attr(cx.find_all(fresh.doc, "hud_ui")[0], "card_back") == "carbon_4c"


def test_nothing_to_write_does_not_save(config, monkeypatch) -> None:
    monkeypatch.setattr(config, "save", lambda *args, **kwargs: pytest.fail("saved"))
    saved = settings.read_draft(config)

    assert settings.save_draft(config, saved, saved) is None


def test_a_failed_save_leaves_memory_document_and_file_as_they_were(config, monkeypatch) -> None:
    before = Path(config.file).read_bytes()
    saved = settings.read_draft(config)
    draft = settings.with_common(saved, face="rodeo_4c")
    draft = settings.with_mode(draft, prefs.HUD, prefs.BACK, prefs.MODE_CUSTOM, "back03")

    def fail(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(Configuration, "_replace_with", fail)
    with pytest.raises(settings.AppearanceSaveError, match="disk full"):
        settings.save_draft(config, saved, draft)

    assert settings.read_draft(config) == saved
    assert config.get_hud_ui_parameters()["deck_type"] == saved.shared_face
    assert cx.attr(cx.find_all(config.doc, "hud_ui")[0], "deck_type") == saved.shared_face
    assert not cx.has_attr(cx.find_all(config.doc, "general")[0], "hud_card_back")
    monkeypatch.undo()
    config.set_filter_density("compact")  # a later, unrelated save
    assert Path(config.file).read_bytes() != before
    assert settings.read_draft(_fresh(config)) == saved  # the failed change never reached the file


def test_an_edit_another_process_made_is_kept(config) -> None:
    saved = settings.read_draft(config)
    other = _fresh(config)
    other.set_filter_density("comfortable")  # e.g. the HUD process or the main window
    draft = settings.with_mode(saved, prefs.HAND_VIEWER, prefs.FACE, prefs.MODE_CUSTOM, "goodall")
    config.db_selected = "pinned"

    settings.save_draft(config, saved, draft)

    fresh = _fresh(config)
    assert fresh.get_filter_density() == "comfortable"
    assert prefs.resolve_deck_choice(fresh, prefs.HAND_VIEWER).face == "goodall"
    assert config.db_selected == "pinned"


def test_an_open_copy_follows_the_change_and_its_own_save_keeps_it(config) -> None:
    stale = _fresh(config)  # a Replayer opened before the main window reloaded
    saved = settings.read_draft(config)
    draft = settings.with_skin(settings.with_common(saved, face="rodeo_4c"), "pack:obsidian")
    change = settings.save_draft(config, saved, draft)
    assert change is not None

    settings.follow_change(stale, change)
    stale.set_filter_density("compact")  # its next save, for something else

    fresh = _fresh(config)
    assert settings.read_draft(fresh) == draft
    assert settings.read_draft(stale) == draft
    assert fresh.get_filter_density() == "compact"


def test_follow_change_leaves_the_saved_configuration_alone(config, monkeypatch) -> None:
    change = settings.AppearanceChange(general={"hud_deck_type": "x"}, hud_ui={}, screens=(prefs.HUD,), source=config)
    monkeypatch.setattr(config, "apply_appearance", lambda *a, **k: pytest.fail("written twice"))

    settings.follow_change(config, change)
    settings.follow_change(None, change)


def test_only_card_keys_of_hud_ui_are_accepted(config) -> None:
    with pytest.raises(ValueError, match="not a card setting"):
        config.apply_appearance({}, {"stat_range": "S"})


def test_the_draft_owns_only_card_and_skin_keys() -> None:
    assert set(settings.GENERAL_KEYS) == {
        *(f"{screen}_deck_type" for screen in prefs.SCREENS),
        *(f"{screen}_card_back" for screen in prefs.SCREENS),
        prefs.SHARE_ATTR,
        skins.SKIN_ATTR,
    }
