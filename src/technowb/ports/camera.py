"""The camera port -- FR-815 to FR-819.

Cameras are the hardware most likely to be absent, misconfigured or simply
unplugged, so the shape of this port is chosen to keep the rest of the
application honest about that:

* ``capture`` raises. A photograph that did not happen must not be silently
  reported as one that did -- that is defect D25, and FR-817 exists because
  of it.
* ``latest_preview`` does not. The preview is a convenience on the screen;
  a dead stream shows a placeholder and no dialog.
* Frames cross the boundary as encoded JPEG bytes, not numpy arrays, so
  nothing above this line depends on OpenCV being installed -- which is what
  makes the fake camera in ``adapters.fake_camera`` a real substitute rather
  than a mock.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

__all__ = [
    "Camera",
    "CameraError",
    "CapturedImage",
    "PreviewFrame",
]


class CameraError(Exception):
    """A camera could not be opened or could not produce a frame."""


@dataclass(frozen=True, slots=True)
class CapturedImage:
    """One photograph, encoded, ready to be written to disk."""

    jpeg: bytes
    width: int
    height: int
    #: False when the frame came from the preview stream because the main
    #: stream was unavailable. FR-818 wants the main stream; a preview frame
    #: is still evidence, but the operator is told it is a lower-resolution
    #: one so a disputed weighment is not defended with a 640x360 image
    #: nobody expected.
    from_main_stream: bool = True


@dataclass(frozen=True, slots=True)
class PreviewFrame:
    """A downscaled frame for the screen -- never for the record."""

    #: Raw RGB888, row-major, ``width * height * 3`` bytes. Qt can wrap this
    #: without a copy and without a codec.
    rgb: bytes
    width: int
    height: int
    #: ``time.monotonic()`` when it arrived, so the screen can grey out a
    #: stream that has stopped rather than showing a frozen lorry.
    at_seconds: float = 0.0


class Camera(Protocol):
    """One camera: a live preview, and a photograph on demand."""

    @property
    def number(self) -> int:
        """1 or 2. Used in the filename and in ``ticket_photos.camera_no``."""
        ...

    @property
    def description(self) -> str:
        """What this camera is, with the password removed (D14)."""
        ...

    @property
    def is_open(self) -> bool: ...

    def open(self) -> bool:
        """Connect. Returns whether a frame was seen within the timeout.

        Never raises: start-up must not be blocked by a camera, and a site
        whose second camera is unplugged still has to weigh lorries.
        """
        ...

    def close(self) -> None:
        """Release the device. Safe to call more than once."""
        ...

    def latest_preview(self) -> PreviewFrame | None:
        """The most recent preview frame, or None if there is not one."""
        ...

    def capture(self) -> CapturedImage:
        """Take a photograph.

        Raises ``CameraError`` if it cannot -- see FR-817.
        """
        ...
