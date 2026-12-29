"""Animated GIF export of a replay frame sequence (#1121).

Parent epic #1108 (replay sharing). This module encodes a bounded sequence of
replay frames into a single animated GIF -- the epic's first *animated*
deliverable. It consumes exactly one delivered layer:

* #1115 (:mod:`fpdb_3_legacy.replay_render`): each selected frame is rendered
  offscreen through the shared scene painter, byte-identical for equal inputs.

**Dependency boundary.** *Which* frames are sanitized into the sequence -- the
#1113 decision prefix (:mod:`fpdb_3_legacy.replay_prefix`), the #1111
allowlisted public view (:mod:`fpdb_3_legacy.replay_share`), and the #1118
share-dialog wiring (:mod:`fpdb_3_legacy.hand_share_dialog`) -- is deliberately
*not* this module's concern, and those sharing-owned modules are not imported
here. :func:`export_gif` renders whatever renderable hand and frame range it is
given; a caller that wants an anonymous spot passes the anonymous hand built by
the sharing layer (for example :func:`fpdb_3_legacy.replay_png.build_spot_hand`)
and a range that stops before the decision ("exercise mode stops before the
action"). This module instantiates no widget, touches no dialog, and does no
network I/O.

**Serial rendering.** :func:`fpdb_3_legacy.replay_render.render_frame_image`
swaps the process-global gettext builtin and the numeric-format locale for the
duration of a render -- that swap is its determinism guarantee. Both are
process-wide state, so a multi-frame export holds the module-level
``_RENDER_LOCK`` across the *whole* sequence: concurrent export requests queue,
they never interleave, and the calling thread must be the GUI thread (Qt
resources are created there; ``Deck`` enforces it). A single lock shared by
every exporter would be the ideal future refactor (moving it into
``replay_render``); until then each export module serializes its own requests,
the same pattern :mod:`fpdb_3_legacy.replay_png` documents. Do not work around
the lock.

**Optional encoder, out of the default path.** GIF encoding uses Pillow,
imported lazily inside :func:`export_gif`, so importing this module and the
default playback path never import the encoder. If Pillow is unavailable a
clear :class:`GifEncoderUnavailable` is raised. Pillow includes native
extensions that must be packaged for the target platform. Video encoding
remains disabled for the reasons in the accompanying document.
See ``docs/1121-replay-gif-export.md`` for packaging, size and performance.
"""

from __future__ import annotations

import io
import os
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from decimal import Decimal
from pathlib import Path, PureWindowsPath
from typing import Any, Final

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage

from fpdb_3_legacy.replay_render import (
    RenderCancelled,
    RenderError,
    RenderOptions,
    _resolve_colors,  # private import; precedent: replay_png imports _STREET_TITLES from replay_share
    build_replay_model,
    format_hand_info,
    render_frame_image,
)

#: Renders are serialized process-wide: render_frame_image swaps the
#: process-global gettext builtin and format locale (see the module docstring).
#: The lock is held across the whole multi-frame export, not per frame.
_RENDER_LOCK: Final = threading.Lock()
_RENDER_STATE: Final = threading.local()


class GifExportError(ValueError):
    """The GIF export was refused: fail closed, with every reason listed."""

    def __init__(self, reasons: list[str]) -> None:
        super().__init__("; ".join(reasons))
        self.reasons: tuple[str, ...] = tuple(reasons)


class GifEncoderUnavailable(GifExportError):
    """The optional GIF encoder is missing or cannot be loaded."""

    def __init__(self, reasons: list[str], *, kind: str = "missing") -> None:
        super().__init__(reasons)
        self.kind = kind


class GifCancelled(GifExportError):
    """The export was cancelled through the caller's ``cancel`` callback."""


@contextmanager
def _serial_render() -> Iterator[None]:
    """Serialize exports and refuse re-entry from a progress or cancel callback."""
    if getattr(_RENDER_STATE, "active", False):
        raise GifExportError(["a GIF export is already running on this thread"])
    with _RENDER_LOCK:
        _RENDER_STATE.active = True
        try:
            yield
        finally:
            _RENDER_STATE.active = False


