"""The research and study label inks read on the grounds they paint (#1151).

The research browser and the study surfaces styled their action, link, chip and
note labels with hardcoded One-Dark hexes that ignore the active theme. Measured
off the declared pairs (the colour each label's own stylesheet carries, against
the ground it paints) before this fix:

* ``light_blue`` (ground ``#e6e6e6``): the amber note ``#e5c07b`` read **1.38:1**,
  the green actions (``+``, ``＋ Add breakdown``, ``▶ Run``, the explorer's
  ``Ready…``) ``#98c379`` read **1.62:1**, the blue links and chip labels
  ``#61afef`` read **1.89:1**, and the red ``✕`` removes ``#e06c75`` read
  **2.56:1** -- all under the 4.5:1 WCAG AA floor.
* ``dark_teal`` (ground ``#31363b``): the same red ``✕`` read **3.82:1**; the
  other literals passed there only because the dark ground flatters them.

The fix lets the theme carry the ink: each site now declares
:func:`fpdb_3_legacy.color_contrast.theme_ink`, the theme's own ``text`` or
``muted_text`` value moved toward black or white only as far as the pane
grounds require, so one widget reads on any pane it is laid into.

What is pinned here is the **declared** pair -- the ink the label's stylesheet
carries (read back off the widget) against its ground -- never an ink sampled
from rendered pixels. Rendered-pixel ink measurement is platform-dependent: on
Ubuntu a small label rasterises as antialiased blends and a near-ground blend
can be sampled as the "ink" (it read 1.00:1 on CI while macOS passed, #1180).
The ground below is the dominant pixel of the label's visible rect, which is a
solid theme fill and therefore renderer-independent; the rendered ink is printed
as a diagnostic only and never raises.
"""

from __future__ import annotations

import re
from collections import Counter
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPalette
from PySide6.QtWidgets import QAbstractButton, QApplication, QLabel

from fpdb_3_legacy import color_contrast
from fpdb_3_legacy.GuiDrillDown import live_workers
from fpdb_3_legacy.GuiResearchBrowser import GuiResearchBrowser, _FilterRow
from fpdb_3_legacy.GuiStudyDashboard import GuiStudyDashboard
from fpdb_3_legacy.GuiStudyExplorer import GuiStudyExplorer
from fpdb_3_legacy.research_studies import builtin_studies
from fpdb_3_legacy.research_study_explorer import StudyExplorerModel
from fpdb_3_legacy.ring_stats.styles import get_theme_palette
from fpdb_3_legacy.ThemeManager import ThemeManager
from tests.helpers import analytics_golden as golden
from tests.helpers.qt_application_state import application_state, switch_theme_like_the_app
from tests.helpers.qt_visual_diagnostics import record_visual_detail

pytestmark = [pytest.mark.qt, pytest.mark.disposes_windows]

#: The two themes every visual review compares (#950): one dark, one light, both shipped.
THEMES = ("dark_teal.xml", "light_blue.xml")

#: What the palette must read for each theme, so a silent ThemeManager fallback
#: (a missing config, an unapplied theme) fails loudly instead of measuring the
#: wrong theme. Verified on the development base this branch was cut from.
PALETTE_IDENTITY = {
    "dark_teal.xml": {"text": "#ffffff", "sidebar": "#2a2f33"},
    "light_blue.xml": {"text": "#555555", "sidebar": "#f4f4f4"},
}

#: The palette roles whose grounds a pane label can sit on: the window, the
#: panels and sidebars laid over it, and the base a scroll viewport paints.
PANE_GROUND_ROLES = ("window", "panel", "surface", "sidebar", "base")

#: The hardcoded One-Dark literals this slice removed. No label may declare them.
OLD_LITERALS = ("#e06c75", "#98c379", "#61afef", "#e5c07b")

#: The audit's owner groups for this surface (#1151): the nearest fpdb class above
#: a label is where its fix would go.
OWNER_NAMES = ("ResponsiveSplitter", "_BreakdownPicker", "_FilterRow")

#: WCAG 2.2 AA, as the audit applies it: 4.5:1 for text, 3:1 for large text and
#: for a control's only glyph.
CONTRAST_TEXT, CONTRAST_LARGE = color_contrast.TEXT_MIN, color_contrast.GRAPHIC_MIN

