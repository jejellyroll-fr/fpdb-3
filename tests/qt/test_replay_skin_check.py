"""What the skin check tells an artist, and that its preview compares like with like (#1352, #1116)."""

# pylint: disable=redefined-outer-name  # pytest fixtures

from __future__ import annotations

import json
from pathlib import Path

import pytest
from PySide6.QtCore import QRectF
from PySide6.QtGui import QImage

from fpdb_3_legacy import replay_skin_check as check
from fpdb_3_legacy import replay_skin_preview as preview
from fpdb_3_legacy.GuiReplayer import PLAYER_PANEL_HEIGHT, PLAYER_PANEL_WIDTH, build_replay_layout
from fpdb_3_legacy.replay_skin_renderer import LAYER_FILES, LAYER_REFERENCE_SIZES, load_skin_renderer

pytestmark = [pytest.mark.qt, pytest.mark.usefixtures("qapp")]

ELLIPSE_FELT = '<ellipse cx="600" cy="330" rx="590" ry="320" fill="#1f6f3a"/>'
STADIUM_FELT = '<rect x="10" y="10" width="1180" height="640" rx="320" fill="#1f6f3a"/>'
RING = '<ellipse cx="600" cy="330" rx="580" ry="310" fill="none" stroke="#aa7733" stroke-width="30"/>'


def _svg(body: str, box: str = "0 0 1200 660", attributes: str = "") -> str:
    view_box = f'viewBox="{box}"' if box else ""
    return f'<svg xmlns="http://www.w3.org/2000/svg" {view_box} {attributes}>{body}</svg>'


def _skin(folder: Path, metadata: object = None, **layers: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    for name, content in layers.items():
        (folder / f"{name}.svg").write_text(content, encoding="utf-8")
    if metadata is not None:
        text = metadata if isinstance(metadata, str) else json.dumps(metadata)
        (folder / "skin.json").write_text(text, encoding="utf-8")
    return folder


def _messages(report: check.SkinReport, severity: str | None = None) -> str:
    return "\n".join(
        f"{name}: {finding.message}"
        for name, finding in report.all_findings()
        if severity is None or finding.severity == severity
    )


def test_every_layer_has_a_reference_size() -> None:
    assert set(LAYER_REFERENCE_SIZES) == set(LAYER_FILES)


@pytest.mark.parametrize("layer", ["player_frame", "player_active_frame"])
def test_a_seat_reference_has_the_proportions_of_the_seat_panel(layer: str) -> None:
    """A seat drawn on its reference page is not flattened on the replayer's full-size panel."""
    width, height = LAYER_REFERENCE_SIZES[layer]

    assert width / height == pytest.approx(PLAYER_PANEL_WIDTH / PLAYER_PANEL_HEIGHT)


def test_a_seat_on_the_former_page_is_reported_as_stretched(tmp_path: Path) -> None:
    report = check.check_skin(_skin(tmp_path, player_frame=_svg("<rect width='240' height='88'/>", box="0 0 240 88")))

    assert "not the proportions of 368 x 100" in _messages(report, check.WARNING)


def test_a_partial_skin_is_fine(tmp_path: Path) -> None:
    report = check.check_skin(_skin(tmp_path, table_felt=_svg(ELLIPSE_FELT), table_frame=_svg(RING)))

    assert report.usable_layers == ["table_felt", "table_frame"]
    assert set(report.missing_layers) == set(LAYER_FILES) - {"table_felt", "table_frame"}
    assert not list(report.all_findings()), "a missing layer is not a problem to fix"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("<svg this is not xml", "not well-formed XML"),
        ("<html/>", "not an SVG drawing"),
        (_svg("", box="0 0 0 0"), "empty viewBox"),
        ('<!DOCTYPE svg [<!ENTITY a "b">]><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>', "entities"),
    ],
)
def test_one_unusable_layer_beside_a_valid_one(tmp_path: Path, content: str, expected: str) -> None:
    folder = _skin(tmp_path, table_felt=_svg(ELLIPSE_FELT), table_frame=content)

    report = check.check_skin(folder)

    assert report.layers["table_frame"].state == check.UNUSABLE
    assert report.usable_layers == ["table_felt"]
    assert expected in _messages(report, check.ERROR)
    assert all(finding.repair for _name, finding in report.all_findings())