@dataclass(frozen=True)
class GifOptions:  # pylint: disable=too-many-instance-attributes  # every export input is an explicit field
    """The explicit inputs for one animated GIF export.

    Every value the pixels and the timing depend on is here, so equal inputs
    produce a byte-identical GIF: the frame range, the per-frame duration and
    the final-frame hold (defined here, never read from the desktop timer), the
    render size/ratio/theme/locale, hero-card visibility, opened streets, and
    the memory bounds.
    """

    first_frame: int = 0
    last_frame: int | None = None  # inclusive; None stops before synthetic settlement
    frame_ms: int = 700  # per-frame duration; the desktop timer is never read
    final_hold_ms: int = 1400  # extra hold added to the final frame only
    logical_width: int = 640
    logical_height: int = 400
    dpr: float = 1.0
    theme: str = "dark_teal.xml"
    locale: str = "en"
    hero_name: str | None = None
    hero_cards_visible: bool = True
    open_streets: tuple[str, ...] = ()
    header_info: str | None = None  # explicit public header line; None derives it from the hand
    big_blind: Decimal | None = None
    max_frames: int = 48  # cap on encoded frames
    max_total_pixels: int = 32_000_000  # work bound: frames * width * height
    sample_to_fit: bool = False  # keep endpoints when a long sequence exceeds the bounds
    final_header_info: str | None = None  # optional public header for the final decision only


@dataclass(frozen=True)
class GifResult:
    """One exported GIF: the written file and its public metrics."""

    path: Path
    filename: str
    frame_count: int
    width: int
    height: int
    total_bytes: int
    elapsed_ms: float
    source_frame_count: int


def _load_pillow() -> Any:
    """Check the image core and GIF encoder before offering an export."""
    try:
        from PIL import (
            Image,
            _imaging,  # noqa: F401 - verify the native extension loads
        )
    except (ImportError, OSError) as error:
        missing = isinstance(error, ModuleNotFoundError) and error.name == "PIL"
        # A None entry in sys.modules also raises ModuleNotFoundError for PIL.
        raise GifEncoderUnavailable(
            ["Pillow is not installed" if missing else "the Pillow native image module could not be loaded"],
            kind="missing" if missing else "native",
        ) from error
    try:
        from PIL import GifImagePlugin  # noqa: F401 - registers the GIF encoder

        if not callable(Image.SAVE_ALL.get("GIF")):
            raise ImportError("GIF encoder was not registered")
    except (ImportError, OSError) as error:
        raise GifEncoderUnavailable(["the Pillow GIF plugin could not be loaded"], kind="plugin") from error
    return Image


def _render_pixel_size(options: GifOptions) -> tuple[int, int]:
    """The physical pixel size the renderer actually allocates for one frame.

    Mirrors :func:`fpdb_3_legacy.replay_render._render_frame_image_impl` exactly
    -- DPR clamped to [0.5, 4.0] and logical dimensions clamped to at least 1 --
    so the memory budget is checked against the pixels *actually allocated*, not
    the raw option values. A ``dpr`` below 0.5 (or above 4.0) would otherwise
    mis-estimate the allocation and let a large export bypass the aggregate pixel
    limit. Keep this in sync with ``_render_frame_image_impl`` if its clamping
    ever changes; ``test_mirror_matches_renderer`` pins the two together.
    """
    dpr = min(max(float(options.dpr), 0.5), 4.0)
    logical_width = max(1, int(options.logical_width))
    logical_height = max(1, int(options.logical_height))
    return int(round(logical_width * dpr)), int(round(logical_height * dpr))