#: The ink a label's own stylesheet declares, as a #rrggbb string.
_OWN_COLOR = re.compile(r"(?<!-)color:\s*(#[0-9a-fA-F]{6})")


def _hex(colour) -> str:
    """A QColor as a #rrggbb string, so color_contrast can read it."""
    return f"#{colour.red():02x}{colour.green():02x}{colour.blue():02x}"


def _declared_ink(widget) -> str:
    """The ink the widget declares: its own stylesheet's colour, else the resolved palette.

    Renderer-independent -- unlike rendered pixels, which rasterise differently
    on each platform, the declared colour is a pure function of the stylesheets.
    """
    match = _OWN_COLOR.search(widget.styleSheet())
    if match:
        return match.group(1).lower()
    role = QPalette.ColorRole.ButtonText if isinstance(widget, QAbstractButton) else QPalette.ColorRole.WindowText
    return _hex(widget.palette().color(role))


def _pane_grounds(palette: dict[str, str]) -> list[str]:
    """Every ground a pane label can be laid on, from the active theme's palette."""
    return [palette[key] for key in PANE_GROUND_ROLES if palette.get(key)]


def _needed(widget) -> float:
    """The floor the audit applies to this widget's text."""
    text = widget.text().replace("&", "").strip()
    font = widget.font()
    large = font.pointSizeF() >= 18 or (font.bold() and font.pointSizeF() >= 14)
    return CONTRAST_LARGE if large or len(text) < 2 else CONTRAST_TEXT


def _append_registered_ink_sites(sites, owners) -> None:
    """Include every current theme-registered label after a theme refresh."""
    for owner_name, owner in owners:
        for label, role, _extra, _derived in owner._ink_sites:
            sites.append((f"{owner_name} {role} {label.text()!r}", label))


def _owner_name(widget) -> str:
    """The nearest fpdb class above the widget, as the audit attributes it."""
    node = widget
    while node is not None:
        if type(node).__module__.startswith("fpdb_3_legacy"):
            return type(node).__name__
        node = node.parentWidget()
    return ""


def _dominant_ground(image: QImage, widget, root) -> tuple[str, int] | None:
    """The ground behind the widget's text: the dominant pixel of its visible rect.

    A solid theme fill, so renderer-independent. ``None`` when the visible rect
    is a sliver (a label scrolled out behind a sibling measures its clip, not
    its ground -- the artefact that produced phantom findings in the audit).
    Returns the ground and how many pixels differ from it (the painted glyphs).
    """
    visible = widget.visibleRegion().boundingRect()
    if visible.width() < 4 or visible.height() < 4:
        return None
    rect = widget.contentsRect() if isinstance(widget, QLabel) else widget.rect()
    top_left = widget.mapTo(root, rect.topLeft())
    region = QRect(top_left, rect.size())
    region = region.intersected(QRect(widget.mapTo(root, visible.topLeft()), visible.size()))
    region = region.intersected(QRect(0, 0, image.width(), image.height()))
    if region.width() < 4 or region.height() < 4:
        return None
    counts = Counter(
        _hex(image.pixelColor(x, y))
        for y in range(region.top(), region.bottom() + 1)
        for x in range(region.left(), region.right() + 1)
    )
    ground, ground_count = counts.most_common(1)[0]
    painted = region.width() * region.height() - ground_count
    return ground, painted


@pytest.fixture(scope="module")
def research_db(tmp_path_factory):
    """The golden-corpus database the other research browser tests build on."""
    tmp = tmp_path_factory.mktemp("research-label-contrast")
    config = golden.build_config(tmp)
    from fpdb_3_legacy.Database import Database
    from fpdb_3_legacy.Importer import Importer

    db = Database(config)
    db.recreate_tables()
    importer = Importer(caller=None, settings={"testData": False, "threads": 1}, config=config, sql=None)
    importer.database = db
    for path in golden.golden_files():
        importer.addImportFile(str(path), "PokerStars")
    importer.runImport()
    _MODULE_STATE.append(importer)
    return db


_MODULE_STATE: list[object] = []


