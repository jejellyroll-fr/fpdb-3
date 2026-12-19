"""Deck selector tests for issues #1183 and #1187.

The replayer's deck combo must list complete, valid sets only (#1183), show
the deck actually loaded when a stale preference resolves to a fallback, and
— since #1187 — display the localized deck names while keeping the raw id as
the underlying value, and persist a switch as a per-screen override by
default (the shared hud_ui node only when « apply to all screens » is
checked).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QCheckBox, QComboBox

from fpdb_3_legacy import deck_preferences
from fpdb_3_legacy.deck_picker import deck_display_name
from fpdb_3_legacy.GuiReplayer import GuiReplayer

pytestmark = pytest.mark.qt

VALID_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="42" viewBox="0 0 30 42">'
    '<rect width="30" height="42" fill="#ffffff"/></svg>'
)
FACE_TOKENS = ("2", "3", "4", "5", "6", "7", "8", "9", "10", "j", "q", "k", "a")
ALL_SUITS = ("s", "h", "d", "c")


def _make_complete_deck(cards_root: Path, name: str) -> Path:
    deck_dir = cards_root / name
    deck_dir.mkdir(parents=True)
    for suit in ALL_SUITS:
        for token in FACE_TOKENS:
            (deck_dir / f"{suit}_{token}.svg").write_text(VALID_SVG, encoding="utf-8")
    return deck_dir


class _FakeReplayer:  # pylint: disable=invalid-name  # the replayer's own attribute names
    """A minimal stand-in carrying only what the selector methods touch."""

    _available_deck_types = GuiReplayer._available_deck_types
    _populate_deck_selector = GuiReplayer._populate_deck_selector

    def __init__(self, graphics_path: Path, deck_type: str) -> None:
        self.conf = SimpleNamespace(graphics_path=str(graphics_path))
        self.deckType = deck_type
        self.deckTypeCombo = QComboBox()


def _combo_items(combo: QComboBox) -> list[str]:
    return [combo.itemText(i) for i in range(combo.count())]


def _combo_ids(combo: QComboBox) -> list[str]:
    return [combo.itemData(i) for i in range(combo.count())]


class TestAvailableDeckTypes:
    def test_lists_complete_sets_only(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        _make_complete_deck(cards, "bordered")
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        (cards / "backs").mkdir()
        (cards / "readme").mkdir()
        (cards / "faceDeck0.svg").write_text(VALID_SVG, encoding="utf-8")
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        assert replayer._available_deck_types() == ["bordered", "simple"]

    def test_reports_unknown_when_no_set_is_complete(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        replayer = _FakeReplayer(tmp_path / "gfx", "momoko")
        assert replayer._available_deck_types() == ["unknown"]

    def test_missing_artwork_directory_reports_unknown(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        assert replayer._available_deck_types() == ["unknown"]


class TestPopulateDeckSelector:
    def test_stale_preference_shows_the_deck_actually_loaded(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        replayer = _FakeReplayer(tmp_path / "gfx", "momoko")
        replayer._populate_deck_selector()
        assert replayer.deckType == "simple"
        assert replayer.deckTypeCombo.currentData() == "simple"
        assert _combo_ids(replayer.deckTypeCombo) == ["simple"]

    def test_valid_preference_is_kept_and_incomplete_sets_stay_hidden(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        _make_complete_deck(cards, "bordered")
        broken = _make_complete_deck(cards, "momoko")
        (broken / "h_2.svg").unlink()
        replayer = _FakeReplayer(tmp_path / "gfx", "bordered")
        replayer._populate_deck_selector()
        assert replayer.deckType == "bordered"
        assert replayer.deckTypeCombo.currentData() == "bordered"
        assert _combo_ids(replayer.deckTypeCombo) == ["bordered", "simple"]

    def test_no_complete_set_shows_the_unknown_placeholder(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        cards.mkdir(parents=True)
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        replayer._populate_deck_selector()
        assert replayer.deckType == "unknown"
        assert replayer.deckTypeCombo.currentData() == "unknown"
        assert _combo_ids(replayer.deckTypeCombo) == ["unknown"]


class TestComboShowsLocalizedNames:
    """The combo displays the picker's localized names; the raw id is the value (#1187)."""

    def test_items_carry_the_display_name_and_the_raw_id(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        _make_complete_deck(cards, "simple")
        _make_complete_deck(cards, "bordered")
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        replayer._populate_deck_selector()
        assert _combo_ids(replayer.deckTypeCombo) == ["bordered", "simple"]
        assert _combo_items(replayer.deckTypeCombo) == [deck_display_name("bordered"), deck_display_name("simple")]
        assert _combo_items(replayer.deckTypeCombo) != _combo_ids(replayer.deckTypeCombo)  # display ≠ raw id
        assert replayer.deckTypeCombo.currentData() == "simple"
        assert replayer.deckTypeCombo.currentText() == deck_display_name("simple")

    def test_the_placeholder_gets_its_display_name(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a combo box needs an application
        cards = tmp_path / "gfx" / "cards"
        cards.mkdir(parents=True)
        replayer = _FakeReplayer(tmp_path / "gfx", "simple")
        replayer._populate_deck_selector()
        assert _combo_items(replayer.deckTypeCombo) == [deck_display_name("unknown")]
        assert _combo_ids(replayer.deckTypeCombo) == ["unknown"]


def _noop() -> None:
    pass


UNSET = "<unset>"  # records an omitted aspect, distinct from an explicit None (clear)


class _SwitchFake:  # pylint: disable=invalid-name,too-many-instance-attributes  # names mirror GuiReplayer's
    """A stand-in carrying what the switch and its persistence touch.

    The setters model the real Configuration's *state* effects (the
    ``general`` overrides, the shared ``hud_ui`` store, the ``deck_share``
    tokens) so the real ``deck_preferences`` resolver can be run against
    the persisted state, as after a reload. Save counting tracks the
    replayer's explicit ``save()`` calls only; the real setters save
    internally too, which this stand-in does not model.
    """

    _deck_type_changed = GuiReplayer._deck_type_changed
    _persist_deck_choice = GuiReplayer._persist_deck_choice
    _apply_deck_choice = GuiReplayer._apply_deck_choice
    _apply_deck_dialog_choice = GuiReplayer._apply_deck_dialog_choice
    _reset_deck_preferences = GuiReplayer._reset_deck_preferences
    _open_deck_preferences = GuiReplayer._open_deck_preferences

    def __init__(
        self, graphics_path: Path, deck_type: str, with_override_setter: bool = True, with_share_setter: bool = True
    ) -> None:
        self.conf = SimpleNamespace(graphics_path=str(graphics_path), general={})
        self.deckType = deck_type
        self.deckBack = deck_preferences.DEFAULT_BACK
        self.deckShareAll = QCheckBox()
        self.overrides: list[tuple[str, str, str]] = []
        self.shared: list[str] = []
        self.merged: list[dict] = []
        self.shares: list[frozenset[str]] = []
        self.hud_ui: dict[str, str] = {}  # the shared node's stored state
        self.saves = 0
        if with_override_setter:
            self._wire_override_setter()
        self._wire_shared_node_setters()
        if with_share_setter:
            self._wire_share_setter()

        def record_save():
            self.saves += 1

        self.conf.save = record_save
        self.cardImages = None
        self.deck_inst = None  # built by _deck_type_changed
        self.canvas = SimpleNamespace(update=_noop)
        self.window_updates = 0

    def _wire_override_setter(self) -> None:
        """Model set_deck_override: the call is recorded and lands in ``general``."""

        def record_override(screen, face=UNSET, back=UNSET):
            self.overrides.append((screen, face, back))
            for attr, value in ((f"{screen}_deck_type", face), (f"{screen}_card_back", back)):
                if value is UNSET:
                    continue
                if value is None:
                    self.conf.general.pop(attr, None)
                else:
                    self.conf.general[attr] = value

        self.conf.set_deck_override = record_override

    def _wire_shared_node_setters(self) -> None:
        """Model the shared-node setters: calls recorded, state merged into ``hud_ui``."""

        def record_shared(face):
            """Model set_deck_type: the shared node's deck_type, then a save."""
            self.shared.append(face)
            self.hud_ui["deck_type"] = face

        def record_merge(params):
            """Model set_hud_ui_parameters: a merge into the shared node."""
            self.merged.append(dict(params))
            self.hud_ui.update(params)

        self.conf.set_deck_type = record_shared
        self.conf.set_hud_ui_parameters = record_merge
        self.conf.get_hud_ui_parameters = lambda: dict(self.hud_ui)

    def _wire_share_setter(self) -> None:
        """Model set_deck_share/get_deck_share: the tokens land in ``general``."""

        def record_share(tokens):
            names = ",".join(sorted(token.strip() for token in tokens if isinstance(token, str) and token.strip()))
            self.shares.append(frozenset(name for name in names.split(",") if name))
            if names:
                self.conf.general[deck_preferences.SHARE_ATTR] = names
            else:
                self.conf.general.pop(deck_preferences.SHARE_ATTR, None)

        self.conf.set_deck_share = record_share
        self.conf.get_deck_share = lambda: deck_preferences.parse_share(
            self.conf.general.get(deck_preferences.SHARE_ATTR)
        )

    def update(self) -> None:
        self.window_updates += 1

    def _update_deck_preview(self) -> None:
        pass  # the preview itself is tested in test_replayer_deck_preview.py


def _two_decks(tmp_path: Path) -> Path:
    cards = tmp_path / "gfx" / "cards"
    _make_complete_deck(cards, "simple")
    _make_complete_deck(cards, "bordered")
    backs = cards / "backs"
    backs.mkdir()
    for name in ("back03", "back04"):
        (backs / f"{name}.svg").write_text(VALID_SVG, encoding="utf-8")
    return tmp_path / "gfx"


class TestDeckChoicePersistence:
    """Where a combo switch is persisted (#1187): override by default, shared node on opt-in."""

    def test_switch_writes_the_per_screen_override_by_default(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake._deck_type_changed("bordered")
        assert fake.overrides == [(deck_preferences.REPLAYER, "bordered", UNSET)]  # back omitted → untouched
        assert not fake.shared  # the shared hud_ui node is untouched
        assert fake.conf.general["replayer_deck_type"] == "bordered"
        assert fake.deckType == "bordered"
        assert fake.deck_inst.deck_type == "bordered"

    def test_share_all_writes_the_shared_node_and_clears_the_local_override(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.deckShareAll.setChecked(True)
        fake._deck_type_changed("bordered")
        assert fake.shared == ["bordered"]
        assert fake.overrides == [(deck_preferences.REPLAYER, None, UNSET)]  # the local face override is cleared
        assert fake.deck_inst.deck_type == "bordered"

    def test_a_conf_without_the_override_setter_keeps_the_shared_path(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple", with_override_setter=False)
        fake._deck_type_changed("bordered")
        assert fake.shared == ["bordered"]
        assert not fake.overrides

    def test_share_all_without_a_shared_write_path_falls_back_to_the_override(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """A duck-typed conf with no shared setter must not lose the choice (#1187).

        With « apply to all screens » checked but neither ``set_deck_type``
        nor ``set_hud_ui_parameters`` available, the share-all branch has
        nowhere to write: the choice falls back to the local override instead
        of being cleared and dropped.
        """
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        del fake.conf.set_deck_type
        del fake.conf.set_hud_ui_parameters
        fake.deckShareAll.setChecked(True)
        fake._deck_type_changed("bordered")
        assert fake.overrides == [(deck_preferences.REPLAYER, "bordered", UNSET)]
        assert not fake.shared and not fake.merged
        assert fake.deck_inst.deck_type == "bordered"

    def test_the_back_is_an_independent_aspect(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """Writing the face never disturbs the back (#1187): it re-resolves on its own."""
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.conf.general["replayer_card_back"] = "back03"  # a configured back override
        fake._deck_type_changed("bordered")
        assert fake.overrides == [(deck_preferences.REPLAYER, "bordered", UNSET)]  # face only
        assert fake.conf.general["replayer_card_back"] == "back03"  # untouched
        assert fake.deckBack == "back03"  # the deck is built with the resolved back
        assert fake.deck_inst.card_back == "back03"

    def test_switching_to_the_same_deck_is_a_no_op(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake._deck_type_changed("simple")
        assert not fake.overrides
        assert not fake.shared


class TestDeckPreferencesDialogWiring:
    """The dialog entry points (#1187): apply face+back, share-all, reset."""

    def test_dialog_choice_writes_face_and_back_overrides(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake._apply_deck_dialog_choice("bordered", "back03")
        assert fake.overrides == [(deck_preferences.REPLAYER, "bordered", "back03")]
        assert not fake.shared and not fake.merged  # per-screen by default
        assert fake.deckType == "bordered" and fake.deckBack == "back03"
        assert fake.deck_inst.deck_type == "bordered"
        assert fake.deck_inst.card_back == "back03"

    def test_dialog_choice_share_all_writes_both_aspects_to_the_shared_node(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.deckShareAll.setChecked(True)
        fake._apply_deck_dialog_choice("bordered", "back03")
        assert fake.overrides == [(deck_preferences.REPLAYER, None, None)]  # both local overrides cleared
        assert fake.merged == [{"deck_type": "bordered", "card_back": "back03"}]  # shared node, both aspects
        assert fake.saves == 1
        assert not fake.shared  # the two-aspect path merges rather than using set_deck_type
        # the back has no native shared inheritance on this screen (unlike
        # the face): the opt-in token is what carries it across a reload
        assert fake.shares == [frozenset({f"{deck_preferences.REPLAYER}.{deck_preferences.BACK}"})]
        assert fake.deck_inst.deck_type == "bordered"
        assert fake.deck_inst.card_back == "back03"

    def test_share_all_dialog_choice_survives_reload_for_the_back(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """Codex P2 on #1278: the applied back must still resolve after a reload.

        Default configuration (no override, no sharing token), « apply to
        all screens » checked, a back picked in the dialog: re-resolving
        from the persisted state alone — what a reopened Replayer does —
        must give the selected back, not the built-in default.
        """
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.deckShareAll.setChecked(True)
        fake._apply_deck_dialog_choice("bordered", "back03")
        choice = deck_preferences.resolve_deck_choice(fake.conf, deck_preferences.REPLAYER)
        assert choice.face == "bordered"
        assert choice.back == "back03"  # not deck_preferences.DEFAULT_BACK

    def test_share_all_then_quick_face_switch_keeps_the_shared_back(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """Codex P2 on #1278: the quick face selector must not revert the back.

        After a share-all dialog apply, switching the face through the
        combo re-resolves the back from the persisted state: it must stay
        the applied back, not fall back to the default.
        """
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.deckShareAll.setChecked(True)
        fake._apply_deck_dialog_choice("bordered", "back03")
        fake._deck_type_changed("simple")  # the quick combo, share-all still checked
        assert fake.deckBack == "back03"
        assert fake.deck_inst.card_back == "back03"
        choice = deck_preferences.resolve_deck_choice(fake.conf, deck_preferences.REPLAYER)
        assert choice.back == "back03"

    def test_share_all_without_share_setters_keeps_the_back_locally(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        """A duck-typed config without the share setters must not lose the back.

        The shared node alone does not reach this screen's back (no
        inheritance token can be written), so the applied back stays as a
        local override instead of being cleared and dropped.
        """
        fake = _SwitchFake(_two_decks(tmp_path), "simple", with_share_setter=False)
        fake.deckShareAll.setChecked(True)
        fake._apply_deck_dialog_choice("bordered", "back03")
        assert fake.overrides == [(deck_preferences.REPLAYER, None, "back03")]  # face cleared, back kept
        assert fake.merged == [{"deck_type": "bordered", "card_back": "back03"}]  # still shared for the others
        choice = deck_preferences.resolve_deck_choice(fake.conf, deck_preferences.REPLAYER)
        assert choice.back == "back03"  # resolved from the kept local override

    def test_reset_clears_the_overrides_and_reresolves(self, qapp, tmp_path) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake.conf.general["replayer_deck_type"] = "bordered"
        fake.conf.general["replayer_card_back"] = "back03"
        shown: list[tuple[str, str]] = []
        dialog = SimpleNamespace(picker=SimpleNamespace(set_choice=lambda face, back: shown.append((face, back))))
        fake._reset_deck_preferences(dialog)
        assert fake.overrides == [(deck_preferences.REPLAYER, None, None)]
        assert "replayer_deck_type" not in fake.conf.general
        assert "replayer_card_back" not in fake.conf.general
        # no override and no share token left → the current behaviour (defaults)
        assert fake.deckType == deck_preferences.DEFAULT_FACE
        assert fake.deck_inst.deck_type == deck_preferences.DEFAULT_FACE
        assert shown == [
            (deck_preferences.DEFAULT_FACE, deck_preferences.DEFAULT_BACK)
        ]  # the dialog shows the re-resolved choice

    def test_open_deck_preferences_builds_and_execs_the_dialog(self, qapp, tmp_path, monkeypatch) -> None:  # pylint: disable=unused-argument  # a pixmap needs an application
        import fpdb_3_legacy.GuiReplayer as replayer_module

        created = []

        class FakeDialog:
            def __init__(self, config, screen, parent=None):
                self.config = config
                self.screen = screen
                self.parent = parent
                self.picker = SimpleNamespace(set_choice=lambda face, back: None)
                self.applied = SimpleNamespace(connect=lambda fn: None)
                self.reset_requested = SimpleNamespace(connect=lambda fn: None)
                self.executed = False
                created.append(self)

            def exec(self):
                self.executed = True

        monkeypatch.setattr(replayer_module, "DeckPickerDialog", FakeDialog)
        fake = _SwitchFake(_two_decks(tmp_path), "simple")
        fake._open_deck_preferences()
        assert len(created) == 1
        dialog = created[0]
        assert dialog.config is fake.conf
        assert dialog.screen == deck_preferences.REPLAYER
        assert dialog.parent is fake
        assert dialog.executed