def _resolve_range(options: GifOptions, frame_count: int) -> list[int]:
    """The validated, memory-bounded list of frame indices to render.

    Raises :class:`GifExportError` -- fail closed, with every reason -- when the
    range is invalid or would exceed the memory bounds.
    """
    reasons: list[str] = []
    first = options.first_frame
    # ``build_replay_model`` appends a synthetic settlement frame. It clears
    # committed chips and pots, so the default animation ends on the last
    # decision state instead of showing an artificial disappearance of money.
    last = frame_count - 2 if options.last_frame is None else options.last_frame
    if first < 0:
        reasons.append(f"the first frame {first} is negative")
    if last >= frame_count:
        reasons.append(f"the last frame {last} is past the final frame {frame_count - 1}")
    if first > last:
        reasons.append(f"the first frame {first} is after the last frame {last}")
    if reasons:
        raise GifExportError(reasons)
    count = last - first + 1
    pixel_width, pixel_height = _render_pixel_size(options)
    pixels_per_frame = pixel_width * pixel_height
    capacity = min(options.max_frames, options.max_total_pixels // max(1, pixels_per_frame))
    if options.sample_to_fit and count > capacity:
        if capacity < 2:
            raise GifExportError(["the memory bound cannot hold both ends of the selected sequence"])
        return [first + round(i * (count - 1) / (capacity - 1)) for i in range(capacity)]
    if count > options.max_frames:
        raise GifExportError([f"the {count} selected frames exceed the {options.max_frames}-frame memory bound"])
    if count * pixels_per_frame > options.max_total_pixels:
        raise GifExportError([f"the selected frames exceed the {options.max_total_pixels}-pixel memory bound"])
    return list(range(first, last + 1))


def _frame_to_rgb(image: QImage, background: str, image_module: Any) -> Any:
    """One rendered QImage as an opaque RGB PIL image composited on *background*.

    The renderer fills the target transparent and paints the scene over it, so
    the corners carry alpha; compositing onto the theme background yields a
    clean opaque GIF frame. The QImage round-trips through a lossless PNG buffer
    (the same encoding :class:`fpdb_3_legacy.replay_png.SpotPng` uses); the
    buffer is read out as plain ``bytes`` because PIL cannot read a QBuffer
    directly -- ``QBuffer.read()`` returns a QByteArray, not a bytes object.
    """
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.ReadWrite)
    try:
        if not image.save(buffer, "PNG"):  # type: ignore[call-overload]  # PySide accepts str at runtime
            raise GifExportError(["a rendered frame could not be encoded for the GIF"])
        data = bytes(buffer.data())  # type: ignore[call-overload]  # QByteArray supports the buffer protocol
    finally:
        buffer.close()
    rgba = image_module.open(io.BytesIO(data)).convert("RGBA")
    frame = image_module.new("RGB", rgba.size, background)
    frame.paste(rgba, (0, 0), rgba)  # the RGBA image as its own mask uses its alpha band
    return frame


def _write_gif(
    frames: Iterator[tuple[Any, int]],
    target_dir: Path,
    filename: str,
    cancel: Callable[[], bool] | None,
) -> Path:
    """Encode *frames* to a GIF and move it into place atomically.

    The bytes go to a temporary file in the same directory and are moved into
    place with ``os.replace``, so a reader never sees a partial file. A write
    failure is reported as :class:`GifExportError` and a cancellation as
    :class:`GifCancelled`; in both cases the temporary file is removed.
    """
    _load_pillow()
    from PIL import GifImagePlugin

    try:
        fd, tmp_name = tempfile.mkstemp(dir=target_dir, prefix=".fpdb-gif-", suffix=".part")
    except OSError as error:
        raise GifExportError([f"the GIF could not be written: {error}"]) from error
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            for index, (frame, duration) in enumerate(frames):
                # Encode each complete frame immediately. Local palettes keep
                # the cards and text legible without retaining earlier frames.
                indexed = frame.quantize(colors=256)
                if index == 0:
                    header, _palette = GifImagePlugin.getheader(indexed, info={"loop": 0, "optimize": False})
                    for block in header:
                        handle.write(block)
                for block in GifImagePlugin.getdata(
                    indexed, duration=duration, disposal=2, include_color_table=index > 0
                ):
                    handle.write(block)
            handle.write(b";")  # GIF trailer
            handle.flush()
            os.fsync(handle.fileno())
        if cancel is not None and bool(cancel()):
            raise GifCancelled(["the export was cancelled before the atomic rename"])
        os.replace(tmp, target_dir / filename)
    except GifExportError:
        raise
    except (OSError, ValueError) as error:
        raise GifExportError([f"the GIF could not be written: {error}"]) from error
    finally:
        tmp.unlink(missing_ok=True)
    return target_dir / filename


