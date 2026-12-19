"""Offscreen deterministic frame rendering via the shared scene painter (#1115).

``replay_render.render_frame_image`` renders an explicitly selected step of a parsed
hand into a fresh QImage with no visible replayer -- nothing is shown, grabbed or
advanced. These tests pin the acceptance criteria: offscreen non-empty output,
byte-identical determinism for equal inputs, correct dimensions and layer placement at
1x and 2x DPR, desktop parity with the widget's own preparation, size bounds,
cancellation, invalid-index and allocation-failure handling, and time/memory metrics.
"""

# pylint: disable=protected-access,redefined-outer-name  # pytest fixtures and preparation hooks

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import numpy as np
import pytest
from PySide6.QtGui import QImage

from fpdb_3_legacy.GuiReplayer import GuiReplayer
from fpdb_3_legacy.replay_render import (
    RenderCancelled,
    RenderError,
    RenderOptions,
    build_replay_model,
    frame_from_state,
    render_frame_image,
)

pytestmark = [
    pytest.mark.qt,
    pytest.mark.usefixtures("qapp"),
]  # qapp via qtbot; declared here so no test carries an unused parameter

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hands" / "pokerstars" / "holdem"
GFX = str(Path(__file__).resolve().parents[2] / "gfx")


@pytest.fixture
def config(legacy_config, monkeypatch):
    monkeypatch.setattr(legacy_config, "save", lambda *args, **kwargs: None)
    return legacy_config


def _load(qtbot, config, importer, fresh_db, tmp_path, name: str):
    """Parse a fixture hand and return (replayer, hand, states) -- offscreen, not shown."""
    copy = tmp_path / name
    copy.write_bytes((FIXTURES / name).read_bytes())
    importer.addImportFile(str(copy), "PokerStars")
    importer.runImport()
    cursor = fresh_db.get_cursor()
    cursor.execute("SELECT id FROM Hands")
    (hand_id,) = cursor.fetchone()
    replayer = GuiReplayer(config, fresh_db.sql, MagicMock(), [hand_id], db=fresh_db)
    qtbot.addWidget(replayer)
    replayer.play_hand(0)  # load only; never shown, never grabbed
    return replayer, replayer.replay_model.hand, replayer.states


def _options(**overrides) -> RenderOptions:
    base = RenderOptions(logical_width=800, logical_height=600, dpr=1.0, graphics_path=GFX)
    for key, value in overrides.items():
        setattr(base, key, value)
    return base


def _pixels(image: QImage) -> np.ndarray:
    converted = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    width, height = converted.width(), converted.height()
    arr = np.frombuffer(bytes(converted.constBits()), dtype=np.uint8)
    return arr.reshape(height, converted.bytesPerLine())[:, : width * 4].reshape(height, width, 4)


def test_renders_a_frame_offscreen_non_empty(qtbot, config, importer, fresh_db, tmp_path) -> None:
    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    result = render_frame_image(hand, len(states) - 1, _options())

    assert isinstance(result.image, QImage)
    assert not result.image.isNull()
    assert result.image.width() == 800 and result.image.height() == 600
    assert result.frame_count == len(states)
    assert int((_pixels(result.image)[:, :, 3] > 0).sum()) > 0  # the scene actually painted


def test_equal_inputs_render_byte_identical(qtbot, config, importer, fresh_db, tmp_path) -> None:
    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    options = _options()
    first = render_frame_image(hand, len(states) - 1, options)
    second = render_frame_image(hand, len(states) - 1, options)
    assert np.array_equal(_pixels(first.image), _pixels(second.image))


def test_dpr_two_doubles_dimensions_and_stays_deterministic(qtbot, config, importer, fresh_db, tmp_path) -> None:
    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    last = len(states) - 1
    one = render_frame_image(hand, last, _options(dpr=1.0))
    two = render_frame_image(hand, last, _options(dpr=2.0))
    two_again = render_frame_image(hand, last, _options(dpr=2.0))

    assert (one.image.width(), one.image.height()) == (800, 600)
    assert (two.image.width(), two.image.height()) == (1600, 1200)  # 2x physical pixels
    assert int((_pixels(two.image)[:, :, 3] > 0).sum()) > 0
    assert np.array_equal(_pixels(two.image), _pixels(two_again.image))  # deterministic at 2x too
    # Layer placement scales with the DPR: the painted region grows with the image.
    assert int((_pixels(two.image)[:, :, 3] > 0).sum()) > int((_pixels(one.image)[:, :, 3] > 0).sum())


def test_preparation_matches_the_desktop_widget(qtbot, config, importer, fresh_db, tmp_path) -> None:
    """Desktop parity: the headless preparation is identical to the widget's own."""
    for name in ("cash_nl_6max.txt", "run_it_twice.txt", "multi_pot.txt"):
        replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, name)
        mine = build_replay_model(hand, info=replayer._format_hand_info(hand), run_it_streets=replayer._RUN_IT_STREETS)
        assert len(mine.states) == len(states)
        for index, state in enumerate(states):
            assert frame_from_state(hand, state) == replayer._frame_from_state(state), f"{name} frame {index}"


