# Reading a guide inside fpdb

The Help Center's first slice ([#1127](https://github.com/jejellyroll-fr/fpdb-3/issues/1127),
epic [#1126](https://github.com/jejellyroll-fr/fpdb-3/issues/1126)): a guide from `docs/` opens in a
window of its own, beside the screen that asked for it, and is read there. No
browser engine, no Node, no JavaScript, no network.

`fpdb_3_legacy/help_links.py` still answers *which* guide belongs to which screen,
and stays importable without Qt; `fpdb_3_legacy/help_reader.py` is the window that
shows it. Nothing in the reader restates the table, and nothing in the table knows
what a widget is.

## What a guide may use

A guide is one Markdown file and the images beside it. It is rendered by Qt's
GitHub-flavoured Markdown importer, so these render as written:

| construct | state |
| --- | --- |
| headings, bold, italic, inline code | rendered |
| tables | rendered, and a wide one scrolls with the page |
| lists, nested lists | rendered |
| fenced code blocks | rendered in a monospace font, and selectable for copying |
| inline images | read from the docs directory, see below |
| Unicode, accents, non-Latin scripts | rendered as written |

Images are resolved relative to the file they are named in (`images/x.png` beside
`filters.md`). The loader reads a file only when it is inside the reader's docs
directory and carries an image suffix (`.png`, `.jpg`, `.jpeg`, `.gif`, `.svg`,
`.webp`, `.bmp`). Anything else -- `../` out of the directory, an absolute path, a
`.txt`, a remote URL -- is refused and logged, and the page shows the image's alt
text instead. Qt's own default loader would read whatever local path a document
named; the boundary is the reader's, not Qt's.

Nothing is fetched. A remote image is refused rather than downloaded, and a click
on a remote link is handed to the desktop only because the reader clicked it.

## The window

- **One window, reused.** Pressing Help on three screens leaves one reader behind,
  which replaces its page and comes to the front.
- **Not modal.** It is a window, not a dialog: the filters, the report or the HUD
  editor behind it stay usable, and the guide can be read while working.
- **The keyboard comes back.** Closing the guide, or pressing **Esc** in it,
  re-activates the calling window and returns focus to the widget that had it, so
  a filter can be typed without clicking twice.
- **Reading keys work.** Page Up/Down, Home/End, the arrows and text selection all
  behave as they do in any Qt text view.

## Routing and navigation (#1130)

`help_links.open_help(topic_id)` stays the one entry point every Help button calls.
When a Qt application is running it routes the topic to this reader instead of the
desktop, so a local guide never launches an outside viewer; with no application
(headless tests, scripts) it keeps the injectable opener contract, and the opener
is a plain string-URL callable the reader adapts to its own `QUrl` one.

Inside the reader a reference into another guide (`b.md`, or `b.md#section-b`)
pages to that guide rather than being logged and dropped. A `#fragment` scrolls to
the heading whose slug matches it, using the same heading-slug rule
[#1129](https://github.com/jejellyroll-fr/fpdb-3/issues/1129) checks. **Back** and
**Forward** buttons (and the standard Back/Forward key sequences) walk the history
and restore the scroll position each page had; **Home** returns to the first guide.
The history is capped, a link to the page already on screen scrolls in place instead
of stacking, and a broken or out-of-directory reference is refused and logged without
blanking the page or reaching the desktop. An unknown topic id answers `False`
without raising. The only action that leaves the application is the explicit
**Read the published guide** button, which goes through the injected opener.

## The navigation tree (#1132)

A collapsible sidebar sits beside the page in a splitter, so a narrow window can
hide it. It is built by `fpdb_3_legacy/help_index.py` from the topic registry and
the Markdown documents -- the registry stays the one source, so a future screen
that adds a topic appears here by editing the registry alone, never by editing
Qt. The five user guides come first, each expandable to its sections; the
developer references reachable from them sit under a collapsible **Reference**
group, which is what distinguishes them from the user guides. A guide whose file
is absent is shown disabled, so an incomplete build still shows the shape of the
catalog, and an empty catalog shows an empty tree rather than failing.

Clicking a guide opens it; clicking a section opens the guide and scrolls to that
heading, reusing the #1130 anchor rule. The selection follows the page: opening a
guide from a screen, or stepping Back/Forward, highlights the matching tree item,
and programmatic selection never re-triggers navigation. The tree takes the
keyboard (arrows to move, Enter to open). "Installed content" is decided by file
existence for now; reading it from the packaged bundle via `BundleResolver` is
the follow-up tracked in [#1224](https://github.com/jejellyroll-fr/fpdb-3/issues/1224).

## When the guide is not there

A build that does not carry the documentation (see
[#1128](https://github.com/jejellyroll-fr/fpdb-3/issues/1128)) shows a page, not a
log line: *This guide is not installed in this build*, naming the file it looked
for, with a **Read the published guide** link to the guide as published. Pressing
it opens the browser, which is the reader's choice; the reader itself never
contacts anything. A guide that is present but cannot be decoded shows the same
kind of page rather than raising into the window that opened Help.

## What a build carries (#1128)

A source checkout reads the guides straight from `docs/`. A packaged build has no
repository, so `fpdb_3_legacy/help_manifest.py` records what a release bundles as
a deterministic manifest -- the application version, the source revision, every
document id, relative path and asset hash -- and `tools/build_help_manifest.py`
stages that manifest plus exactly the files it lists into `build/help/` before
packaging. The walk starts at the five user topics and follows every local
reference, so a developer reference reached *through* a guide ships as a
dependency but is flagged off the landing page, which lists only the topics a
screen's Help button opens. PyOxidizer picks the staged tree up through the
`build/help/**` glob in `pyoxidizer.bzl`; PyInstaller through
`tools/pyinstaller_hooks/hook-fpdb_3_legacy.help_manifest.py`.

At runtime `help_manifest.BundleResolver` finds the bundle from a checkout or a
packaged layout (PyInstaller's `sys._MEIPASS`, PyOxidizer's `Resources`),
independent of the working directory, and answers a topic with its document, its
dependencies and any missing-resource diagnostic. When a guide is not carried,
the explicit online fallback is pinned to the release tag or commit the manifest
recorded, not the moving branch. Run `python tools/build_help_manifest.py
--check` to stage the bundle and confirm every topic resolves from it.

## What is not wired yet

- The reader still resolves its guides from `help_topics.DOCS_DIR`; wiring
  `help_manifest.BundleResolver` into that resolution so a packaged build reads the
  staged bundle is tracked in [#1224](https://github.com/jejellyroll-fr/fpdb-3/issues/1224).
- Mermaid diagrams (#1131), search (#1133) and themes are the remaining P2 slices
  of the epic.

## Checking it

```bash
QT_QPA_PLATFORM=offscreen python -m pytest tests/qt/test_help_reader.py tests/qt/test_help_routing.py tests/qt/test_help_sidebar.py -m "qt and not perf"
python -m pytest tests/test_help_links.py tests/test_help_index.py
```

`tests/fixtures/help/guide.md` is the page those cases read: one of every construct
above, in a file whose wording the user guides are free to change.