def export_gif(
    hand: Any,
    options: GifOptions | None = None,
    *,
    directory: str | Path,
    filename: str = "replay.gif",
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> GifResult:
    """Render a bounded frame sequence of *hand* into one animated GIF (#1121).

    Frames ``first_frame`` through ``last_frame`` (inclusive) are rendered
    offscreen in playback order via :func:`render_frame_image` and encoded into
    a single looping GIF written atomically into *directory*. Timing is explicit
    -- ``frame_ms`` per frame plus ``final_hold_ms`` on the last -- and is never
    read from the desktop timer. Renders are serialized through ``_RENDER_LOCK``
    across the whole sequence (see the module docstring); the calling thread
    must be the GUI thread. ``progress(completed, total)`` is called after each
    frame; ``cancel()`` aborts with :class:`GifCancelled`, leaving no partial
    file. The source hand is only read, never mutated.

    Raises:
        GifEncoderUnavailable: the optional encoder (Pillow) is not installed.
        GifExportError: the range is invalid, exceeds the memory bounds, the
            target directory is missing, or the write failed.
        GifCancelled: ``cancel()`` returned True.
    """
    options = options or GifOptions()
    image_module = _load_pillow()
    target_dir = Path(directory)
    if not target_dir.is_dir():
        raise GifExportError([f"the target directory {target_dir} does not exist"])
    if (
        not filename
        or filename in (".", "..")
        or "/" in filename
        or "\\" in filename
        or PureWindowsPath(filename).drive
    ):
        raise GifExportError(["the GIF filename must be a plain filename"])
    if "\0" in filename:
        raise GifExportError(["the GIF filename contains a null character"])
    if options.frame_ms < 10 or options.frame_ms % 10 or options.final_hold_ms < 0 or options.final_hold_ms % 10:
        raise GifExportError(["GIF durations must be nonnegative multiples of 10 ms, with a frame of at least 10 ms"])
    if options.frame_ms + options.final_hold_ms > 655350:
        raise GifExportError(["the final GIF frame duration exceeds 655350 ms"])
    render_options = RenderOptions(
        logical_width=options.logical_width,
        logical_height=options.logical_height,
        dpr=options.dpr,
        theme=options.theme,
        locale=options.locale,
        hero_name=options.hero_name,
        hero_cards_visible=options.hero_cards_visible,
        header_info=options.header_info,
        big_blind=options.big_blind,
        skin_from_env=False,  # the built-in theme: no ambient skin reaches a shared image
    )
    background, _text = _resolve_colors(render_options)
    started = time.perf_counter()
    with _serial_render():
        model = build_replay_model(
            hand,
            info=options.header_info or format_hand_info(hand, options.big_blind),
            open_streets=options.open_streets,
        )
        indices = _resolve_range(options, len(model.states))
        frames = _render_sequence(
            hand,
            indices,
            render_options,
            background,
            image_module,
            options.frame_ms,
            options.final_hold_ms,
            progress,
            cancel,
            options.open_streets,
            options.final_header_info,
        )
        written = _write_gif(frames, target_dir, filename, cancel)
    width, height = _render_pixel_size(options)
    return GifResult(
        path=written,
        filename=filename,
        frame_count=len(indices),
        width=width,
        height=height,
        total_bytes=written.stat().st_size,
        elapsed_ms=(time.perf_counter() - started) * 1000.0,
        source_frame_count=(options.last_frame if options.last_frame is not None else len(model.states) - 2)
        - options.first_frame
        + 1,
    )


def _render_sequence(
    hand: Any,
    indices: list[int],
    render_options: RenderOptions,
    background: str,
    image_module: Any,
    frame_ms: int,
    final_hold_ms: int,
    progress: Callable[[int, int], None] | None,
    cancel: Callable[[], bool] | None,
    open_streets: tuple[str, ...] = (),
    final_header_info: str | None = None,
) -> Iterator[tuple[Any, int]]:
    """Render each index in playback order, yielding one RGB frame and duration.

    Each frame's duration is ``frame_ms``, plus ``final_hold_ms`` on the final
    frame only -- the final-frame hold is defined here, never read from the
    desktop timer.
    """
    total = len(indices)
    for position, index in enumerate(indices):
        if cancel is not None and bool(cancel()):
            raise GifCancelled(["the export was cancelled before a frame render"])
        is_last = position == total - 1
        frame_options = (
            replace(render_options, header_info=final_header_info) if is_last and final_header_info else render_options
        )
        try:
            result = render_frame_image(hand, index, frame_options, cancel=cancel, open_streets=open_streets)
        except RenderCancelled as error:
            raise GifCancelled(["the export was cancelled during a frame render"]) from error
        except RenderError as error:
            raise GifExportError([f"a GIF frame could not be rendered: {error}"]) from error
        frame = _frame_to_rgb(result.image, background, image_module)
        yield frame, frame_ms + (final_hold_ms if is_last else 0)
        if progress is not None:
            progress(position + 1, total)
