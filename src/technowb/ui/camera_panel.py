"""The cabin's camera tiles and the manual capture button -- FR-815, FR-819.

Two things the operator needs from a camera: to see that it is working
*before* the lorry arrives, and to be able to photograph something the
automatic capture would miss -- a damaged tailgate, a seal number, a driver
who will later say he was never here.

A dead stream shows a plain message rather than the last frame it managed to
decode. A frozen picture of the previous lorry is how the predecessor's
indicator lost a weighment (defect D1), and a frozen camera tile is the same
mistake with a different device.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Sequence

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from technowb.ports.camera import Camera, PreviewFrame

__all__ = ["CameraPanel", "CameraTile"]

log = logging.getLogger(__name__)

#: Roughly the predecessor's refresh interval, and fast enough to look live.
_REFRESH_MS = 120

#: A preview older than this is not shown. The stream is reconnecting; the
#: operator must not be looking at a stale picture.
_STALE_AFTER_SECONDS = 3.0

_OK_STYLE = "color: #1B6B2F;"
_ERROR_STYLE = "color: #A3161B; font-weight: 600;"


class CameraTile(QFrame):
    """One camera's live picture, with its name underneath."""

    def __init__(self, camera: Camera, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._camera = camera
        #: Qt does not copy the bytes behind a QImage, so the buffer the
        #: pixmap was built from has to outlive the conversion.
        self._buffer: bytes = b""
        self.setFrameShape(QFrame.Shape.StyledPanel)

        self.picture = QLabel("Connecting...")
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.picture.setMinimumSize(240, 135)
        self.picture.setStyleSheet("background: #1a1a1a; color: #bbbbbb;")
        self.picture.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self.caption = QLabel(f"Camera {camera.number} -- {camera.description}")
        self.caption.setWordWrap(True)

        layout = QVBoxLayout()
        layout.setContentsMargins(6, 6, 6, 6)
        layout.addWidget(self.picture, 1)
        layout.addWidget(self.caption)
        self.setLayout(layout)

    @property
    def camera(self) -> Camera:
        return self._camera

    def refresh(self, now: float) -> None:
        frame = self._camera.latest_preview()
        if frame is None:
            self._show_text("No picture")
            return
        # An unstamped frame counts as stale, deliberately. A picture whose
        # age cannot be established must not be presented as live: that is
        # the mistake behind defect D1, where a frozen reading looked
        # exactly like a current one.
        if now - frame.at_seconds > _STALE_AFTER_SECONDS:
            self._show_text("Reconnecting...")
            return
        self._show_frame(frame)

    def _show_text(self, text: str) -> None:
        if self.picture.text() != text:
            self.picture.setPixmap(QPixmap())
            self.picture.setText(text)

    def _show_frame(self, frame: PreviewFrame) -> None:
        self._buffer = frame.rgb
        image = QImage(
            self._buffer,
            frame.width,
            frame.height,
            frame.width * 3,
            QImage.Format.Format_RGB888,
        )
        self.picture.setText("")
        self.picture.setPixmap(
            QPixmap.fromImage(image).scaled(
                self.picture.size(),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
        )

    @property
    def status_text(self) -> str:
        """What the tile is showing, for tests and for support."""
        return self.picture.text() or "picture"


class CameraPanel(QWidget):
    """The tiles, a manual capture button, and one line of feedback."""

    #: FR-819. The window handles it, because only the window knows what the
    #: photograph should be filed against.
    capture_requested = Signal()

    def __init__(self, cameras: Sequence[Camera], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._cameras = list(cameras)
        self.setMaximumWidth(360)

        heading = QLabel("Cameras")
        heading.setStyleSheet("font-weight: 600;")

        self.tiles = [CameraTile(camera, self) for camera in self._cameras]

        self.capture = QPushButton("&Photograph now")
        self.capture.setMinimumHeight(34)
        self.capture.setEnabled(bool(self._cameras))
        self.capture.clicked.connect(self.capture_requested)

        self.message = QLabel("")
        self.message.setWordWrap(True)
        self.message.hide()

        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(heading)
        for tile in self.tiles:
            layout.addWidget(tile, 1)
        if not self._cameras:
            none = QLabel("No camera is configured.\nSettings -> Cameras.")
            none.setStyleSheet("color: #666666;")
            layout.addWidget(none, 1)
        layout.addWidget(self.capture)
        layout.addWidget(self.message)
        self.setLayout(layout)

        self._timer = QTimer(self)
        self._timer.setInterval(_REFRESH_MS)
        self._timer.timeout.connect(self._refresh)
        if self._cameras:
            self._timer.start()

    @property
    def cameras(self) -> list[Camera]:
        return self._cameras

    def _refresh(self) -> None:
        now = time.monotonic()
        for tile in self.tiles:
            try:
                tile.refresh(now)
            except Exception:
                log.exception("camera %s: the preview could not be drawn", tile.camera.number)

    def show_message(self, text: str, *, ok: bool = True) -> None:
        """FR-817: the operator is told, on the screen, not in the log."""
        if not text:
            self.message.hide()
            return
        self.message.setText(text)
        self.message.setStyleSheet(_OK_STYLE if ok else _ERROR_STYLE)
        self.message.show()

    @property
    def message_text(self) -> str:
        return self.message.text()

    def stop(self) -> None:
        """Stop refreshing and release the devices -- NFR-200.

        Called from the window's ``closeEvent``. A camera thread left
        running keeps a socket and a decoder alive, which over a 30-day run
        is exactly the leak NFR-200 forbids.
        """
        self._timer.stop()
        for camera in self._cameras:
            try:
                camera.close()
            except Exception:
                log.exception("camera %s did not close cleanly", camera.number)
