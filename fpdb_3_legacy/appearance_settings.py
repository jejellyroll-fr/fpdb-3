"""The card and table settings as one editable draft (#1820).

Qt-free, like ``deck_preferences`` and ``replay_skin_preferences``: the draft is a
plain value, edited by pure functions, compared with the saved state and written
in one grouped save. The ``Configure → Cards and table`` dialog keeps a single
draft across its sections, so Reset changes only the draft and Cancel, Escape or
closing the window write nothing.

A draft quacks like a configuration for the resolvers: it has ``general``,
``get_hud_ui_parameters()`` and ``graphics_path``. The same precedence code
therefore answers both "what does this screen show now?" and "what would it show
after Apply?", and the screens a change affects are the difference between the
two answers, never a guess.

What is kept apart, on purpose:

* the table skin (felt) is the Replayer's own setting; no card edit touches it
  and no skin edit touches the cards;
* only the keys a draft changed are written, so an unrelated setting edited
  elsewhere in the meantime survives;
* the HUD and the Replayer's faces read the common deck as their current
  behaviour: a common change reaches them unless they have a custom choice, and
  the dialog shows that before Apply, with a way to keep the HUD as it is.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from fpdb_3_legacy import deck_preferences as prefs
from fpdb_3_legacy import replay_skin_preferences as skins

#: The pseudo-screen standing for the Replayer's felt in a list of affected screens.
TABLE = "table"

#: The ``hud_ui`` attributes holding the common deck.
SHARED_KEYS = {prefs.FACE: "deck_type", prefs.BACK: "card_back"}


def override_key(screen: str, aspect: str) -> str:
    """The ``<general>`` attribute of one screen's custom choice for one aspect."""
    return f"{screen}_deck_type" if aspect == prefs.FACE else f"{screen}_card_back"


#: Every ``<general>`` attribute a draft owns. Nothing else is ever written.
GENERAL_KEYS: tuple[str, ...] = (
    *(override_key(screen, aspect) for screen in prefs.SCREENS for aspect in (prefs.FACE, prefs.BACK)),
    prefs.SHARE_ATTR,
    skins.SKIN_ATTR,
)


class AppearanceSaveError(RuntimeError):
    """The draft could not be written; nothing was saved and the draft is intact."""


@dataclass(frozen=True)
class AppearanceDraft:
    """The card and table settings, as stored, with nothing resolved yet.

    ``general`` holds only the :data:`GENERAL_KEYS` that are set. ``shared_face``
    and ``shared_back`` are the common deck as the configuration reports it.
    """

    general: Mapping[str, str] = field(default_factory=dict)
    shared_face: str = ""
    shared_back: str = ""
    graphics_path: str | None = None

    # -- the configuration interface the resolvers read ---------------------------------------------------------------

    def get_hud_ui_parameters(self) -> dict[str, str]:
        params = {}
        if self.shared_face:
            params["deck_type"] = self.shared_face
        if self.shared_back:
            params["card_back"] = self.shared_back
        return params

    # -- what it says -------------------------------------------------------------------------------------------------

    @property
    def skin(self) -> str | None:
        """The saved table skin, None for the built-in table."""
        return skins.saved_skin(self)

    @property
    def share(self) -> frozenset[str]:
        return prefs.parse_share(self.general.get(prefs.SHARE_ATTR))

    def mode(self, screen: str, aspect: str) -> str:
        return prefs.aspect_mode(self, screen, aspect)

    def custom(self, screen: str, aspect: str) -> str | None:
        """The screen's custom choice for ``aspect``, or None."""
        face, back = prefs.parse_override(self.general, screen)
        return face if aspect == prefs.FACE else back

    def effective(self, screen: str, aspect: str) -> prefs.AspectResolution:
        """What ``screen`` shows for ``aspect`` with this draft, and from which level."""
        return prefs.resolve_aspect(self, screen, aspect)

    def shared(self, aspect: str) -> str:
        return self.shared_face if aspect == prefs.FACE else self.shared_back

    def _with_general(self, **changes: str | None) -> AppearanceDraft:
        general = dict(self.general)
        for name, value in changes.items():
            if value:
                general[name] = value
            else:
                general.pop(name, None)
        return replace(self, general=general)