def test_size_bound_rejects_oversized_target(qtbot, config, importer, fresh_db, tmp_path) -> None:
    _replayer, hand, _states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    with pytest.raises(RenderError):
        render_frame_image(hand, 0, _options(logical_width=100_000, logical_height=100_000))


def test_cancellation_aborts_the_render(qtbot, config, importer, fresh_db, tmp_path) -> None:
    _replayer, hand, _states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    with pytest.raises(RenderCancelled):
        render_frame_image(hand, 0, _options(), cancel=lambda: True)


def test_invalid_frame_index_rejected(qtbot, config, importer, fresh_db, tmp_path) -> None:
    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    with pytest.raises(RenderError):
        render_frame_image(hand, len(states), _options())  # one past the last frame
    with pytest.raises(RenderError):
        render_frame_image(hand, -1, _options())


def test_records_time_and_memory(qtbot, config, importer, fresh_db, tmp_path) -> None:
    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    result = render_frame_image(hand, len(states) - 1, _options(dpr=2.0))
    assert result.elapsed_ms > 0
    assert result.memory_bytes == result.image.sizeInBytes()
    assert result.memory_bytes == 1600 * 1200 * 4  # ARGB32 premultiplied at 2x


def test_locale_is_scoped_and_restored(qtbot, config, importer, fresh_db, tmp_path) -> None:
    import builtins

    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    before = getattr(builtins, "_", None)
    result = render_frame_image(hand, len(states) - 1, _options(locale="fr_FR"))
    assert not result.image.isNull()
    # The process-wide gettext builtin is restored after the render.
    assert getattr(builtins, "_", None) is before


def test_empty_graphics_path_resolves_to_bundled_gfx(qtbot, config, importer, fresh_db, tmp_path, monkeypatch) -> None:
    """Default RenderOptions() (empty graphics_path) must render the bundled card art.

    Red on the unfixed base: an empty path makes Deck scan ``./cards`` relative to the
    CWD, yielding the placeholder deck, so the render differs from an explicit
    bundled-path render. Green after the fix: the empty path resolves to the same
    bundled ``gfx/`` and the two renders are byte-identical.
    """
    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    index = len(states) - 1
    # Run from a CWD with no cards/ dir so an empty path cannot accidentally find art.
    monkeypatch.chdir(tmp_path)
    explicit = render_frame_image(hand, index, _options(graphics_path=GFX))
    default = render_frame_image(hand, index, _options(graphics_path=""))
    assert not default.image.isNull()
    assert np.array_equal(_pixels(explicit.image), _pixels(default.image))


def test_format_locale_scoped_to_options_locale(qtbot, config, importer, fresh_db, tmp_path) -> None:
    """Numeric amounts must follow options.locale, not the ambient desktop locale.

    Red on the unfixed base: only the gettext builtin is scoped, so the process-global
    format locale in ``localized_formats`` leaks into stack/bet/pot amounts -- the same
    options render different pixels under different ambient ``set_format_locale``
    values. Green after the fix: the format locale is scoped to options.locale and the
    ambient value is restored, so both renders are byte-identical.
    """
    from fpdb_3_legacy.localized_formats import get_format_locale, set_format_locale

    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    index = len(states) - 1
    options = _options(locale="en")
    ambient = get_format_locale()
    try:
        set_format_locale("en_US")
        under_us = render_frame_image(hand, index, options)
        set_format_locale("fr_FR")
        under_fr = render_frame_image(hand, index, options)
        # The render must restore the ambient format locale it found, not leave its own.
        assert get_format_locale() == "fr_FR"
    finally:
        set_format_locale(ambient)
    # Identical hand + identical options.locale -> byte-identical pixels regardless of
    # the ambient format locale (the determinism guarantee #1115 exists to provide).
    assert np.array_equal(_pixels(under_us.image), _pixels(under_fr.image))


def test_dealer_button_drawn_for_valid_buttonpos(qtbot, config, importer, fresh_db, tmp_path) -> None:
    """A hand with a valid button seat must show the dealer button offscreen.

    Red on the unfixed base: ``dealer_image`` is always None, so the button seat has no
    effect and the two renders are byte-identical. Green after the fix: the dealer image
    is loaded from the resolved graphics path and drawn for the valid button seat only,
    so the two renders differ. ``buttonpos`` feeds only ``SceneOptions.button_seat``,
    never the replay model, so this isolates the dealer-button variable.
    """
    _replayer, hand, states = _load(qtbot, config, importer, fresh_db, tmp_path, "cash_nl_6max.txt")
    index = len(states) - 1
    # A real player seat, read from the frame, so the "with button" case is valid.
    seat = next(iter(states[index].players.values())).seat
    original = getattr(hand, "buttonpos", 0)
    options = _options()
    try:
        hand.buttonpos = seat
        rendered_with = render_frame_image(hand, index, options)
        hand.buttonpos = seat + 1000  # matches no player seat -> no button drawn
        rendered_without = render_frame_image(hand, index, options)
    finally:
        hand.buttonpos = original
    assert not np.array_equal(_pixels(rendered_with.image), _pixels(rendered_without.image))
