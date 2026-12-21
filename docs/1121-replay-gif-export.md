# #1121 — Replay sharing: animated GIF export (encoder slice)

Status: the self-contained GIF encoder slice is implemented
(`fpdb_3_legacy/replay_gif.py`) with tests (`tests/qt/test_replay_gif.py`).
The share dialog now supplies the sanitized anonymous hand, hero visibility and
cutoff street to the GIF renderer so playback matches the selected decision
preview.

## What this slice delivers

`fpdb_3_legacy/replay_gif.py` exposes one entry point:

```python
export_gif(hand, options, *, directory, filename="replay.gif", progress=None, cancel=None) -> GifResult
```

It renders a bounded frame sequence of a renderable hand offscreen through the
#1115 renderer (`fpdb_3_legacy.replay_render.render_frame_image`) and encodes
the frames into a single looping GIF written atomically into `directory`.

* **Explicit timing.** `GifOptions.frame_ms` is the per-frame duration and
  `GifOptions.final_hold_ms` is the extra hold added to the final frame only.
  Both are defined in the options, never read from the desktop timer, so equal
  inputs produce a byte-identical GIF.
* **Playback order.** Frames render in increasing index order across
  `[first_frame, last_frame]`; when `last_frame` is unset, export stops before
  the synthetic settlement frame so the selected decision's chips and pot do
  not disappear at the end of playback. The dialog also opens the cutoff street
  and forwards the anonymous hero and card-visibility choice to each render.
* **Memory bounds.** `max_frames` caps the number of frames held at once and
  `max_total_pixels` caps `frames * width * height`; exceeding either refuses
  the export with a `GifExportError` before any file is written.
* **Progress and cancellation.** `progress(completed, total)` fires after each
  frame; `cancel()` aborts with `GifCancelled` and leaves no partial file.
* **Atomic save.** Bytes go to a temporary `.part` file in the target directory
  and are moved into place with `os.replace`; a write failure or cancellation
  removes the temporary file.

## Dependency boundary

This slice consumes exactly one delivered layer: **#1115**
(`fpdb_3_legacy.replay_render`). It imports nothing from the sharing-owned
modules. The following are deliberately *out of scope* here and remain with
their owners:

* **#1113 / #1111 sanitization** (`replay_prefix`, `replay_share`): *which*
  frames are public and anonymous. `export_gif` renders whatever renderable
  hand it is given; a caller that wants an anonymous spot passes the anonymous
  hand built by the sharing layer (for example
  `fpdb_3_legacy.replay_png.build_spot_hand`) and a range that stops before the
  decision.
* **#1118 share-dialog wiring** (`hand_share_dialog`): the UI passes its
  already-sanitized prefix, selected street, hero alias and visibility option.
  This module instantiates no widget and touches no dialog.
* **Optional video encoding**: the issue asks to *evaluate* video codec
  packaging and licensing before enabling video. That evaluation is not done
  here; only GIF is implemented.

## Optional encoder, out of the default playback path

GIF encoding uses **Pillow**, imported lazily inside `export_gif`. Importing
`replay_gif` and running the default playback path never import the encoder. If
Pillow is unavailable the export raises `GifEncoderUnavailable` with a clear
message. Pillow is already a declared dependency for the build, so on a normal
install the encoder is present; the lazy import keeps the feature opt-in and
the failure mode explicit rather than implicit.

## Serial rendering constraint

`render_frame_image` swaps the process-global gettext builtin and the
numeric-format locale for each render — that swap is its determinism guarantee.
Because both are process-wide, a multi-frame export holds the module-level
`_RENDER_LOCK` across the **whole** sequence: concurrent exports queue rather
than interleave, and the calling thread must be the GUI thread (Qt resources are
created there; `Deck` enforces it). A single lock shared by every exporter
(moved into `replay_render`) would be the ideal future refactor; until then each
export module serializes its own requests, the same pattern
`fpdb_3_legacy.replay_png` documents.

## Packaging — Windows / macOS / Linux

GIF encoding is **pure Python (Pillow)** with no platform codecs, native
extensions, or external processes, so the export behaves identically on
Windows, macOS and Linux. There is no platform-specific encoder to ship and no
"unsupported platform" case for GIF itself; the platform-sensitive concern
applies to the optional *video* path (platform codecs/licensing), which is out
of scope. The rendered frames come from the same offscreen Qt path on every
platform.

## Size and performance

* **Frame size.** Default `640x400` at `dpr=1.0`; callers choose
  `logical_width`/`logical_height`/`dpr`. Smaller frames produce smaller GIFs.
* **Memory.** Bounded by `max_frames` (default 48) and `max_total_pixels`
  (default 32,000,000). Frames are held as RGB images until encoding, so peak
  memory scales with `min(max_frames, range length) * width * height * 3` bytes
  plus one in-flight `QImage`.
* **Observed (offscreen, this machine).** A 4-frame 320x240 export of a cash
  hand produced a ~78 KB GIF; a 29-frame hand renders in a few seconds at small
  sizes. Real numbers vary with frame count, size and hand length; the bounds
  above are the guarantee, not these measurements.
* **Determinism.** Equal inputs render byte-identical frames and encode a
  byte-identical GIF (`optimize=False`, no timestamps), pinned by
  `test_equal_inputs_produce_byte_identical_gif`.

## Not verified

* **Real windowing-system playback.** All rendering and encoding ran offscreen
  (`QT_QPA_PLATFORM=offscreen`); playback of the produced GIF in a real desktop
  viewer on a physical display was not exercised.
* **Physical-display colour/legibility.** "Legible cards and colours" is
  asserted structurally (distinct-colour count, non-blank frames, correct
  dimensions), not by eye on a physical monitor.
* **Video encoding.** Not implemented (evaluation only, per the issue).