def test_the_check_and_the_replayer_agree_on_what_is_usable(tmp_path: Path) -> None:
    """One definition of a usable layer: a file accepted here and refused there would be worse than no check."""
    folder = _skin(
        tmp_path,
        background=_svg("<rect width='1' height='1'/>", box="0 0 1920 1080"),
        table_felt=_svg(ELLIPSE_FELT),
        table_frame="<svg broken",
        player_frame=_svg("", box="0 0 0 0"),
        tournament_header=_svg("<rect width='10' height='10'/>", box="", attributes='width="680" height="116"'),
    )

    renderer = load_skin_renderer(folder)

    assert renderer is not None
    assert set(check.check_skin(folder).usable_layers) == set(renderer.skin.layers)


def test_mismatched_origins_and_sizes(tmp_path: Path) -> None:
    folder = _skin(tmp_path, table_felt=_svg(ELLIPSE_FELT), table_frame=_svg(RING, box="-40 -20 1200 660"))

    text = _messages(check.check_skin(folder), check.WARNING)

    assert "viewBox starts at -40, -20" in text
    assert "line up only if" in text


def test_another_size_with_the_same_proportions_is_accepted(tmp_path: Path) -> None:
    scaled = _svg('<ellipse cx="300" cy="165" rx="295" ry="160" fill="#1f6f3a"/>', box="0 0 600 330")

    assert not list(check.check_skin(_skin(tmp_path, table_felt=scaled)).all_findings())


def test_other_proportions_are_reported_not_refused(tmp_path: Path) -> None:
    report = check.check_skin(_skin(tmp_path, player_frame=_svg("<rect width='9' height='9'/>", box="0 0 100 100")))

    assert report.layers["player_frame"].state == check.USABLE
    assert "stretched" in _messages(report, check.WARNING)


@pytest.mark.parametrize(
    ("body", "severity", "expected"),
    [
        ('<rect width="9" height="9" fill="url(#gone)"/><rect width="5" height="5"/>', check.ERROR, "#gone"),
        ('<rect width="9" height="9"/><image href="C:/art/me.png" width="9" height="9"/>', check.WARNING, "outside"),
        (
            '<clipPath id="c"><rect width="5" height="5"/></clipPath><rect width="9" height="9" style="clip-path:url(#c)"/>',
            check.WARNING,
            "clipping path",
        ),
        ('<rect width="9" height="9" style="mix-blend-mode:multiply"/>', check.WARNING, "blend mode"),
        (
            '<filter id="f"/><rect width="9" height="9" filter="url(#f)"/><rect width="5" height="5"/>',
            check.WARNING,
            "filter",
        ),
        ('<rect width="9" height="9"/><text>alice</text>', check.WARNING, "contains text"),
        ('<rect width="9" height="9" opacity="0"/>', check.ERROR, "draws nothing"),
    ],
)
def test_what_qt_draws_differently_is_explained(tmp_path: Path, body: str, severity: str, expected: str) -> None:
    report = check.check_skin(_skin(tmp_path, background=_svg(body, box="0 0 1920 1080")))

    assert expected in _messages(report, severity)


def test_an_unused_clip_path_is_not_reported(tmp_path: Path) -> None:
    body = '<defs><clipPath id="c"><rect width="5" height="5"/></clipPath></defs><rect width="900" height="900"/>'

    assert "clipping" not in _messages(check.check_skin(_skin(tmp_path, background=_svg(body, box="0 0 1920 1080"))))


def test_an_image_beside_the_layer_is_seen(tmp_path: Path, monkeypatch) -> None:
    """The replayer finds it from the layer's folder, wherever the check is run from."""
    folder = _skin(tmp_path / "skin", table_felt=_svg('<image href="texture.png" width="1200" height="660"/>'))
    texture = QImage(60, 31, QImage.Format.Format_RGB32)
    texture.fill(0xFF0A5C36)
    assert texture.save(str(folder / "texture.png"))
    (tmp_path / "elsewhere").mkdir()
    monkeypatch.chdir(tmp_path / "elsewhere")

    report = check.check_skin(folder)

    assert not _messages(report, check.ERROR)
    assert "outside the SVG" in _messages(report, check.WARNING)


def test_an_external_file_is_not_named_in_the_report(tmp_path: Path) -> None:
    """The report is meant to be shared: the path of an image on the artist's disk stays out of it."""
    body = '<rect width="9" height="9"/><image href="file:///home/yourname/secret.png" width="9" height="9"/>'

    text = check.format_report(check.check_skin(_skin(tmp_path / "art", background=_svg(body, box="0 0 1920 1080"))))

    assert "yourname" not in text
    assert str(tmp_path) not in text


def test_a_frame_that_hides_the_felt(tmp_path: Path) -> None:
    folder = _skin(tmp_path, table_frame=_svg('<rect width="1200" height="660" fill="#333333"/>'))

    assert "covers the middle" in _messages(check.check_skin(folder), check.WARNING)


