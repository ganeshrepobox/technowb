"""The OpenCV adapter, with a stand-in for the capture device -- FR-815.

`cv2` itself is real here: the resize, the colour conversion and the JPEG
encoder are the ones that will run on site. Only `VideoCapture` is replaced,
because CI has no camera and no RTSP server.

What is being pinned is the handling the predecessor got right (K14) and
which is invisible from the outside: an RTSP source must go to FFmpeg **with
bounded timeouts**, or an unreachable camera blocks the cabin screen
indefinitely; and a stream must be proved to deliver a frame, because an
RTSP URL with the wrong password reports itself open and then sends nothing
-- which is exactly the shape of defect D29.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, ClassVar

import cv2
import numpy as np
import pytest

from technowb.core.camera_source import resolve_camera_source
from technowb.ports.camera import CameraError

from technowb.adapters import opencv_camera as module  # isort: skip


def _frame(width: int = 320, height: int = 180) -> Any:
    return np.full((height, width, 3), 120, dtype=np.uint8)


class FakeCapture:
    """Records what the adapter asked of it."""

    instances: ClassVar[list[FakeCapture]] = []
    #: Class-level, so a test can make every capture refuse to open.
    open_result = True

    def __init__(self, source: object = None) -> None:
        FakeCapture.instances.append(self)
        self.constructed_with = source
        self.opened_with: tuple[object, ...] | None = None
        self.properties: dict[int, float] = {}
        self.released = False
        #: None means "a frame every time". A list is consumed, and once it
        #: is empty the capture reports failure -- a dropped stream.
        self.frames: list[Any] | None = None

    def open(self, *args: object) -> bool:
        self.opened_with = args
        return self.open_result

    def isOpened(self) -> bool:  # noqa: N802 -- OpenCV's name
        return not self.released

    def set(self, prop: int, value: float) -> bool:
        self.properties[prop] = value
        return True

    def read(self) -> tuple[bool, Any]:
        if self.frames is None:
            return True, _frame()
        if not self.frames:
            return False, None
        return True, self.frames.pop(0)

    def release(self) -> None:
        self.released = True


@pytest.fixture(autouse=True)
def fake_videocapture(monkeypatch: pytest.MonkeyPatch) -> Iterator[type[FakeCapture]]:
    FakeCapture.instances = []
    monkeypatch.setattr(cv2, "VideoCapture", FakeCapture)
    yield FakeCapture
    FakeCapture.instances = []


@pytest.fixture
def camera() -> Iterator[list[module.OpenCvCamera]]:
    """Closes whatever the test opened: a preview thread left running is
    exactly the leak NFR-200 forbids, and it would wander into other tests."""
    opened: list[module.OpenCvCamera] = []
    yield opened
    for item in opened:
        item.close()


class TestSourceHandling:
    def test_a_usb_index_goes_to_the_default_backend(
        self, camera: list[module.OpenCvCamera]
    ) -> None:
        subject = module.OpenCvCamera(1, resolve_camera_source("0"))
        camera.append(subject)
        assert subject.open() is True
        assert FakeCapture.instances[0].constructed_with == 0

    def test_an_rtsp_source_goes_to_ffmpeg_with_bounded_timeouts(
        self, camera: list[module.OpenCvCamera]
    ) -> None:
        """K14. Without the timeouts OpenCV blocks forever on a camera that
        is switched off, and the cabin screen blocks with it."""
        subject = module.OpenCvCamera(
            1, resolve_camera_source("rtsp://admin:p%40ss@192.168.1.108:554/cam")
        )
        camera.append(subject)
        assert subject.open() is True

        args = FakeCapture.instances[0].opened_with
        assert args is not None
        url, backend, params = args
        assert url == "rtsp://admin:p%40ss@192.168.1.108:554/cam"
        assert backend == cv2.CAP_FFMPEG
        assert params == [
            cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
            5000,
            cv2.CAP_PROP_READ_TIMEOUT_MSEC,
            5000,
        ]

    def test_the_driver_is_asked_to_keep_one_frame(self, camera: list[module.OpenCvCamera]) -> None:
        """A stream read slower than it arrives otherwise queues, and the
        operator watches a lorry that left ten seconds ago."""
        subject = module.OpenCvCamera(1, resolve_camera_source("0"))
        camera.append(subject)
        subject.open()
        assert FakeCapture.instances[0].properties[cv2.CAP_PROP_BUFFERSIZE] == 1

    def test_an_rtsp_url_that_refuses_to_open_is_a_failure_not_a_crash(
        self, camera: list[module.OpenCvCamera]
    ) -> None:
        FakeCapture.open_result = False
        try:
            subject = module.OpenCvCamera(1, resolve_camera_source("rtsp://10.0.0.1/cam"))
            camera.append(subject)
            assert subject.open() is False
            assert subject.is_open is False
        finally:
            FakeCapture.open_result = True

    def test_a_camera_that_opens_but_sends_nothing_is_not_open(
        self, camera: list[module.OpenCvCamera], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The D29 shape: a wrong password opens and then sends nothing.
        `isOpened()` says yes, so the adapter requires a real frame."""

        class Silent(FakeCapture):
            def read(self) -> tuple[bool, Any]:
                return False, None

        monkeypatch.setattr(cv2, "VideoCapture", Silent)
        subject = module.OpenCvCamera(
            1, resolve_camera_source("rtsp://10.0.0.1/cam"), connect_timeout=0.05
        )
        camera.append(subject)
        assert subject.open() is False

    def test_nothing_configured_opens_nothing(self) -> None:
        subject = module.OpenCvCamera(2, resolve_camera_source(""))
        assert subject.open() is False
        assert FakeCapture.instances == []


