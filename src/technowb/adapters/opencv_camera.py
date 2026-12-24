"""The real camera, over OpenCV -- FR-815.

A faithful reimplementation of what the predecessor's `IPCamera` does well
(K14), which is more than it is given credit for:

* RTSP and HTTP sources go to the FFmpeg backend with **bounded** open and
  read timeouts. Without them OpenCV blocks indefinitely on an unreachable
  camera, and the cabin screen freezes with it.
* A background thread keeps only the **latest** frame. An RTSP stream that
  is read slower than it arrives otherwise builds a queue, and the operator
  ends up watching a lorry that left ten seconds ago.
* `CAP_PROP_BUFFERSIZE = 1` asks the driver for the same thing.
* A stream that has gone quiet for five seconds is reconnected, with a five
  second backoff so a camera that is switched off does not become a
  reconnect loop.

What is different:

* The photograph is a **fresh read** from the stream, not the cached preview
  frame (FR-818). A cached frame can be a second old, and evidence of the
  wrong moment is worse than none.
* Failure is returned, not swallowed. ``capture`` raises ``CameraError`` so
  that FR-817 has something to report; the predecessor returned ``None`` and
  the ticket printed without its photograph (D25).
* Credentials never reach a log line (D14) -- ``description`` is redacted.

``cv2`` is imported lazily. It is a 40 MB dependency whose absence must not
stop the application from starting, and nothing above the port needs it.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Any

from technowb.core.camera_source import CameraKind, CameraSource
from technowb.ports.camera import Camera, CameraError, CapturedImage, PreviewFrame

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable

__all__ = ["OpenCvCamera", "open_cameras"]

log = logging.getLogger(__name__)

#: Milliseconds. The predecessor's values, and they are sensible: long
#: enough for a camera on a site LAN, short enough that the cabin screen
#: never appears to hang.
_OPEN_TIMEOUT_MS = 5000
_READ_TIMEOUT_MS = 5000

#: How long without a frame before the stream counts as stale, and how long
#: to wait between reconnect attempts.
_STALE_AFTER_SECONDS = 5.0
_RECONNECT_BACKOFF_SECONDS = 5.0

#: The display cache is refreshed at roughly the screen's own rate; doing it
#: per frame wastes a resize the operator never sees.
_DISPLAY_INTERVAL_SECONDS = 0.12


def _import_cv2() -> Any:
    try:
        import cv2
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise CameraError(
            "OpenCV is not installed, so cameras cannot be used. "
            "Reinstall technowb, or switch cameras off in Settings."
        ) from exc
    return cv2


class OpenCvCamera:
    """One camera. Implements ``ports.camera.Camera``."""

    def __init__(
        self,
        number: int,
        source: CameraSource,
        *,
        jpeg_quality: int = 95,
        preview_width_px: int = 640,
        connect_timeout: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._number = number
        self._source = source
        self._jpeg_quality = max(40, min(100, jpeg_quality))
        self._preview_width = max(160, preview_width_px)
        self._connect_timeout = connect_timeout
        self._clock = clock

        self._capture: Any = None
        #: Guards every call into the capture object. The preview loop and a
        #: capture both read from it, and OpenCV captures are not reentrant.
        self._device_lock = threading.Lock()
        #: Guards the frame caches only, so the screen is never blocked by a
        #: slow read.
        self._frame_lock = threading.Lock()

        self._latest_frame: Any = None
        self._latest_at: float = 0.0
        self._preview: PreviewFrame | None = None
        self._preview_updated_at: float = 0.0

        self._running = False
        self._thread: threading.Thread | None = None
        self._stale_logged = False
        self._next_reconnect_at = 0.0

    # ----------------------------------------------------------- port

    @property
    def number(self) -> int:
        return self._number

    @property
    def description(self) -> str:
        return self._source.description

    @property
    def is_open(self) -> bool:
        return self._capture is not None

    def open(self) -> bool:
        """Connect and start the preview thread. Never raises."""
        if not self._source.is_configured:
            return False
        self.close()
        try:
            capture = self._make_capture()
        except CameraError as exc:
            log.warning("camera %s: %s", self._number, exc)
            return False
        except Exception:
            log.exception("camera %s could not be opened (%s)", self._number, self.description)
            return False

        if capture is None:
            log.warning("camera %s did not open (%s)", self._number, self.description)
            return False

        self._capture = capture
        self._running = True
        self._thread = threading.Thread(
            target=self._preview_loop, name=f"camera-{self._number}", daemon=True
        )
        self._thread.start()
        log.info("camera %s opened (%s)", self._number, self.description)
        return True

    def close(self) -> None:
        self._running = False
        thread, self._thread = self._thread, None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        with self._device_lock:
            capture, self._capture = self._capture, None
        _release(capture)
        with self._frame_lock:
            self._latest_frame = None
            self._preview = None

    def latest_preview(self) -> PreviewFrame | None:
        with self._frame_lock:
            return self._preview

    def capture(self) -> CapturedImage:
        """A fresh frame from the stream -- FR-818.

        Falls back to the cached frame if a fresh read fails, and says so,
        rather than failing a weighment over one dropped packet.
        """
        if not self._source.is_configured:
            raise CameraError(f"Camera {self._number} is not configured.")
        if self._capture is None and not self.open():
            raise CameraError(f"Camera {self._number} ({self.description}) could not be reached.")

        fresh = self._read_frame()
        if fresh is not None:
            return self._encode(fresh, from_main_stream=True)

        with self._frame_lock:
            cached = self._latest_frame
            age = self._clock() - self._latest_at if self._latest_frame is not None else 0.0
        if cached is None:
            raise CameraError(
                f"Camera {self._number} ({self.description}) is connected but " "sent no picture."
            )
        log.warning(
            "camera %s: using a cached frame %.1fs old; the live read failed",
            self._number,
            age,
        )
        return self._encode(cached, from_main_stream=False)

    # -------------------------------------------------------- capture

    def _make_capture(self) -> Any:
        """Open the device -- K14's source handling, in one place.

        The three branches are the predecessor's, and each exists for a
        reason: a USB index must go to the default backend, a network URL
        must go to FFmpeg *with timeouts*, and anything else is passed
        through so a video file still works for a demonstration.
        """
        cv2 = _import_cv2()
        source = self._source

        if source.kind is CameraKind.DEVICE_INDEX:
            capture = cv2.VideoCapture(source.device_index)
        elif source.kind is CameraKind.NETWORK_URL:
            capture = cv2.VideoCapture()
            opened = capture.open(
                source.address,
                cv2.CAP_FFMPEG,
                [
                    cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                    _OPEN_TIMEOUT_MS,
                    cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                    _READ_TIMEOUT_MS,
                ],
            )
            if not opened:
                _release(capture)
                return None
        else:
            capture = cv2.VideoCapture(source.address)

        try:
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:  # pragma: no cover - backend dependent
            log.debug("camera %s does not support BUFFERSIZE", self._number)

        if not _wait_for_a_frame(capture, self._connect_timeout):
            _release(capture)
            return None
        return capture

    def _read_frame(self) -> Any:
        with self._device_lock:
            capture = self._capture
            if capture is None:
                return None
            try:
                ok, frame = capture.read()
            except Exception:
                log.exception("camera %s failed while reading", self._number)
                return None
        return frame if ok and frame is not None else None

    def _encode(self, frame: Any, *, from_main_stream: bool) -> CapturedImage:
        cv2 = _import_cv2()
        height, width = frame.shape[:2]
        ok, buffer = cv2.imencode(
            ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), self._jpeg_quality]
        )
        if not ok:
            raise CameraError(f"Camera {self._number}: the picture could not be encoded.")
        return CapturedImage(
            jpeg=bytes(buffer.tobytes()),
            width=int(width),
            height=int(height),
            from_main_stream=from_main_stream,
        )

    # -------------------------------------------------------- preview

    def _preview_loop(self) -> None:
        """Keep the latest frame, and nothing else."""
        while self._running:
            frame = self._read_frame()
            now = self._clock()
            if frame is not None:
                with self._frame_lock:
                    self._latest_frame = frame
                    self._latest_at = now
                self._stale_logged = False
                if now - self._preview_updated_at >= _DISPLAY_INTERVAL_SECONDS:
                    self._update_preview(frame, now)
            elif self._latest_at and now - self._latest_at > _STALE_AFTER_SECONDS:
                self._handle_stale(now)
            time.sleep(0.01)

    def _update_preview(self, frame: Any, now: float) -> None:
        try:
            cv2 = _import_cv2()
            height, width = frame.shape[:2]
            if width <= 0 or height <= 0:
                return
            # Never enlarge: a 320-wide camera shown at 640 is a blurred
            # 320-wide camera that costs twice the memory.
            scale = min(self._preview_width / width, 1.0)
            if scale < 1.0:
                frame = cv2.resize(
                    frame,
                    (max(1, int(width * scale)), max(1, int(height * scale))),
                    interpolation=cv2.INTER_AREA,
                )
                height, width = frame.shape[:2]
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        except Exception:
            log.exception("camera %s: preview frame could not be prepared", self._number)
            return
        preview = PreviewFrame(
            rgb=bytes(rgb.tobytes()), width=int(width), height=int(height), at_seconds=now
        )
        with self._frame_lock:
            self._preview = preview
        self._preview_updated_at = now

    def _handle_stale(self, now: float) -> None:
        if not self._stale_logged:
            log.warning(
                "camera %s has sent nothing for %.1fs (%s)",
                self._number,
                now - self._latest_at,
                self.description,
            )
            self._stale_logged = True
        if now < self._next_reconnect_at:
            return
        if self._reconnect():
            self._next_reconnect_at = 0.0
        else:
            self._next_reconnect_at = now + _RECONNECT_BACKOFF_SECONDS

    def _reconnect(self) -> bool:
        """Open a replacement *before* discarding the old capture.

        Releasing first would leave the screen with nothing during the five
        seconds a reconnect can take, and a camera that is merely slow would
        look broken.
        """
        replacement: Any = None
        try:
            replacement = self._make_capture()
        except Exception:
            log.exception("camera %s: reconnect failed", self._number)
            return False
        if replacement is None:
            log.warning("camera %s: reconnect failed, will retry", self._number)
            return False

        with self._device_lock:
            old, self._capture = self._capture, replacement
        _release(old)
        with self._frame_lock:
            self._latest_frame = None
            self._latest_at = self._clock()
        self._stale_logged = False
        log.info("camera %s reconnected", self._number)
        return True


def _release(capture: Any) -> None:
    if capture is None:
        return
    try:
        capture.release()
    except Exception:  # pragma: no cover - backend dependent
        log.debug("a camera handle could not be released cleanly")


def _wait_for_a_frame(capture: Any, timeout: float) -> bool:
    """`isOpened()` is not enough.

    An RTSP URL with the wrong password reports itself open and then never
    delivers a frame, which is exactly the failure D29 produces. Requiring
    one real frame is what turns "opened" into "working".
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            ok, frame = capture.read()
            if ok and frame is not None:
                return True
        except Exception:
            log.debug("a camera read failed while connecting")
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.15)


def open_cameras(sources: dict[int, CameraSource], **kwargs: Any) -> list[OpenCvCamera]:
    """Open every configured camera, skipping the ones that fail.

    A site with a broken second camera must still be able to weigh lorries
    with the first.
    """
    cameras: list[OpenCvCamera] = []
    for number, source in sorted(sources.items()):
        if not source.is_configured:
            continue
        camera = OpenCvCamera(number, source, **kwargs)
        camera.open()
        cameras.append(camera)
    return cameras


if TYPE_CHECKING:
    from technowb.core.camera_source import CameraKind as _Kind

    _conforms: Camera = OpenCvCamera(1, CameraSource(kind=_Kind.NONE))
