"""The camera tiles as a real Qt widget -- FR-817, FR-819.

What only the panel decides: that a dead stream shows a message instead of
the last frame it managed to decode, that there is a button at all, and that
a failure appears on the screen rather than in the log.
"""

from __future__ import annotations

import time

from pytestqt.qtbot import QtBot

from technowb.adapters.fake_camera import FakeCamera
from technowb.ports.camera import CameraError, CapturedImage, PreviewFrame
from technowb.ui.camera_panel import CameraPanel


class Dead:
    """Open, connected, and sending nothing -- the D29 failure shape."""

    number = 1
    description = "rtsp://admin:***@192.168.1.108/cam"
    is_open = True

    def open(self) -> bool:
        return True

    def close(self) -> None:
        return None

    def latest_preview(self) -> PreviewFrame | None:
        return None

    def capture(self) -> CapturedImage:
        raise CameraError("sent no picture")


class TestCameraPanel:
    def test_a_live_frame_is_shown(self, qtbot: QtBot) -> None:
        camera = FakeCamera(1, width=64, height=36)
        camera.open()
        panel = CameraPanel([camera])
        qtbot.addWidget(panel)

        panel.tiles[0].refresh(time.monotonic())
        assert panel.tiles[0].status_text == "picture"
        assert panel.tiles[0].picture.pixmap().isNull() is False

    def test_a_dead_stream_says_so_rather_than_freezing(self, qtbot: QtBot) -> None:
        """A frozen picture of the previous lorry is defect D1 with a
        different device."""
        panel = CameraPanel([Dead()])
        qtbot.addWidget(panel)

        panel.tiles[0].refresh(time.monotonic())
        assert panel.tiles[0].status_text == "No picture"

    def test_a_stale_frame_is_not_shown_as_live(self, qtbot: QtBot) -> None:
        camera = FakeCamera(1, width=64, height=36, clock=lambda: 0.0)
        camera.open()
        panel = CameraPanel([camera])
        qtbot.addWidget(panel)

        panel.tiles[0].refresh(now=10.0)
        assert panel.tiles[0].status_text == "Reconnecting..."

    def test_the_caption_never_carries_the_password(self, qtbot: QtBot) -> None:
        """Defect D14: the cabin screen is visible to anyone at the window."""
        panel = CameraPanel([Dead()])
        qtbot.addWidget(panel)
        assert "***" in panel.tiles[0].caption.text()

    def test_there_is_a_manual_capture_button(self, qtbot: QtBot) -> None:
        """FR-819: the predecessor had a Test Cam button that showed a
        picture and saved nothing."""
        panel = CameraPanel([FakeCamera(1)])
        qtbot.addWidget(panel)

        with qtbot.waitSignal(panel.capture_requested, timeout=500):
            panel.capture.click()

    def test_the_button_is_dead_with_no_cameras(self, qtbot: QtBot) -> None:
        panel = CameraPanel([])
        qtbot.addWidget(panel)
        assert panel.capture.isEnabled() is False
        assert panel.tiles == []

    def test_a_failure_is_shown_on_the_screen(self, qtbot: QtBot) -> None:
        """FR-817. The log is not where an operator looks."""
        panel = CameraPanel([FakeCamera(1)])
        qtbot.addWidget(panel)

        panel.show_message("No photograph was taken of this weighment.", ok=False)
        assert "No photograph" in panel.message_text
        assert panel.message.isHidden() is False

    def test_stopping_releases_the_cameras(self, qtbot: QtBot) -> None:
        """NFR-200: a camera thread left running holds a socket and a
        decoder for the life of the process."""
        camera = FakeCamera(1)
        camera.open()
        panel = CameraPanel([camera])
        qtbot.addWidget(panel)

        panel.stop()
        assert camera.is_open is False