class TestCapture:
    def test_a_photograph_is_a_jpeg_of_the_frame(self, camera: list[module.OpenCvCamera]) -> None:
        subject = module.OpenCvCamera(1, resolve_camera_source("0"))
        camera.append(subject)
        subject.open()

        image = subject.capture()
        assert image.jpeg[:2] == b"\xff\xd8"
        assert (image.width, image.height) == (320, 180)
        assert image.from_main_stream is True

    def test_an_unconfigured_camera_refuses_clearly(self) -> None:
        """FR-817 needs a sentence to show, not a None."""
        subject = module.OpenCvCamera(2, resolve_camera_source(""))
        with pytest.raises(CameraError, match="not configured"):
            subject.capture()

    def test_a_camera_that_cannot_be_reached_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class Silent(FakeCapture):
            def read(self) -> tuple[bool, Any]:
                return False, None

        monkeypatch.setattr(cv2, "VideoCapture", Silent)
        subject = module.OpenCvCamera(
            1, resolve_camera_source("rtsp://10.0.0.1/cam"), connect_timeout=0.05
        )
        with pytest.raises(CameraError, match="could not be reached"):
            subject.capture()

    def test_quality_is_clamped_to_something_a_jpeg_encoder_accepts(
        self, camera: list[module.OpenCvCamera]
    ) -> None:
        subject = module.OpenCvCamera(1, resolve_camera_source("0"), jpeg_quality=5000)
        camera.append(subject)
        subject.open()
        assert subject.capture().jpeg[:2] == b"\xff\xd8"


class TestDescription:
    def test_the_password_never_reaches_a_log_line(self) -> None:
        """Defect D14. ``description`` is what goes into every log message
        this adapter writes."""
        subject = module.OpenCvCamera(
            1,
            resolve_camera_source(
                "192.168.1.108:554/cam", username="admin", password="Techno@2025"
            ),
        )
        assert "Techno" not in subject.description
        assert "***" in subject.description


class TestPreview:
    def test_the_preview_is_downscaled_and_never_enlarged(
        self, camera: list[module.OpenCvCamera]
    ) -> None:
        """A 320-wide camera shown at 640 is a blurred 320-wide camera that
        costs twice the memory."""
        subject = module.OpenCvCamera(1, resolve_camera_source("0"), preview_width_px=1280)
        camera.append(subject)
        subject.open()
        subject._update_preview(_frame(320, 180), now=1.0)

        frame = subject.latest_preview()
        assert frame is not None
        assert (frame.width, frame.height) == (320, 180)
        assert len(frame.rgb) == 320 * 180 * 3

    def test_a_large_frame_is_reduced(self, camera: list[module.OpenCvCamera]) -> None:
        subject = module.OpenCvCamera(1, resolve_camera_source("0"), preview_width_px=320)
        camera.append(subject)
        subject.open()
        subject._update_preview(_frame(1920, 1080), now=1.0)

        frame = subject.latest_preview()
        assert frame is not None
        assert frame.width == 320
        assert frame.height == 180

    def test_closing_releases_the_device_and_stops_the_thread(
        self, camera: list[module.OpenCvCamera]
    ) -> None:
        """NFR-200: a 30-day run with no leaks. Defect D1 was a reader
        thread that was never reaped."""
        subject = module.OpenCvCamera(1, resolve_camera_source("0"))
        camera.append(subject)
        subject.open()
        thread = subject._thread
        assert thread is not None

        subject.close()
        assert subject.is_open is False
        assert FakeCapture.instances[0].released is True
        assert thread.is_alive() is False