@pytest.mark.parametrize(
    ("felt", "metadata", "expected"),
    [
        (STADIUM_FELT, {"felt_shape": "stadium"}, ""),
        (ELLIPSE_FELT, None, ""),
        (STADIUM_FELT, None, 'Set {"felt_shape": "stadium"}'),
        (ELLIPSE_FELT, {"felt_shape": "stadium"}, 'Set {"felt_shape": "ellipse"}'),
    ],
)
def test_the_declared_shape_is_compared_with_the_drawing(tmp_path: Path, felt: str, metadata, expected: str) -> None:
    report = check.check_skin(_skin(tmp_path, metadata, table_felt=_svg(felt)))

    repairs = "\n".join(finding.repair for _name, finding in report.all_findings())
    assert expected in repairs if expected else not repairs


@pytest.mark.parametrize("metadata", ["{not json", "[]", {"felt_shape": "hexagon"}, {"felt_shape": ["stadium"]}])
def test_bad_metadata_is_explained_and_the_layers_kept(tmp_path: Path, metadata) -> None:
    folder = _skin(tmp_path, metadata, table_felt=_svg(ELLIPSE_FELT))

    report = check.check_skin(folder)

    assert "skin.json" in _messages(report, check.ERROR)
    assert report.usable_layers == ["table_felt"]
    assert load_skin_renderer(folder) is not None, "the replayer keeps going too"


def test_a_misspelt_file_name_is_pointed_out(tmp_path: Path) -> None:
    folder = _skin(tmp_path, **{"Table-Felt": _svg(ELLIPSE_FELT)})

    repairs = [finding.repair for finding in check.check_skin(folder).findings]

    assert "Rename it to table_felt.svg." in repairs


def test_a_folder_that_is_not_there(tmp_path: Path) -> None:
    assert check.check_skin(tmp_path / "moved").has(check.ERROR)


def test_the_check_never_writes_to_the_folder(tmp_path: Path) -> None:
    folder = _skin(tmp_path, "{not json", table_felt=_svg(ELLIPSE_FELT), table_frame="<svg broken")
    before = {path.name: path.read_bytes() for path in folder.iterdir()}

    check.check_skin(folder)

    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before


# -- the preview ---------------------------------------------------------------------------------------------


SMALL = preview.CaptureSettings(scenario="cash-6max", width=800, height=600)


@pytest.mark.parametrize("scenario", sorted(preview.SCENARIOS))
def test_every_scenario_renders(scenario: str) -> None:
    capture, frame_index = preview.capture(None, preview.CaptureSettings(scenario=scenario, width=800, height=600))

    assert frame_index > 0
    assert not capture.image.isNull()


def test_identical_inputs_are_identical(monkeypatch, tmp_path: Path) -> None:
    """Also with a developer's skin in the environment: the built-in side is the built-in table."""
    monkeypatch.setenv("FPDB_REPLAY_SKIN", str(_skin(tmp_path, table_felt=_svg(ELLIPSE_FELT))))

    comparison = preview.compare_skins(None, None, SMALL)

    assert comparison.identical
    assert comparison.before.label != comparison.after.label


def test_a_folder_with_no_usable_layer_is_labelled(tmp_path: Path) -> None:
    comparison = preview.compare_skins(None, _skin(tmp_path / "empty"), SMALL)

    assert comparison.identical
    assert "no usable layer" in comparison.after.label


def test_a_single_layer_change_is_seen_where_it_is(tmp_path: Path) -> None:
    stripe = "<rect width='{}' height='88' fill='#ff00ff'/>"
    before = _skin(tmp_path / "a", player_frame=_svg(stripe.format(100), box="0 0 240 88"))
    after = _skin(tmp_path / "b", player_frame=_svg(stripe.format(140), box="0 0 240 88"))

    comparison = preview.compare_skins(before, after, SMALL)

    total = comparison.after.image.width() * comparison.after.image.height()
    assert 0 < comparison.changed_pixels < total * 0.1
    assert comparison.before.layers != comparison.after.layers


def test_an_edited_file_is_read_again(tmp_path: Path) -> None:
    folder = _skin(tmp_path, table_felt=_svg(ELLIPSE_FELT))
    first, _index = preview.capture(folder, SMALL)
    _skin(tmp_path, table_felt=_svg(ELLIPSE_FELT.replace("#1f6f3a", "#6f1f3a")))

    second, _index = preview.capture(folder, SMALL)

    assert first.image != second.image
    assert first.layers != second.layers


