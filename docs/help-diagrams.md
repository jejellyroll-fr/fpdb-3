# Build-time Mermaid diagrams for the help guides (#1131)

The guides in `docs/` are authored in Markdown and may carry fenced Mermaid
blocks. A player machine must never need Node.js, a browser or a Mermaid
runtime, so the fences are rendered to local images **at documentation build
time only**, in a staging directory. Parent epic: #1126; resource contract:
#1128; link validation: #1129.

## The build sequence

```sh
python tools/build_help_diagrams.py          # docs/ -> build/help-staging/ (+ cache)
python tools/build_help_manifest.py --docs build/help-staging   # -> build/help/
```

1. `tools/build_help_diagrams.py` (core: `fpdb_3_legacy/help_diagrams.py`)
   copies the docs tree into `build/help-staging/`, renders every Mermaid fence
   to an image beside the staged page, and rewrites the fence there into an
   `![alt](image)` reference with descriptive alternative text whose Markdown
   metacharacters (`[`, `]`, `\`) are neutralized, so a quoted label carrying
   link syntax cannot disguise a reference and steer the manifest walk away
   from the rendered image. The authoring sources in `docs/` are never
   modified; surrounding links, ordinary code fences and inline code are
   preserved byte for byte.
2. The existing manifest build runs against the staging tree. It already
   collects every image a reached page names, so `help_manifest.py` needs no
   change and the rendered diagrams ship inside the same `build/help/` bundle
   the packagers pick up (#1128).

## Rendering: pinned toolchain, SVG with PNG fallback

- The renderer is `@mermaid-js/mermaid-cli` **pinned to 12.2.0**, installed on
  demand with `npm ci` from the committed lockfile in `tools/mermaid/`
  (every transitive dependency pinned with its integrity hash) into the
  gitignored `build/mermaid-toolchain/`. Nothing is downloaded at player time.
- The browser is discovered from `FPDB_MERMAID_BROWSER` or
  `PUPPETEER_EXECUTABLE_PATH`, then common install locations; with none found,
  puppeteer's own pinned Chromium is downloaded on first use. The browser
  version is part of the cache key.
- **SVG is preferred, PNG is the fallback.** Mermaid files flowchart labels
  into `foreignObject` HTML, which Qt's SVG parser drops (the labels silently
  disappear), so every SVG is validated by `is_qt_compatible_svg` — no
  `foreignObject`, scripts, iframes or external references — and re-rendered as
  PNG when it carries any. Sequence diagrams render as clean SVG text;
  flowcharts typically fall back to PNG. Both load in the reader through
  `QImage` (`GuideBrowser.loadResource`).
- The Mermaid config is pinned in the module (`securityLevel: strict`,
  `htmlLabels: false`, `useMaxWidth: false`, a pinned font stack, white
  background) and written into the toolchain directory at build time.

## Cache and release check

Rendered images are cached in `build/help-diagrams-cache/` under a SHA-256 key
of **the diagram source + the toolchain fingerprint** — CLI, Mermaid, Node and
browser versions, the Mermaid config (theme) and the font stack. An unchanged
build re-renders nothing; editing one diagram re-renders only it; a toolchain,
theme or font change re-renders everything. The cache directory must stay
outside `docs/`: staging refuses a cache equal to or nested within the authoring
tree, which would otherwise write generated images into it and copy them into
staging on later runs.

`python tools/build_help_diagrams.py --check` validates for release that every
fence in `docs/` has a staged page, a referenced image that exists, and a cache
entry matching the current fingerprint; it exits 1 listing each missing or
stale output. A diagram that fails to render aborts the build with the source
page and the diagram text in the error.

## Tests

- `tests/test_help_diagrams.py` — fence discovery (multiple diagrams, Unicode
  labels, tilde fences, a ```mermaid line inside an ordinary code fence,
  unterminated fences), staging isolation and preservation, descriptive alt
  text (including a label carrying Markdown link syntax, verified against the
  real manifest walk), SVG validation and the PNG fallback, cache reuse /
  partial rebuild / fingerprint invalidation, error reporting with source and
  diagram, the release check, and directory guards (staging vs docs, cache vs
  docs). The renderer is a fake: **no Node or browser is needed in ordinary
  Python jobs**.
- `tests/qt/test_help_diagrams_reader.py` — the staged pages open in the real
  `HelpReader`: SVG and PNG diagram images are served, the page paints ink
  (labels, edges, contrast), a missing image is requested but not served, and
  resources outside the staging tree stay refused.
- `FPDB_MERMAID_INTEGRATION=1 python -m pytest tests/test_help_diagrams.py -k
  pinned_toolchain` — opt-in end-to-end run with the real pinned CLI (downloads
  npm packages; not part of the ordinary matrix).

## Limits

- Only ```mermaid and ~~~mermaid fences whose info string is exactly `mermaid`
  are transformed; other diagram tools are out of scope.
- SVG loading in *packaged* builds relies on the Qt SVG image plugin, which the
  application already imports elsewhere (`Deck.py`, `replay_skin_renderer.py`);
  certifying it inside the PyInstaller/PyOxidizer bundles belongs to #1135.
- Theme switching for diagrams (#1134) will add a theme dimension to the
  render config; the cache key already carries the config, so it re-renders
  cleanly.
- No real guide carries a Mermaid fence yet; the synthetic fixture
  (`tests/fixtures/help_diagrams/`) stands in until one does, per the epic.
