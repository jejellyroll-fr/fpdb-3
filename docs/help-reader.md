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

- The five Help buttons still open the guide in the desktop's Markdown viewer;
  routing them through this reader is [#1130](https://github.com/jejellyroll-fr/fpdb-3/issues/1130).
- Arriving on a section (`filters.md#period`) needs the heading-slug rule
  [#1129](https://github.com/jejellyroll-fr/fpdb-3/issues/1129) checks, and lands
  with #1130. Meanwhile an in-page anchor is handled in place, a reference into
  another guide is logged, and neither replaces the page.
- Mermaid diagrams, search and themes are the P2 slices of the epic.

## Checking it

```bash
QT_QPA_PLATFORM=offscreen python -m pytest tests/qt/test_help_reader.py -m "qt and not perf"
python -m pytest tests/test_help_links.py
```

`tests/fixtures/help/guide.md` is the page those cases read: one of every construct
above, in a file whose wording the user guides are free to change.