def _clean(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def read_draft(config: Any) -> AppearanceDraft:
    """The settings ``config`` holds now, as a draft. Reads only; writes nothing."""
    general_source = getattr(config, "general", None)
    general_source = general_source if isinstance(general_source, Mapping) else {}
    general = {name: value for name in GENERAL_KEYS if (value := _clean(general_source.get(name)))}
    getter = getattr(config, "get_hud_ui_parameters", None)
    try:
        params = getter() if callable(getter) else {}
    except Exception:  # a broken config must not break the dialog
        params = {}
    params = params if isinstance(params, Mapping) else {}
    graphics_path = getattr(config, "graphics_path", None)
    return AppearanceDraft(
        general=general,
        shared_face=_clean(params.get("deck_type")) or "",
        shared_back=_clean(params.get("card_back")) or "",
        graphics_path=graphics_path if isinstance(graphics_path, str) else None,
    )


# -- edits: each returns a new draft ----------------------------------------------------------------------------------


def with_common(draft: AppearanceDraft, *, face: str | None = None, back: str | None = None) -> AppearanceDraft:
    """The draft with another common face and/or back."""
    return replace(
        draft,
        shared_face=face if face else draft.shared_face,
        shared_back=back if back else draft.shared_back,
    )


def with_mode(
    draft: AppearanceDraft, screen: str, aspect: str, mode: str, custom: str | None = None
) -> AppearanceDraft:
    """The draft with ``screen`` set to ``mode`` for ``aspect``.

    * common: the custom choice is removed and the screen opts into the common
      deck for that aspect (removing the custom choice alone would leave the
      Hand Viewers on their built-in defaults);
    * current: neither a custom choice nor the opt-in;
    * custom: the given name, and the opt-in for that aspect is dropped so the
      stored state says one thing.

    The other aspect is never touched, even when it shares a ``.all`` token.
    """
    if mode not in prefs.MODES:
        raise ValueError(f"unknown mode {mode!r}; expected one of {prefs.MODES}")
    if mode == prefs.MODE_CUSTOM and not custom:
        raise ValueError("a custom choice needs a name")
    tokens = prefs.with_share_token(draft.share, screen, aspect, enabled=mode == prefs.MODE_COMMON)
    return draft._with_general(
        **{
            override_key(screen, aspect): custom if mode == prefs.MODE_CUSTOM else None,
            prefs.SHARE_ATTR: ",".join(sorted(tokens)) or None,
        }
    )


def with_skin(draft: AppearanceDraft, value: str | None) -> AppearanceDraft:
    """The draft with another table skin; None for the built-in table."""
    return draft._with_general(**{skins.SKIN_ATTR: value})


def reset_screen(draft: AppearanceDraft, screen: str) -> AppearanceDraft:
    """The draft with ``screen`` back to its current behaviour, and the built-in table for the Replayer."""
    for aspect in (prefs.FACE, prefs.BACK):
        draft = with_mode(draft, screen, aspect, prefs.MODE_CURRENT)
    if screen == prefs.REPLAYER:
        draft = with_skin(draft, None)
    return draft


def reset_common(draft: AppearanceDraft, saved: AppearanceDraft) -> AppearanceDraft:
    """The draft with the common deck as it is saved."""
    return replace(draft, shared_face=saved.shared_face, shared_back=saved.shared_back)


def keep_screen(draft: AppearanceDraft, saved: AppearanceDraft, screen: str) -> AppearanceDraft:
    """The draft with ``screen`` showing what it shows today, as custom choices.

    Used to keep the HUD's cards when the common deck changes: each aspect the
    draft would change becomes a custom choice holding today's value.
    """
    for aspect in (prefs.FACE, prefs.BACK):
        before = saved.effective(screen, aspect)
        if draft.effective(screen, aspect).value != before.value:
            draft = with_mode(draft, screen, aspect, prefs.MODE_CUSTOM, before.value)
    return draft


def release_screen(draft: AppearanceDraft, saved: AppearanceDraft, screen: str) -> AppearanceDraft:
    """Undo :func:`keep_screen`: the screen's stored setup as it is saved."""
    for aspect in (prefs.FACE, prefs.BACK):
        mode = saved.mode(screen, aspect)
        draft = with_mode(draft, screen, aspect, mode, saved.custom(screen, aspect))
    return draft


# -- comparing a draft with the saved state ---------------------------------------------------------------------------


def affected_screens(saved: AppearanceDraft, draft: AppearanceDraft) -> tuple[str, ...]:
    """The screens whose cards or felt Apply would change on screen, in display order.

    Compared by value: a screen whose setup changes but which keeps showing the
    same cards (keeping the HUD as it is, for example) is not affected.
    """
    screens = [
        screen
        for screen in prefs.SCREENS
        if any(
            saved.effective(screen, aspect).value != draft.effective(screen, aspect).value
            for aspect in (prefs.FACE, prefs.BACK)
        )
    ]
    if saved.skin != draft.skin:
        screens.append(TABLE)
    return tuple(screens)


@dataclass(frozen=True)
class AppearanceChange:
    """What one Apply wrote, for the open views to follow without a restart."""

    general: Mapping[str, str | None]
    hud_ui: Mapping[str, str]
    screens: tuple[str, ...]
    source: Any = None  # the configuration object that was saved

    @property
    def skin_changed(self) -> bool:
        return TABLE in self.screens

    def cards_changed(self, screen: str) -> bool:
        return screen in self.screens


def changed_fields(saved: AppearanceDraft, draft: AppearanceDraft) -> tuple[dict[str, str | None], dict[str, str]]:
    """The ``<general>`` and ``hud_ui`` values Apply must write: only what differs."""
    general = {
        name: draft.general.get(name) for name in GENERAL_KEYS if saved.general.get(name) != draft.general.get(name)
    }
    hud_ui = {
        SHARED_KEYS[aspect]: draft.shared(aspect)
        for aspect in (prefs.FACE, prefs.BACK)
        if draft.shared(aspect) and draft.shared(aspect) != saved.shared(aspect)
    }
    return general, hud_ui


def save_draft(config: Any, saved: AppearanceDraft, draft: AppearanceDraft) -> AppearanceChange | None:
    """Write what the draft changed in one save; None when there is nothing to write.

    A configuration another process wrote since it was read is read again
    first, so the grouped write lands on the latest file and keeps the
    unrelated edits it holds. ``db_selected`` is kept, as the main window pins
    it to the database the session is connected to. Raises
    :class:`AppearanceSaveError` with the memory and the file left as they
    were when the save is not possible.
    """
    general, hud_ui = changed_fields(saved, draft)
    if not general and not hud_ui:
        return None
    writer = getattr(config, "apply_appearance", None)
    if not callable(writer):
        raise AppearanceSaveError("this configuration cannot save card and table settings")
    changed_on_disk = getattr(config, "changed_on_disk", None)
    reload = getattr(config, "reload", None)
    if callable(changed_on_disk) and callable(reload) and changed_on_disk():
        pinned = getattr(config, "db_selected", None)
        if reload() is False:
            raise AppearanceSaveError("the configuration file changed and could not be read again")
        if pinned is not None:
            config.db_selected = pinned
    try:
        writer(general, hud_ui)
    except OSError as exc:
        raise AppearanceSaveError(str(exc)) from exc
    return AppearanceChange(general=general, hud_ui=hud_ui, screens=affected_screens(saved, draft), source=config)


def follow_change(config: Any, change: AppearanceChange) -> None:
    """Bring another open copy of the configuration up to date, without writing the file.

    The main window replaces its configuration object when it reloads, so an
    open Replayer or Hand Viewer can hold an older one. Copying the written
    values into it, memory and document, keeps its view current and keeps its
    own next save from writing the old values back.
    """
    if config is None or config is change.source:
        return
    writer = getattr(config, "apply_appearance", None)
    if callable(writer):
        writer(dict(change.general), dict(change.hud_ui), save=False)
        return
    general = getattr(config, "general", None)
    if isinstance(general, dict):
        for name, value in change.general.items():
            if value is None:
                general.pop(name, None)
            else:
                general[name] = value
