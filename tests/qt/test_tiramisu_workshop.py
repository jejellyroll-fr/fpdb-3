"""The skin workshop: the copy's own check, its drawing, and fpdb with a skin (#1362, #1363)."""

from __future__ import annotations

import json
import sys
import unicodedata
from dataclasses import replace
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

from fpdb_3_legacy.tiramisu import installs, launch, profiles, settings, workshop
from fpdb_3_legacy.tiramisu.workshop_window import WorkshopDialog
from tests.helpers.tiramisu_copies import make_packaged, make_source

pytestmark = [
    pytest.mark.qt,
    pytest.mark.skipif(sys.platform == "win32", reason="the stand-in interpreter is a symbolic link"),
]

REPOSITORY = Path(__file__).resolve().parents[2]
FELT = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 620"><ellipse cx="600" cy="310" rx="600" ry="310" fill="{}"/></svg>'

#: Stands for the copy's tool: says what it was asked, and draws one pixel of the skin's colour.
FAKE_TOOL = """
import base64, json, os, sys
from pathlib import Path
arguments = sys.argv[1:]
output = Path(arguments[arguments.index("--preview") + 1])
print(json.dumps({"argv": arguments, "cwd": os.getcwd(), "data": os.environ["FPDB_DATA_DIR"]}))
if "broken" in arguments[0]:
    sys.exit("no drawing")
output.write_bytes(Path(arguments[0], "drawing.png").read_bytes())
output.with_suffix(".json").write_text(json.dumps({"settings": {}}))
"""


@pytest.fixture(autouse=True)
def alone(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "home").mkdir()
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv(profiles.HOME_ENV, str(tmp_path / "launcher"))


def _source(root: Path, *, tool: bool = True) -> installs.Installation:
    make_source(root)
    if tool:
        package = root / "fpdb_3_legacy"
        (package / "replay_skin_check.py").write_text(FAKE_TOOL, encoding="utf-8")
        (package / "replay_skin_preview.py").write_text(
            'SCENARIOS: dict[str, object] = {"cash-6max": make(1), "tournament-9max": make(2)}\n', encoding="utf-8"
        )
    found = installs.inspect(root)
    assert found is not None
    return found


def _skin(folder: Path, colour: str = "red") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    image = QImage(4, 4, QImage.Format.Format_RGB32)
    image.fill(QColor(colour))
    image.save(str(folder / "drawing.png"))
    return folder


@pytest.fixture
def open_dialog(qtbot, monkeypatch):
    def make(skin: Path | None, *copies: installs.Installation) -> WorkshopDialog:
        chosen = settings.Settings(skin=str(skin or ""))

        def remember(**changes) -> None:
            for name, value in changes.items():
                setattr(chosen, name, value)

        starter = launch.Starter()
        monkeypatch.setattr(
            starter, "_spawn", lambda plan: type("P", (), {"pid": 999999999, "poll": lambda _s: None})()
        )
        made = WorkshopDialog(chosen, starter, remember)
        qtbot.addWidget(made)
        made.offer(list(copies))
        made.show()
        return made

    return make


