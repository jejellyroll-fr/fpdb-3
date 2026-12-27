"""Window geometry in separate Qt processes, with synthetic tournament data."""

import argparse
import builtins
import gettext
import io
import json
import multiprocessing
import os
import traceback
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]


def probe(width, height, language, cycle=False):  # noqa: C901, PLR0915
    from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QPushButton, QSlider

    from fpdb_3_legacy import i18n_compile
    from fpdb_3_legacy.replay_chip_graph import ChipGraphWindow
    from fpdb_3_legacy.replay_chip_series import ChipSeries

    if language == "fr":
        messages = i18n_compile.parse_po(ROOT / "locale/fpdb-fr_FR.po")
        builtins._ = gettext.GNUTranslations(io.BytesIO(i18n_compile.generate_mo(messages))).gettext
    else:
        builtins._ = lambda value: value
    app = QApplication([])
    series = ChipSeries("Alice", (101, 102, 103), (1, 2, 3), (1000.0, 1100.0, 1200.0), (1500.0,) * 3, (2500.0,) * 3)
    window = ChipGraphWindow(series)
    hint = window.findChild(QLabel, "chipGraphHint")
    assert hint.text().startswith("Cliquez" if language == "fr" else "Click a point")
    assert window.pin_box.text() == ("Garder au premier plan" if language == "fr" else "Pin on top")
    window.resize(width, height)
    window.show()
    app.processEvents()
    window.resize(width, height)

    def settle():
        for _ in range(12):
            app.processEvents()
            window.layout().activate()

    def check(w, h):
        settle()
        assert (window.width(), window.height()) == (w, h), (window.size(), w, h)
        widgets = [hint, window.options, window.plot, window.controls, window.hover_label]
        rects = [widget.geometry() for widget in widgets]
        for i, rect in enumerate(rects):
            assert window.rect().contains(rect), rect
            assert all(not rect.intersects(other) for other in rects[i + 1 :]), rects
        assert window.plot.width() >= 120 and window.plot.height() >= 100, window.plot.geometry()
        assert hint.height() >= hint.heightForWidth(hint.width())
        for cls in (QCheckBox, QPushButton, QSlider):
            for widget in window.findChildren(cls):
                if widget.isVisible():
                    rect = widget.rect().translated(widget.mapTo(window, widget.rect().topLeft()))
                    assert window.rect().contains(rect), rect
                    assert widget.width() >= widget.minimumSizeHint().width(), widget
        for group in (window.options, window.controls):
            children = [w.geometry() for w in group.items if w.isVisible()]
            for i, rect in enumerate(children):
                assert group.rect().contains(rect), (rect, group.rect())
                assert all(not rect.intersects(other) for other in children[i + 1 :]), children
        return {
            "size": [w, h],
            "plot": [window.plot.width(), window.plot.height()],
            "dpr": window.devicePixelRatioF(),
            "platform": app.platformName(),
            "hint": [hint.width(), hint.height()],
            "rows": [window.options._columns, window.controls._columns],
        }

    settle()
    screen = window.screen().availableGeometry().size()
    if (window.width(), window.height()) != (width, height) and (width > screen.width() or height > screen.height()):
        result = {
            "constrained": True,
            "actual": [window.width(), window.height()],
            "screen": [screen.width(), screen.height()],
            "dpr": window.devicePixelRatioF(),
        }
        window.close()
        return result
    result = check(width, height)
    if os.environ.get("FPDB_GRAPH_EVIDENCE") and (width, height, language) == (520, 320, "fr"):
        window.grab().save(str(Path(os.environ["FPDB_GRAPH_EVIDENCE"]) / "graph-fr-520.png"))
    if cycle:
        window.resize(1100, 640)
        check(1100, 640)
        window.resize(520, 320)
        check(520, 320)
        original_hint = hint.text()
        hint.setText("Une instruction particulièrement longue pour vérifier le retour à la ligne. " * 4)
        check(520, 320)
        hint.setText(original_hint)
        window.resize(1100, 640)
        check(1100, 640)
    window.close()
    return result


def _probe_worker(connection, w, h, lang, cycle):
    try:
        connection.send((True, probe(w, h, lang, cycle)))
    except Exception:
        connection.send((False, traceback.format_exc()))
    finally:
        connection.close()


def run_probe(w, h, lang, scale, cycle=False):
    env = {
        "QT_QPA_PLATFORM": os.environ.get("FPDB_QT_BACKEND", "offscreen"),
        "QT_SCALE_FACTOR": str(scale),
        "QT_SCALE_FACTOR_ROUNDING_POLICY": "PassThrough",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    context = multiprocessing.get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_probe_worker, args=(sender, w, h, lang, cycle))
    try:
        # The child inherits the scale before it creates QApplication.
        with patch.dict(os.environ, env):
            process.start()
        sender.close()
        assert receiver.poll(60), "Qt probe timed out"
        ok, result = receiver.recv()
        process.join(10)
        assert process.exitcode == 0 and ok, result
        return result
    finally:
        receiver.close()
        sender.close()
        if process.is_alive():
            process.terminate()
            process.join()


@pytest.fixture(scope="module")
def base_dpr():
    return run_probe(520, 320, "en", 1)["dpr"]


@pytest.mark.qt
@pytest.mark.parametrize("size", [(520, 320), (800, 500), (1100, 640)])
@pytest.mark.parametrize("lang", ["en", "fr"])
@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
def test_graph_geometry(size, lang, scale, base_dpr):
    result = run_probe(*size, lang, scale)
    if result.get("constrained"):
        pytest.skip(f"Native screen constrains window: {result}")
    assert result["dpr"] / base_dpr == pytest.approx(scale, abs=0.03)


@pytest.mark.qt
def test_resize_cycle_and_long_hint():
    result = run_probe(1100, 640, "fr", 1, True)
    if result.get("constrained"):
        pytest.skip(f"Native screen constrains window: {result}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", nargs=4, required=True)
    w, h, lang, cycle = parser.parse_args().probe
    print(json.dumps(probe(int(w), int(h), lang, bool(int(cycle)))))
