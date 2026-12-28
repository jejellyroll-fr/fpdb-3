# Replay sharing as an animated GIF

## Export

The Share dialog exports the selected decision's sanitized prefix. It passes
the hero visibility and amount units used by the PNG preview, and uses the
preview's public header on the final frame. Earlier frames retain their own
street and action context.
The animation ends immediately before the selected action. Playback in the
desktop Replayer and its timer are unchanged.

`export_gif` in `fpdb_3_legacy/replay_gif.py` accepts a renderable hand, explicit
`GifOptions`, a target directory and a plain filename. Callers must sanitize
the hand before sharing it. The encoder writes one full frame at a time with
a local palette. It writes to a temporary file in the destination directory
and atomically replaces the target after a successful encode. Cancellation and
errors remove the temporary file. Progress is reported after each frame.

## Timing and limits

The default duration is 700 ms per frame, with an additional 1400 ms on the
last frame. GIF durations have 10 ms resolution. Durations must be multiples
of 10 ms and the last duration must fit the GIF limit of 655350 ms. Timing is
independent of the desktop playback speed.

Frames are rendered in increasing order. The default range ends before the
synthetic settlement frame. The default caps are 48 encoded frames and
32 million total pixels. Direct API calls exceeding these limits are refused
unless `sample_to_fit` is enabled. The dialog enables sampling for long hands.
Sampling keeps the first and last frames and selects evenly spaced intervening
frames. The result reports the original and encoded frame counts. Each retained
frame keeps its configured duration, so sampling compresses the total playback
time and can omit intermediate actions. Increase the bounds explicitly when
every frame is required and the additional work is acceptable.

Only a bounded number of images and encoded blocks are live at once. The
pixel cap also bounds total render work. Qt images, PNG conversion buffers,
Pillow palettes and compressed blocks add overhead beyond raw RGB pixels.
Rendering must run on the GUI thread. Exports serialize access and reject
same-thread re-entry from progress or cancellation callbacks.

## Installation and packaging

Pillow is loaded only when exporting. For a source installation use the
`replay-gif` extra, for example `pip install '.[replay-gif]'`. A missing Pillow
installation produces a clear refusal. The build extra also includes Pillow.
Pillow contains native extensions, so packaged applications must include its
platform-specific binaries and license notices. PyInstaller's dependency
collection and the GIF plugin should be verified in each release artifact.

* Windows and macOS need wheels or bundled binaries matching the application
  architecture and Python version.
* Linux needs a compatible wheel or a build against the target system's
  libraries. Test the actual distribution and architecture used for releases.
* No external executable or video codec is required for GIF. Unsupported
  installations without Pillow can still use the Replayer and PNG export.

See the [Pillow installation guide](https://pillow.readthedocs.io/en/stable/installation/basic-installation.html),
[platform support](https://pillow.readthedocs.io/en/stable/installation/platform-support.html)
and [Pillow license](https://github.com/python-pillow/Pillow/blob/main/LICENSE).

## Video decision

Video export remains disabled. H.264 in MP4 would improve compatibility and
usually compress motion better, but requires an encoder and an assessment of
patent obligations in the distribution jurisdictions. FFmpeg is mainly LGPL
with optional GPL components such as libx264. Its build configuration and
redistribution obligations must be reviewed for each shipped binary. A PyAV
integration also brings FFmpeg libraries and platform-specific wheels.
Relying on a system FFmpeg executable would require detection, version and
codec checks, subprocess cancellation and a supported installation path.

Before enabling video, select the codec and container, verify licenses and
patent obligations with release counsel, audit binaries and notices for
Windows, macOS and Linux, and benchmark size and encoding time on each
platform. Keep that dependency optional and outside normal playback.

References [FFmpeg licensing](https://www.ffmpeg.org/legal.html) and
[PyAV installation](https://pyav.org/docs/stable/overview/installation.html).

## Local measurements

On macOS, Python 3.13, Qt 6.12.1 and Pillow 13.0.0, an anonymized 640×400
Hold'em prefix with 100 ms frames and a 300 ms final hold produced a 227,451-byte
4-frame GIF in 1.07 s and a 1,078,652-byte 19-frame GIF in 4.14 s. Qt QMovie
opened and advanced both files. Results vary with scene complexity, platform
and hardware. Windows and Linux packaged playback and size remain to be
verified in release artifacts.
