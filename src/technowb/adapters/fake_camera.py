"""A camera that needs no camera -- the counterpart to ``fake_indicator``.

It exists for the same reason: the product has to be demonstrable on a
laptop and testable in CI, neither of which has a weighbridge camera on the
LAN. The predecessor could do neither (AS-IS §A4.7).

It also serves the demonstration build -- a prospect seeing the cabin screen
with two live tiles understands the product in a way a screenshot does not.
Images it produces carry the word SIMULATED, because an image that ends up
in a dispute must not be able to pretend it came from a camera (FR-528's
principle, applied to photographs).
"""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from PIL import Image, ImageDraw

from technowb.ports.camera import Camera, CameraError, CapturedImage, PreviewFrame

__all__ = ["FakeCamera"]

log = logging.getLogger(__name__)

_COLOURS = {1: (46, 74, 107), 2: (74, 61, 46)}


class FakeCamera:
    """Implements ``ports.camera.Camera`` with a generated image."""

    def __init__(
        self,
        number: int = 1,
        *,
        width: int = 640,
        height: int = 360,
        jpeg_quality: int = 95,
        fails: bool = False,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._number = number
        self._width = width
        self._height = height
        self._jpeg_quality = jpeg_quality
        #: Lets a test drive the FR-817 path -- a camera that is present,
        #: configured, open, and still cannot produce a photograph.
        self.fails = fails
        self._clock = clock
        self._open = False
        self.captures = 0

    @property
    def number(self) -> int:
        return self._number

    @property
    def description(self) -> str:
        return f"simulated camera {self._number}"

    @property
    def is_open(self) -> bool:
        return self._open

    def open(self) -> bool:
        self._open = True
        return True

    def close(self) -> None:
        self._open = False

    def latest_preview(self) -> PreviewFrame | None:
        if not self._open:
            return None
        image = self._image()
        return PreviewFrame(
            rgb=image.tobytes(),
            width=image.width,
            height=image.height,
            at_seconds=self._clock(),
        )

    def capture(self) -> CapturedImage:
        if not self._open:
            raise CameraError(f"Camera {self._number} is not open.")
        if self.fails:
            raise CameraError(f"Camera {self._number} ({self.description}) sent no picture.")
        self.captures += 1
        buffer = io.BytesIO()
        self._image().save(buffer, "JPEG", quality=self._jpeg_quality)
        return CapturedImage(
            jpeg=buffer.getvalue(),
            width=self._width,
            height=self._height,
            from_main_stream=True,
        )

    def _image(self) -> Image.Image:
        colour = _COLOURS.get(self._number, (60, 60, 60))
        image = Image.new("RGB", (self._width, self._height), colour)
        draw = ImageDraw.Draw(image)
        label = f"SIMULATED CAMERA {self._number}"
        draw.rectangle((8, 8, self._width - 8, self._height - 8), outline=(200, 200, 200), width=2)
        draw.text((20, 20), label, fill=(240, 240, 240))
        draw.text((20, 40), time.strftime("%d-%m-%Y %H:%M:%S"), fill=(240, 240, 240))
        return image


if TYPE_CHECKING:
    # Conformance, checked statically rather than hoped for. A fake that has
    # drifted from the port is a fake that proves nothing.
    _conforms: Camera = FakeCamera()