@pytest.fixture
def themed():
    """The application on each bundled theme in turn, put back as it was found."""
    with application_state():
        yield ThemeManager()


@pytest.fixture
def browser_surface(themed, qtbot, research_db, request):
    """A real offscreen research browser built under the parametrized theme.

    The theme is applied *before* construction because the inks are computed from
    the active palette at build time, as the application computes them.
    """
    theme = request.param
    themed.set_qt_material_theme(theme, QApplication.instance())
    palette = get_theme_palette()
    for role, expected in PALETTE_IDENTITY[theme].items():
        assert palette.get(role, "").lower() == expected, (
            f"{theme}: the palette read is not the theme asked for ({role}={palette.get(role)!r}, expected {expected!r}); "
            "a silent ThemeManager fallback would measure the wrong theme"
        )
    browser = GuiResearchBrowser(None, None, None, db=research_db)
    qtbot.addWidget(browser)
    return SimpleNamespace(theme=theme, palette=palette, browser=browser)


def _browser_sites(browser: GuiResearchBrowser) -> list[tuple[str, QLabel]]:
    """The labels this slice re-inked, as (name, widget) pairs."""
    sites: list[tuple[str, QLabel]] = [
        ("add_filter_button '+'", browser.add_filter_button),
        ("run_button '▶ Run'", browser.run_button),
        ("stale_note", browser.stale_note),
        ("advanced_link", browser.advanced_link),
        ("breakdown add_button", browser.breakdown_picker.add_button),
    ]
    for row in browser.findChildren(_FilterRow):
        sites.append((f"filter row remove ✕ ({row.name_label.text()!r})", row.remove_button))
    browser.breakdown_picker.set_dimensions(["position", "street"])
    for label in browser.breakdown_picker.findChildren(QLabel):
        if label is browser.breakdown_picker.add_button:
            continue
        sites.append((f"breakdown chip {label.text()!r}", label))
    for index in range(browser.example_layout.count()):
        item = browser.example_layout.itemAt(index)
        if item is not None and item.widget() is not None:
            sites.append((f"example link {item.widget().text()!r}", item.widget()))
    return sites


