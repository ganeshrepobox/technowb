"""Photographs against a ticket -- FR-816, FR-817, FR-819.

The evidence photograph is the artefact that settles a dispute: a lorry, on
the deck, at the moment its weight was taken. The predecessor treated it as
decoration. It wrote the files and then forgot them -- nothing recorded which
ticket a photograph belonged to except the filename, and when a capture
failed the ticket printed with no photograph and no complaint (defect D25).

Three things change here:

* **The paths are recorded** (FR-816) in ``ticket_photos``, so a photograph
  can be found from a ticket rather than by guessing at filenames.
* **A failure is returned** (FR-817). ``capture_for`` never raises and never
  hides: every camera produces either a file or a reason, and the caller
  shows the reason.
* **The filename convention is kept** -- ``bill_<no>_cam<n>_<timestamp>.jpg``
  -- because FR-1805 re-links an existing site's photographs by parsing it.
  Changing it would orphan every photograph taken before the changeover.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from technowb.adapters.db.models import Ticket, TicketPhoto
from technowb.ports.camera import Camera, CameraError

__all__ = ["PhotoCapture", "PhotoService", "PhotoSet"]

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PhotoCapture:
    """What one camera produced, or why it did not."""

    camera_no: int
    #: Where the file is on disk. None when the capture failed.
    path: Path | None
    #: The same file, relative to the data root -- what goes in the database
    #: (FR-1607: an absolute path in a row is defect D10).
    relative_path: str = ""
    captured_at: datetime | None = None
    #: Empty when it worked. Phrased for the cabin screen, not the log.
    error: str = ""
    #: False when the image came from the cached preview rather than a live
    #: read -- still evidence, but the operator is told.
    from_main_stream: bool = True

    @property
    def ok(self) -> bool:
        return self.path is not None


@dataclass(frozen=True, slots=True)
class PhotoSet:
    """Everything captured for one ticket."""

    captures: tuple[PhotoCapture, ...] = ()

    @property
    def paths(self) -> tuple[Path, ...]:
        """For the slip renderer, which draws them onto the ticket."""
        return tuple(capture.path for capture in self.captures if capture.path is not None)

    @property
    def failures(self) -> tuple[PhotoCapture, ...]:
        return tuple(capture for capture in self.captures if not capture.ok)

    @property
    def warning(self) -> str:
        """FR-817: what the operator is told, or nothing.

        Deliberately specific about the consequence. "Camera 2 failed" invites
        a shrug; "there is no photograph of this weighment" does not.
        """
        failures = self.failures
        if not failures:
            degraded = [c for c in self.captures if not c.from_main_stream]
            if degraded:
                which = _join(f"camera {c.camera_no}" for c in degraded)
                return (
                    f"The photograph from {which} is a preview frame, not a live "
                    "picture -- check the camera before relying on it."
                )
            return ""
        which = _join(f"camera {capture.camera_no}" for capture in failures)
        reasons = _join(sorted({capture.error for capture in failures if capture.error}))
        detail = f" ({reasons})" if reasons else ""
        if len(failures) == len(self.captures):
            return (
                f"No photograph was taken of this weighment -- {which} failed{detail}. "
                "The ticket is saved; photograph the lorry another way if it matters."
            )
        return f"The photograph from {which} is missing{detail}. The ticket is saved."


@dataclass
class PhotoService:
    """Takes the photographs and remembers where they went."""

    cameras: Sequence[Camera]
    photos_dir: Path
    #: ``ticket_photos.file_path`` is relative to this (FR-1607).
    data_root: Path
    retention_days: int = 0
    now: Callable[[], datetime] = field(default=datetime.now)

    # ------------------------------------------------------- capture

    def capture_for(self, ticket_number: str) -> PhotoSet:
        """Photograph the deck. Never raises -- FR-817.

        Called after the ticket is committed, so a camera problem can never
        lose a weighment that has already happened. It is still called
        immediately, while the lorry is on the deck.
        """
        if not self.cameras:
            return PhotoSet()
        at = self.now()
        return PhotoSet(
            captures=tuple(self._capture_one(camera, ticket_number, at) for camera in self.cameras)
        )

    def _capture_one(self, camera: Camera, ticket_number: str, at: datetime) -> PhotoCapture:
        try:
            if not camera.is_open:
                # A camera that dropped out since the window opened gets one
                # attempt to come back. Failing because of a cable pulled an
                # hour ago, when it is plugged in again now, would be a
                # self-inflicted missing photograph.
                camera.open()
            image = camera.capture()
        except CameraError as exc:
            log.warning("camera %s could not photograph %s: %s", camera.number, ticket_number, exc)
            return PhotoCapture(camera_no=camera.number, path=None, error=str(exc))
        except Exception as exc:
            log.exception("camera %s failed unexpectedly for %s", camera.number, ticket_number)
            return PhotoCapture(camera_no=camera.number, path=None, error=str(exc))

        target = self.photos_dir / filename_for(ticket_number, camera.number, at)
        try:
            self.photos_dir.mkdir(parents=True, exist_ok=True)
            target.write_bytes(image.jpeg)
        except OSError as exc:
            log.exception("could not write %s", target)
            return PhotoCapture(
                camera_no=camera.number,
                path=None,
                error=f"the picture could not be saved ({exc.strerror or exc})",
            )

        return PhotoCapture(
            camera_no=camera.number,
            path=target,
            relative_path=self._relative(target),
            captured_at=at,
            from_main_stream=image.from_main_stream,
        )

    def _relative(self, path: Path) -> str:
        """Forward slashes, always -- the same row may be read on another
        machine after a restore, and a backslash there is just a character."""
        try:
            relative = path.resolve().relative_to(self.data_root.resolve())
        except ValueError:
            # Photographs outside the data root should not happen, but a
            # misconfigured folder must not break the save. The filename
            # alone still identifies the ticket (FR-1805).
            log.warning("photo %s is outside the data root; storing its name only", path)
            return path.name
        return relative.as_posix()

    # -------------------------------------------------------- record

    def record(self, ticket: Ticket, photos: PhotoSet) -> int:
        """Write the ``ticket_photos`` rows -- FR-816.

        Returns how many were written. The caller commits; a failure here
        must not roll back the weighment, which is why this is a separate
        transaction from the save.
        """
        written = 0
        for capture in photos.captures:
            if not capture.ok or capture.captured_at is None:
                continue
            ticket.photos.append(
                TicketPhoto(
                    camera_no=capture.camera_no,
                    file_path=capture.relative_path,
                    captured_at=capture.captured_at,
                )
            )
            written += 1
        return written

    # --------------------------------------------------------- prune

    def prune(self) -> int:
        """Delete photographs older than the retention period.

        Returns how many went. Zero days means keep everything, which is the
        default: a site that wants a year of evidence is not second-guessed,
        and photographs are the one thing nobody wants deleted by surprise.
        """
        if self.retention_days <= 0 or not self.photos_dir.exists():
            return 0
        cutoff = (self.now() - timedelta(days=self.retention_days)).timestamp()
        removed = 0
        for path in self.photos_dir.glob("*.jpg"):
            try:
                if path.stat().st_mtime >= cutoff:
                    continue
                path.unlink()
            except OSError:
                log.warning("could not remove the old photograph %s", path)
                continue
            removed += 1
        if removed:
            log.info("removed %s photograph(s) older than %s days", removed, self.retention_days)
        return removed


def filename_for(ticket_number: str, camera_no: int, at: datetime) -> str:
    """`bill_TSW-26-27-000147_cam1_20261224_181500.jpg`.

    The convention is the predecessor's (FR-1805 parses it). Only the
    separators in the ticket number are replaced, because `TSW/26-27/000147`
    cannot be a Windows filename.
    """
    safe = "".join(character if character.isalnum() else "-" for character in ticket_number)
    return f"bill_{safe}_cam{camera_no}_{at:%Y%m%d_%H%M%S}.jpg"


def _join(parts: Iterable[str]) -> str:
    items = list(parts)
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} and {items[-1]}"