def test_the_saved_comparison_can_be_rendered_again(tmp_path: Path) -> None:
    folder = _skin(tmp_path / "art", table_felt=_svg(ELLIPSE_FELT))
    comparison = preview.compare_skins(None, folder, SMALL)

    image_path, record_path = preview.save_comparison(comparison, tmp_path / "out" / "sheet")

    sheet = QImage(str(image_path))
    assert sheet.width() == 2 * 800 + preview.GAP
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["settings"]["scenario"] == "cash-6max"
    assert list(record["after"]["layers"]) == ["table_felt.svg"]
    assert str(tmp_path) not in record_path.read_text(encoding="utf-8")


def test_a_preview_saved_in_the_skin_keeps_its_metadata(tmp_path: Path) -> None:
    """``skin.png`` has ``skin.json`` beside it, which is the skin's own file."""
    folder = _skin(tmp_path, {"felt_shape": "stadium"}, table_felt=_svg(STADIUM_FELT))
    metadata = (folder / "skin.json").read_text(encoding="utf-8")

    for name in ("skin.png", "Skin.PNG"):
        image_path, record_path = preview.save_comparison(preview.compare_skins(None, folder, SMALL), folder / name)
        assert image_path.is_file() and "settings" in json.loads(record_path.read_text(encoding="utf-8"))
        assert (folder / "skin.json").read_text(encoding="utf-8") == metadata


@pytest.mark.parametrize(
    ("frame_box", "reported"),
    [("0 0 600 330", False), ("0 0 2400 1320", False), ("60 60 1200 660", True), ("0 0 1200 700", True)],
)
def test_one_page_at_two_scales_lines_up(tmp_path: Path, frame_box: str, reported: bool) -> None:
    folder = _skin(tmp_path, table_felt=_svg(ELLIPSE_FELT), table_frame=_svg(ELLIPSE_FELT, box=frame_box))

    assert ("line up" in _messages(check.check_skin(folder), check.WARNING)) is reported


@pytest.mark.parametrize("canvas", [(1920, 1080), (1280, 800), (900, 620), (480, 300)])
@pytest.mark.parametrize("layer", ["table_felt", "table_frame"])
def test_the_table_reference_has_the_proportions_of_the_drawn_table(canvas: tuple[int, int], layer: str) -> None:
    """The felt and the frame drawn on their reference page are not stretched into the table rectangle (#1110)."""
    width, height = LAYER_REFERENCE_SIZES[layer]
    table = build_replay_layout(*canvas, ["alice", "bob"], skin_felt=True).table_rect

    assert width / height == pytest.approx(table.width() / table.height())


def test_a_table_on_the_former_page_is_reported_as_stretched(tmp_path: Path) -> None:
    felt = '<ellipse cx="600" cy="310" rx="590" ry="300" fill="#1f6f3a"/>'
    report = check.check_skin(_skin(tmp_path, table_felt=_svg(felt, box="0 0 1200 620")))

    assert "not the proportions of 1200 x 660" in _messages(report, check.WARNING)


@pytest.mark.parametrize("layer", ["table_felt", "table_frame"])
def test_table_viewbox_tolerance_uses_the_same_reference_for_both_layers(layer: str) -> None:
    width, height = LAYER_REFERENCE_SIZES[layer]
    assert not check._view_box_findings(layer, QRectF(0, 0, width * 1.01, height), True)
    findings = check._view_box_findings(layer, QRectF(0, 0, width * 1.03, height), True)
    assert len(findings) == 1 and findings[0].severity == check.WARNING


# -- the command line ----------------------------------------------------------------------------------------


def test_the_command_reports_and_saves(tmp_path: Path, capsys) -> None:
    folder = _skin(tmp_path / "art", table_felt=_svg(ELLIPSE_FELT))

    status = check.main(
        [str(folder), "--preview", str(tmp_path / "p.png"), "--size", "800x600", "--scenario", "cash-6max"]
    )

    output = capsys.readouterr().out
    assert status == 0
    assert "[ OK ] table_felt.svg" in output
    assert "[ -- ] background.svg: not supplied" in output
    assert (tmp_path / "p.png").is_file() and (tmp_path / "p.json").is_file()


def test_the_command_fails_when_something_must_be_fixed(tmp_path: Path, capsys) -> None:
    assert check.main([str(_skin(tmp_path, table_felt="<svg broken"))]) == 1
    assert "[FIX ] table_felt.svg" in capsys.readouterr().out


@pytest.mark.parametrize("size", ["big", "1x1", "99999x10"])
def test_a_bad_size_is_refused(tmp_path: Path, size: str) -> None:
    with pytest.raises(SystemExit):
        check.main([str(tmp_path), "--size", size])