@pytest.mark.parametrize("browser_surface", THEMES, indirect=True)
def test_reinked_labels_declare_theme_ink_that_clears_every_pane_ground(
    browser_surface, research_db, qtbot, tmp_path, monkeypatch
) -> None:
    """The declared-pair gate for every site this slice fixed, on every pane ground.

    Pure function of the theme files and the stylesheets: identical on every OS.
    Each site's declared ink must clear WCAG AA (4.5:1) on *every* ground the
    widget can paint, not only the one it happens to sit on today, and no site
    may declare one of the removed hardcoded literals.
    """
    theme, palette, browser = browser_surface.theme, browser_surface.palette, browser_surface.browser
    grounds = _pane_grounds(palette)
    sites = _browser_sites(browser)

    explorer = GuiStudyExplorer(registry=builtin_studies(), state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    explorer.study_list.setCurrentRow(0)
    explorer._refresh_selection()
    assert explorer.detail.reason.text(), "the sample explanation must render"
    sites.append(("explorer sample explanation", explorer.detail.reason))
    from dataclasses import replace
    selection = explorer._preview_selection()
    monkeypatch.setattr(explorer, "_preview_selection", lambda: replace(selection, unavailable_reason="Unavailable context"))
    explorer._refresh_selection()
    assert explorer.detail.reason.text() == "Unavailable context"
    assert not explorer.open_button.isEnabled()
    sites.append(("explorer unavailable state", explorer.detail.reason))

    model = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = model.open_study("srp_pfr_ip_flop", remember=False)
    dashboard = GuiStudyDashboard(db=research_db, selection=selection)
    qtbot.addWidget(dashboard)
    sites.append(("dashboard stack_note_label", dashboard.stack_note_label))

    chips = [name for name, _widget in sites if name.startswith("breakdown chip")]
    assert len(chips) >= 4, f"the breakdown chips did not render: {chips}"

    failures = []
    worst = None
    for name, widget in sites:
        ink = _declared_ink(widget)
        if ink in OLD_LITERALS:
            failures.append(f"{name}: still declares the removed literal {ink}")
        for ground in grounds:
            ratio = color_contrast.contrast_ratio(ink, ground)
            if worst is None or ratio < worst[0]:
                worst = (ratio, name, ink, ground)
            if ratio < CONTRAST_TEXT:
                failures.append(
                    f"{name}: declared {ink} on pane ground {ground} = {ratio:.2f}:1, needs {CONTRAST_TEXT}:1"
                )

    assert not failures, f"{theme}: {len(failures)} declared pair(s) under the floor: " + "; ".join(failures)
    assert worst is not None
    ratio, name, ink, ground = worst
    print(
        f"{theme}: worst declared pair over {len(sites)} sites x {len(grounds)} grounds: {name} {ink} on {ground} = {ratio:.2f}:1"
    )


def _walk_owner_groups(browser, owners=OWNER_NAMES) -> tuple[list[str], int, tuple | None]:
    """The audit's walk over the owner groups; returns (failures, measured, worst).

    Every visible, enabled label and button whose nearest fpdb ancestor is one of
    the owner groups must clear the audit's floor against the ground it actually
    paints (the dominant pixel of its visible rect -- a solid theme fill,
    renderer-independent). The rendered ink is not sampled: pixel inks are
    platform-dependent and are printed as a diagnostic only.
    """
    browser.resize(1500, 950)
    browser.show()
    QApplication.processEvents()

    image = browser.grab().toImage().convertToFormat(QImage.Format.Format_RGB32)
    failures = []
    measured = 0
    worst = None
    widgets = [
        w for w in browser.findChildren(QLabel) + browser.findChildren(QAbstractButton) if w.isVisibleTo(browser)
    ]
    for index, widget in enumerate(widgets):
        if not widget.isEnabled() or (owners is not None and _owner_name(widget) not in owners):
            continue
        text = widget.text().replace("&", "").strip()
        if not text or (isinstance(widget, QLabel) and widget.pixmap() is not None and not widget.pixmap().isNull()):
            continue
        sampled = _dominant_ground(image, widget, browser)
        if sampled is None:
            continue
        ground, painted = sampled
        measured += 1
        ink = _declared_ink(widget)
        ratio = color_contrast.contrast_ratio(ink, ground)
        needed = _needed(widget)
        record_visual_detail(
            "contrast",
            f"{type(widget).__name__}#{index}",
            {"minimum_ratio": needed, "minimum_painted_pixels": 1},
            {
                "ratio": round(ratio, 3),
                "foreground": ink,
                "ground": ground,
                "painted_pixels": painted,
            },
        )
        if worst is None or ratio < worst[0]:
            worst = (ratio, text, ink, ground)
        print(
            f"  diagnostic {text[:40]!r}: declared ink {ink} on ground {ground} = {ratio:.2f}:1 (needs {needed}:1, {painted} glyph pixels)"
        )
        if painted < 1:
            failures.append(
                f"{text[:40]!r}: no glyph pixel differs from the ground {ground} -- the label is not painted"
            )
        if ratio + 0.05 < needed:
            failures.append(f"{text[:40]!r}: declared {ink} on {ground} = {ratio:.2f}:1, needs {needed}:1")
    return failures, measured, worst


@pytest.mark.parametrize("browser_surface", THEMES, indirect=True)
def test_every_visible_label_in_the_owner_groups_reads_on_its_ground(browser_surface) -> None:
    """The audit's own walk, gated on declared ink against the measured ground."""
    theme, browser = browser_surface.theme, browser_surface.browser
    browser.breakdown_picker.set_dimensions(["position"])
    theme_id = theme.removesuffix(".xml")
    record_visual_detail(
        "report_variant", "research_label_contrast", {"theme": theme_id}, {"theme": theme_id}
    )
    failures, measured, worst = _walk_owner_groups(browser)

    assert measured > 0, f"{theme}: no label in the owner groups was measurable"
    assert not failures, f"{theme}: {len(failures)} label(s) under the floor: " + "; ".join(failures)
    assert worst is not None
    ratio, text, ink, ground = worst
    print(f"{theme}: worst of {measured} walked labels: {text[:40]!r} declared {ink} on {ground} = {ratio:.2f}:1")


@pytest.mark.parametrize("browser_surface", THEMES, indirect=True)
def test_theme_derived_inks_refresh_on_a_mid_session_theme_switch(
    browser_surface, research_db, qtbot, tmp_path
) -> None:
    """Review P2 (#1316, #1335): every registered ink refreshes on a theme switch.

    The research and study widgets persist across a theme change -- fpdb.pyw::change_theme
    never rebuilds them -- so a widget-local stylesheet written under light_blue keeps
    light_blue's ink after the user switches to dark_teal while the grounds adopt the
    dark theme (Run kept #555555 = 1.64:1 on #31363b, where its old green reached
    6.05:1). Every registered research browser, breakdown, filter row, study
    explorer, and dashboard ink must be re-derived through the app's own sequence.

    Sites are enumerated AFTER the switch -- the labels on screen then, not the
    objects that existed before it -- because a correct refresh rebuilds the breakdown
    chips, and reading the pre-switch chip objects would measure labels that no
    longer exist. The builder-threaded ``muted`` labels and the study explorer's
    ``labelled_field`` captions, previously tracked in #1335, are included too.
    """
    start, browser = browser_surface.theme, browser_surface.browser
    target = next(theme for theme in THEMES if theme != start)

    # Persistent sites, captured before the switch: the labels themselves survive it.
    sites = [
        ("add_filter_button '+'", browser.add_filter_button),
        ("run_button '▶ Run'", browser.run_button),
        ("stale_note", browser.stale_note),
        ("advanced_link", browser.advanced_link),
        ("breakdown add_button", browser.breakdown_picker.add_button),
    ]
    for row in browser.findChildren(_FilterRow):
        sites.append((f"filter row remove ✕ ({row.name_label.text()!r})", row.remove_button))

    explorer = GuiStudyExplorer(registry=builtin_studies(), state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    explorer.study_list.setCurrentRow(0)
    explorer._refresh_selection()
    sites.append(("explorer availability", explorer.detail.reason))

    model = StudyExplorerModel(builtin_studies(), tmp_path / "history.json")
    selection = model.open_study("srp_pfr_ip_flop", remember=False)
    dashboard = GuiStudyDashboard(db=research_db, selection=selection)
    qtbot.addWidget(dashboard)
    sites.append(("dashboard stack_note_label", dashboard.stack_note_label))

    owners = [
        ("research browser", browser),
        ("breakdown picker", browser.breakdown_picker),
        ("study explorer", explorer),
        ("study explorer detail", explorer.detail),
        ("study dashboard", dashboard),
    ]
    owners.extend((f"filter row {row.name_label.text()!r}", row) for row in browser.findChildren(_FilterRow))
    registered_ids = {id(label) for _owner_name, owner in owners for label, _role, _extra, _derived in owner._ink_sites}
    research_captures = [
        browser.view_question,
        browser.summary_label,
        browser.preset_note,
        browser.cancel_button,
        browser.help_button,
        browser.save_preset_button,
        browser.delete_preset_button,
        browser.elapsed_label,
        browser.result_note,
        browser.drill_title,
        browser.drill_note,
        explorer.detail.breadcrumb,
        explorer.detail.context,
        explorer.detail.minimum,
        dashboard.breadcrumb_label,
        dashboard.context_label,
    ]
    research_captures.extend(label for label in browser.findChildren(QLabel) if label.text() in {"View", "Filters"})
    missing = [label.text() for label in research_captures if id(label) not in registered_ids]
    assert not missing, f"theme-built labels are not registered for refresh: {missing}"
    assert explorer.game_combo.accessibleName() == "Game"
    assert explorer.format_combo.accessibleName() == "Format"
    assert all(widget.accessibleName() for widget in (
        explorer.table_combo, explorer.subject_combo, explorer.player_edit,
        explorer.stake_min_edit, explorer.stake_max_edit, explorer.date_from_edit, explorer.date_to_edit,
    ))
    assert {label for label, *_ in explorer.detail._ink_sites} >= {
        explorer.detail.breadcrumb, explorer.detail.context, explorer.detail.minimum, explorer.detail.reason,
    }

    # Chips and example links exist under the start theme; the switch must re-ink them.
    browser.breakdown_picker.set_dimensions(["position", "street"])
    run_ink_before = _declared_ink(browser.run_button)
    switch_theme_like_the_app(target)

    palette = get_theme_palette()
    for role, expected in PALETTE_IDENTITY[target].items():
        assert palette.get(role, "").lower() == expected, f"the switch did not apply {target}"
    grounds = _pane_grounds(palette)

    # What is on screen after the switch: the current chips and example links.
    for label in browser.breakdown_picker.findChildren(QLabel):
        if label is not browser.breakdown_picker.add_button:
            sites.append((f"breakdown chip {label.text()!r}", label))
    for index in range(browser.example_layout.count()):
        item = browser.example_layout.itemAt(index)
        if item is not None and item.widget() is not None:
            sites.append((f"example link {item.widget().text()!r}", item.widget()))

    _append_registered_ink_sites(sites, owners)

    failures = []
    for name, label in sites:
        ink = _declared_ink(label)
        for ground in grounds:
            ratio = color_contrast.contrast_ratio(ink, ground)
            if ratio < CONTRAST_TEXT:
                failures.append(
                    f"{name}: ink {ink} on {target} ground {ground} = {ratio:.2f}:1, needs {CONTRAST_TEXT}:1"
                )
    assert _declared_ink(browser.run_button) != run_ink_before, (
        f"run_button kept its build-time ink {run_ink_before}: no refresh happened on the switch to {target}"
    )
    assert not failures, f"{start} -> {target}: {len(failures)} stale ink(s): " + "; ".join(failures)


def _self_inked(root) -> list[tuple[str, QLabel | QAbstractButton]]:
    """Every descendant whose own stylesheet writes a colour, hidden ones included.

    Found by walking the tree, not from the ``_ink_sites`` registries: a label that
    nobody registered is exactly the defect (#1335), and a registry cannot report it.
    """
    widgets = root.findChildren(QLabel) + root.findChildren(QAbstractButton)
    return [
        (f"{_owner_name(widget)} {widget.text()[:40]!r}", widget)
        for widget in widgets
        if _OWN_COLOR.search(widget.styleSheet())
    ]


def _assert_inks_read_on(target: str, roots) -> None:
    """No self-inked descendant of ``roots`` is under the text floor on ``target``."""
    palette = get_theme_palette()
    for role, expected in PALETTE_IDENTITY[target].items():
        assert palette.get(role, "").lower() == expected, f"the switch did not apply {target}"
    failures = []
    for root in roots:
        for name, widget in _self_inked(root):
            ink = _declared_ink(widget)
            ratio, ground = min((color_contrast.contrast_ratio(ink, g), g) for g in _pane_grounds(palette))
            if ratio < CONTRAST_TEXT:
                failures.append(f"{type(root).__name__} > {name}: {ink} on {ground} = {ratio:.2f}:1")
    assert not failures, f"{target}: {len(failures)} stale ink(s): " + "; ".join(failures)


def _table_text(table) -> list[list[str]]:
    return [
        [table.item(row, column).text() if table.item(row, column) else "" for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


@pytest.fixture
def populated_screens(browser_surface, research_db, qtbot, tmp_path):
    """The three screens with a question asked, a row drilled and a variable set."""
    browser = browser_surface.browser
    browser.metric_combo.setCurrentIndex(browser.metric_combo.findData("fold_frequency"))
    browser.group_edit.setText("street")
    browser.compare_check.setChecked(True)
    browser.run_query()
    qtbot.waitUntil(lambda: browser._worker is None, timeout=15000)
    row = next(i for i, entry in enumerate(browser._last_result.rows) if entry.hero_opportunities)
    browser.result_table.selectRow(row)
    browser._on_result_clicked(browser.result_table.item(row, 0))
    qtbot.waitUntil(lambda: browser.source_hands.table.rowCount() > 0, timeout=15000)

    explorer = GuiStudyExplorer(registry=builtin_studies(), state_path=tmp_path / "history.json")
    qtbot.addWidget(explorer)
    explorer.study_list.setCurrentRow(1)
    explorer.player_edit.setText("alice")
    explorer.stake_min_edit.setText("2")

    model = StudyExplorerModel(builtin_studies(), tmp_path / "dashboard.json")
    dashboard = GuiStudyDashboard(db=research_db, selection=model.open_study("srp_pfr_ip_flop", remember=False))
    qtbot.addWidget(dashboard)
    dashboard._variable_edits["stake_bb"].setText("2")
    dashboard.variables_section.set_expanded(False)
    qtbot.waitUntil(lambda: "Hero:" in dashboard.sample_label.text(), timeout=15000)
    qtbot.waitUntil(lambda: not any(w.isRunning() for w in live_workers(dashboard._workers)), timeout=15000)
    QApplication.processEvents()
    return SimpleNamespace(theme=browser_surface.theme, browser=browser, explorer=explorer, dashboard=dashboard)


def _functional_state(screens) -> dict[str, object]:
    """What the reader set and what the screens answered: a theme owns none of it."""
    browser, explorer, dashboard = screens.browser, screens.explorer, screens.dashboard
    return {
        "browser preset": browser.current_preset(),
        "browser view": (browser.view_combo.currentIndex(), browser.result_stack.currentIndex()),
        "browser pane": browser.pane_switcher.active(),
        "browser compare": browser.compare_check.isChecked(),
        "browser results": _table_text(browser.result_table),
        "browser selection": sorted({index.row() for index in browser.result_table.selectedIndexes()}),
        "browser hands": _table_text(browser.source_hands.table),
        "browser hand set": browser.source_hands.current_target,
        "explorer study": (explorer.study_list.currentRow(), explorer._selected.id),
        "explorer context": explorer._context_filters(),
        "explorer fold": (explorer.advanced_fields.is_expanded(), explorer.advanced_fields.summary()),
        "dashboard variables": {name: edit.text() for name, edit in dashboard._variable_edits.items()},
        "dashboard fold": (dashboard.variables_section.is_expanded(), dashboard.variables_section.summary()),
        "dashboard panel": (dashboard.model.state.active_panel, dashboard.panel_stack.currentIndex()),
        "dashboard results": _table_text(dashboard._pages["overview"][1]),
        "dashboard sample": dashboard.sample_label.text(),
    }


@pytest.mark.parametrize("browser_surface", THEMES, indirect=True)
def test_every_self_inked_label_follows_a_there_and_back_theme_switch(populated_screens) -> None:
    """#1335: A -> B -> A -> A on the same widgets, sweeping every ink in the tree.

    The registries only know the labels someone registered. The folded sections'
    summaries, the source-hands pane and the study's chart captions were not, and
    kept the old theme's muted grey: 2.03:1 after light -> dark, 1.31:1 after
    dark -> light. The sweep also covers what is hidden at the time of the switch.
    """
    screens = populated_screens
    start = screens.theme
    other = next(theme for theme in THEMES if theme != start)
    roots = (screens.browser, screens.explorer, screens.dashboard)

    # The sweep must see the captions this issue is about, or its silence proves nothing.
    for section in (screens.explorer.advanced_fields, screens.dashboard.variables_section):
        assert section.summary(), "a folded section with nothing to say does not exercise its summary"
        assert any(widget is section._summary for root in roots for _name, widget in _self_inked(root))

    state = _functional_state(screens)
    assert state["browser results"] and state["browser hands"] and state["dashboard results"]
    _assert_inks_read_on(start, roots)
    switch_theme_like_the_app(start)
    styles = [widget.styleSheet() for root in roots for _name, widget in _self_inked(root)]

    switch_theme_like_the_app(other)
    _assert_inks_read_on(other, roots)
    assert _functional_state(screens) == state

    switch_theme_like_the_app(start)
    _assert_inks_read_on(start, roots)
    assert [widget.styleSheet() for root in roots for _name, widget in _self_inked(root)] == styles

    # The same theme again changes nothing, and registers nothing twice.
    registered = [len(root._ink_sites) for root in roots]
    switch_theme_like_the_app(start)
    assert [widget.styleSheet() for root in roots for _name, widget in _self_inked(root)] == styles
    assert [len(root._ink_sites) for root in roots] == registered
    assert _functional_state(screens) == state