def _draw(dialog: WorkshopDialog, qtbot) -> dict:
    qtbot.mouseClick(dialog.draw_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(dialog.draw_button.isEnabled, timeout=20_000)
    # Errors are not buffered and come first; the tool's own line is the one in JSON.
    return json.loads(next(line for line in dialog.report.toPlainText().splitlines() if line.startswith("{")))


def test_workshop_windows_keep_separate_comparisons(open_dialog) -> None:
    first = open_dialog(None)
    second = open_dialog(None)

    assert first._output_image != second._output_image


def test_the_copys_own_tool_draws_in_a_test_profile(open_dialog, tmp_path: Path, qtbot) -> None:
    found = _source(tmp_path / "source with spaces")
    skin = _skin(tmp_path / "été skin")
    before = sorted(path.read_bytes() for path in skin.iterdir())
    dialog = open_dialog(skin, found)
    dialog.scenario_box.setCurrentText("tournament-9max")
    dialog.dense_box.setChecked(True)

    told = _draw(dialog, qtbot)

    # macOS hands a program its accents decomposed, and opens the same file with either spelling.
    assert unicodedata.normalize("NFC", told["argv"][0]) == unicodedata.normalize("NFC", str(skin))
    assert told["argv"][told["argv"].index("--scenario") + 1] == "tournament-9max"
    assert told["argv"][told["argv"].index("--dpr") + 1] == "2"
    assert "--against" not in told["argv"], "the built-in table is the default comparison"
    assert told["data"] == str(profiles.profile(workshop.WORKSHOP).data)
    assert not dialog.image.pixmap().isNull()
    assert sorted(path.read_bytes() for path in skin.iterdir()) == before


def test_an_edited_skin_is_drawn_again(open_dialog, tmp_path: Path, qtbot) -> None:
    skin = _skin(tmp_path / "skin", "red")
    dialog = open_dialog(skin, _source(tmp_path / "source"))

    colours = []
    for colour in ("red", "blue"):
        _skin(skin, colour)
        _draw(dialog, qtbot)
        colours.append(dialog.image.pixmap().toImage().pixelColor(1, 1).name())

    assert colours == [QColor("red").name(), QColor("blue").name()]


def test_a_failed_drawing_does_not_show_the_one_before(open_dialog, tmp_path: Path, qtbot) -> None:
    dialog = open_dialog(_skin(tmp_path / "skin"), _source(tmp_path / "source"))
    _draw(dialog, qtbot)
    dialog._remember(skin=str(_skin(tmp_path / "broken")))

    _draw(dialog, qtbot)

    assert dialog.image.pixmap().isNull()
    assert not dialog.save_button.isEnabled()
    assert "could not be drawn" in dialog.message.text()


def test_a_comparison_is_kept_with_how_it_was_made(open_dialog, tmp_path: Path, qtbot, monkeypatch) -> None:
    found = _source(tmp_path / "source")
    dialog = open_dialog(_skin(tmp_path / "skin"), found)
    _draw(dialog, qtbot)
    monkeypatch.setattr(
        "fpdb_3_legacy.tiramisu.workshop_window.QFileDialog.getSaveFileName",
        lambda *_args: (str(tmp_path / "kept"), ""),
    )

    qtbot.mouseClick(dialog.save_button, Qt.MouseButton.LeftButton)

    record = json.loads((tmp_path / "kept.json").read_text(encoding="utf-8"))
    assert (tmp_path / "kept.png").is_file()
    assert record["drawn_by"] == {"build": found.label, "revision": "unknown", "modified": False}
    assert str(tmp_path) not in json.dumps(record)


def test_fpdb_opens_with_the_skin_or_without_any(open_dialog, tmp_path: Path, qtbot, monkeypatch) -> None:
    monkeypatch.setenv(launch.SKIN_ENV, "/home/alice/other-skin")
    skin = _skin(tmp_path / "skin")
    found = _source(tmp_path / "source")

    for button, expected in (("skin_button", str(skin)), ("builtin_button", None)):
        dialog = open_dialog(skin, found)
        qtbot.mouseClick(getattr(dialog, button), Qt.MouseButton.LeftButton)
        plan = dialog._starter.instances[workshop.WORKSHOP].plan
        assert plan.environment.get(launch.SKIN_ENV) == expected
        assert plan.profile == profiles.profile(workshop.WORKSHOP)
        assert "no hands yet" in dialog.message.text()
        assert not dialog.builtin_button.isEnabled()
        assert plan.profile is not None
        (plan.profile.root / "in-use.json").unlink()


def test_the_built_in_table_is_not_faked_by_a_saved_skin(tmp_path: Path) -> None:
    own = profiles.profile(workshop.WORKSHOP)
    own.create()
    (own.data / "HUD_config.xml").write_text('<c><general replayer_skin="pack:x"/></c>', encoding="utf-8")

    with pytest.raises(launch.LaunchRefusedError, match="chosen inside"):
        workshop.plan(_source(tmp_path / "source"), None)


def test_what_cannot_be_done_says_why(open_dialog, tmp_path: Path) -> None:
    packaged = installs.inspect(make_packaged(tmp_path / "build"))
    old = installs.inspect(make_packaged(tmp_path / "old", skin=False))
    assert packaged is not None
    assert old is not None
    assert "packaged build" in workshop.why_not_check(packaged)
    assert "older than the skin check" in workshop.why_not_check(_source(tmp_path / "source", tool=False))
    with pytest.raises(launch.LaunchRefusedError, match="not known to draw table skins"):
        workshop.plan(old, _skin(tmp_path / "skin"))

    dialog = open_dialog(tmp_path / "moved skin", packaged)

    assert "not there any more" in dialog.folder_label.text()
    assert not dialog.draw_button.isEnabled()
    assert not dialog.skin_button.isEnabled()
    assert dialog.builtin_button.isEnabled()


def test_a_skin_is_never_shown_on_the_users_data(tmp_path: Path) -> None:
    with pytest.raises(launch.LaunchRefusedError, match="never on your normal data"):
        launch.plan("release", _source(tmp_path / "source"), skin=_skin(tmp_path / "skin"))


def test_with_this_fpdb_for_real(open_dialog, tmp_path: Path, qtbot) -> None:
    """The real tool, on this source: one changed layer is seen, the same skin twice is identical."""
    found = installs.inspect(REPOSITORY, sys.executable)
    assert found is not None
    green, blue = tmp_path / "green", tmp_path / "blue"
    for folder, colour in ((green, "#1b7a3d"), (blue, "#1b3d7a")):
        folder.mkdir()
        (folder / "table_felt.svg").write_text(FELT.format(colour), encoding="utf-8")
    dialog = open_dialog(blue, found)
    assert set(workshop.scenarios(found)) >= {"cash-6max", "side-pots-10max", "tournament-9max"}

    for other, expected in ((green, "of the pixels differ"), (blue, "identical, pixel for pixel")):
        dialog._other = other
        qtbot.mouseClick(dialog.draw_button, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(dialog.draw_button.isEnabled, timeout=60_000)
        assert expected in dialog.report.toPlainText()
        assert "[ OK ] table_felt.svg" in dialog.report.toPlainText()
        assert not dialog._drawn.isNull()
    assert not (tmp_path / "home" / ".fpdb").exists()


def test_a_comparison_kept_in_the_skin_leaves_its_metadata(tmp_path: Path) -> None:
    """``skin.png`` would have ``skin.json`` beside it, which is the artist's own file."""
    drawn = tmp_path / "comparison.png"
    drawn.write_bytes(b"picture")
    drawn.with_suffix(".json").write_text('{"settings": {}}', encoding="utf-8")
    folder = tmp_path / "art"
    folder.mkdir()
    (folder / "skin.json").write_text('{"felt_shape": "stadium"}', encoding="utf-8")

    workshop.keep(drawn, folder / "skin.png")

    assert (folder / "skin.png").read_bytes() == b"picture"
    assert (folder / "skin.preview.json").read_text(encoding="utf-8") == '{"settings": {}}'
    assert (folder / "skin.json").read_text(encoding="utf-8") == '{"felt_shape": "stadium"}'


#: Stands for the generator of hands: works until it is told to stop.
FAKE_GENERATOR = """
import sys, time
from pathlib import Path
out = Path(sys.argv[sys.argv.index("--out") + 1])
end = time.monotonic() + 30
while not (out / "stop").exists() and time.monotonic() < end:
    time.sleep(0.02)
"""


def _generator(root: Path, server: str = "sqlite") -> installs.Installation:
    found = _source(root)
    (root / "tools").mkdir()
    (root / "tools" / "make_demo_workspace.py").write_text(FAKE_GENERATOR, encoding="utf-8")
    (root / "HUD_config.xml").write_text(
        f'<c><supported_databases><database db_server="{server}" db_name="x"/></supported_databases></c>',
        encoding="utf-8",
    )
    return found


def test_a_tool_keeps_the_profile_while_it_works(open_dialog, tmp_path: Path, qtbot) -> None:
    """Emptying the profiles, or another launcher, would pull the database from under the import."""
    dialog = open_dialog(None, _generator(tmp_path / "source"))
    own = profiles.profile(workshop.WORKSHOP)

    qtbot.mouseClick(dialog.hands_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: own.holder() == dialog.process.processId() != 0, timeout=20_000)
    for attempt in (own.reset, own.lock):
        with pytest.raises(profiles.ProfileError, match="use"):
            attempt()

    (own.data / "stop").touch()
    qtbot.waitUntil(dialog.hands_button.isEnabled, timeout=20_000)
    assert own.holder() is None


def test_a_tool_stopped_with_the_window_frees_the_profile(open_dialog, tmp_path: Path, qtbot) -> None:
    dialog = open_dialog(None, _generator(tmp_path / "source"))
    own = profiles.profile(workshop.WORKSHOP)
    qtbot.mouseClick(dialog.hands_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: own.holder() is not None, timeout=20_000)

    dialog.close()

    assert own.holder() is None


def test_a_tool_that_does_not_start_frees_the_profile(open_dialog, tmp_path: Path, qtbot) -> None:
    found = replace(_source(tmp_path / "source"), interpreter=tmp_path / "gone")
    dialog = open_dialog(_skin(tmp_path / "skin"), found)

    qtbot.mouseClick(dialog.draw_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: "could not be started" in dialog.message.text(), timeout=20_000)

    assert profiles.profile(workshop.WORKSHOP).holder() is None


def test_an_open_fpdb_allows_a_drawing_but_no_new_hands(open_dialog, tmp_path: Path, qtbot) -> None:
    """The artist edits with the replayer open; the import would empty the database it shows."""
    dialog = open_dialog(_skin(tmp_path / "skin"), _generator(tmp_path / "source"))
    own = profiles.profile(workshop.WORKSHOP)
    own.create()
    own.lock()

    _draw(dialog, qtbot)
    assert not dialog.image.pixmap().isNull()
    assert own.holder() is not None, "the drawing did not free what it did not take"

    qtbot.mouseClick(dialog.hands_button, Qt.MouseButton.LeftButton)
    assert "already used" in dialog.message.text()
    assert dialog._then is None


def test_hands_are_not_made_when_a_server_would_be_emptied(open_dialog, tmp_path: Path, qtbot) -> None:
    """The generator of an older copy opens the only database its settings name, and empties it."""
    dialog = open_dialog(None, _generator(tmp_path / "source", "postgresql"))

    qtbot.mouseClick(dialog.hands_button, Qt.MouseButton.LeftButton)

    assert "names no SQLite database" in dialog.message.text()
    assert dialog._then is None
