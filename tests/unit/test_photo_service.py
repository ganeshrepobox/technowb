"""Photographs recorded against a ticket -- FR-816, FR-817.

The predecessor wrote the files and forgot them, and said nothing when a
camera failed (defect D25). Both halves are asserted here: what gets written
down, and what the operator is told when nothing could be.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pytest

from technowb.adapters.fake_camera import FakeCamera
from technowb.ports.camera import CameraError, CapturedImage, PreviewFrame
from technowb.services.photo_service import PhotoService, filename_for

AT = datetime(2026, 12, 24, 18, 15, 0)


def _service(tmp_path: Path, *cameras: object, retention_days: int = 0) -> PhotoService:
    return PhotoService(
        cameras=list(cameras),  # type: ignore[arg-type]
        photos_dir=tmp_path / "photos",
        data_root=tmp_path,
        retention_days=retention_days,
        now=lambda: AT,
    )


class TestFilename:
    def test_the_predecessors_convention_is_kept(self) -> None:
        """FR-1805 re-links an existing site's photographs by parsing this.
        A tidier name would orphan every photograph taken before the
        changeover."""
        assert filename_for("TSW/26-27/000147", 1, AT) == (
            "bill_TSW-26-27-000147_cam1_20261224_181500.jpg"
        )

    def test_separators_are_replaced_because_windows_refuses_them(self) -> None:
        assert "/" not in filename_for("A/B", 2, AT)


class TestCapture:
    def test_a_photograph_is_written_and_located(self, tmp_path: Path) -> None:
        service = _service(tmp_path, FakeCamera(1))
        captured = service.capture_for("TSW/26-27/000147")

        assert len(captured.paths) == 1
        written = captured.paths[0]
        assert written.exists()
        assert written.read_bytes()[:2] == b"\xff\xd8"  # a JPEG

    def test_the_stored_path_is_relative_to_the_data_root(self, tmp_path: Path) -> None:
        """FR-1607 and defect D10: an absolute path in a row breaks the
        moment the data is restored onto another machine -- and the table's
        own CHECK constraint refuses one."""
        service = _service(tmp_path, FakeCamera(1))
        capture = service.capture_for("T-1").captures[0]
        assert capture.relative_path == f"photos/{filename_for('T-1', 1, AT)}"
        assert ":" not in capture.relative_path
        assert "\\" not in capture.relative_path

    def test_both_cameras(self, tmp_path: Path) -> None:
        service = _service(tmp_path, FakeCamera(1), FakeCamera(2))
        captured = service.capture_for("T-1")
        assert [c.camera_no for c in captured.captures] == [1, 2]
        assert len(captured.paths) == 2

    def test_no_cameras_is_not_a_failure(self, tmp_path: Path) -> None:
        """Most sites run one camera; some run none. Neither is an error."""
        captured = _service(tmp_path).capture_for("T-1")
        assert captured.captures == ()
        assert captured.warning == ""


class TestFailureIsVisible:
    def test_a_failed_capture_is_reported_not_swallowed(self, tmp_path: Path) -> None:
        """FR-817, defect D25. The whole point of this phase."""
        service = _service(tmp_path, FakeCamera(1, fails=True))
        captured = service.capture_for("T-1")

        assert captured.paths == ()
        assert captured.failures[0].camera_no == 1
        assert "No photograph was taken" in captured.warning

    def test_the_warning_says_what_it_means_for_the_operator(self, tmp_path: Path) -> None:
        """ "Camera 2 failed" invites a shrug. The consequence does not."""
        captured = _service(tmp_path, FakeCamera(1, fails=True)).capture_for("T-1")
        assert "this weighment" in captured.warning
        assert "The ticket is saved" in captured.warning

    def test_one_camera_of_two_failing_names_the_one(self, tmp_path: Path) -> None:
        service = _service(tmp_path, FakeCamera(1), FakeCamera(2, fails=True))
        captured = service.capture_for("T-1")
        assert len(captured.paths) == 1
        assert "camera 2" in captured.warning
        assert "camera 1" not in captured.warning

    def test_an_unexpected_error_is_caught_too(self, tmp_path: Path) -> None:
        """A capture must not be able to lose a committed weighment, so the
        net is wider than CameraError."""

        class Exploding:
            number = 1
            description = "broken"
            is_open = True

            def open(self) -> bool:
                return True

            def close(self) -> None:
                return None

            def latest_preview(self) -> PreviewFrame | None:
                return None

            def capture(self) -> CapturedImage:
                raise ZeroDivisionError("something silly")

        captured = _service(tmp_path, Exploding()).capture_for("T-1")
        assert captured.paths == ()
        assert "something silly" in captured.warning

    def test_an_unwritable_folder_is_reported(self, tmp_path: Path) -> None:
        """A full disk or a folder on a disconnected share."""
        blocked = tmp_path / "photos"
        blocked.write_text("not a directory")
        service = _service(tmp_path, FakeCamera(1))
        captured = service.capture_for("T-1")
        assert captured.paths == ()
        assert captured.warning != ""

    def test_a_preview_frame_is_flagged(self, tmp_path: Path) -> None:
        """FR-818: still evidence, but not the picture the operator thinks
        they have."""

        class Degraded(FakeCamera):
            def capture(self) -> CapturedImage:
                image = super().capture()
                return CapturedImage(
                    jpeg=image.jpeg,
                    width=image.width,
                    height=image.height,
                    from_main_stream=False,
                )

        captured = _service(tmp_path, Degraded(1)).capture_for("T-1")
        assert captured.paths != ()
        assert "preview frame" in captured.warning


class TestPrune:
    def test_nothing_is_deleted_by_default(self, tmp_path: Path) -> None:
        """Photographs are the one thing nobody wants deleted by surprise."""
        service = _service(tmp_path, FakeCamera(1))
        service.capture_for("T-1")
        assert service.prune() == 0

    def test_old_photographs_go(self, tmp_path: Path) -> None:
        service = _service(tmp_path, FakeCamera(1), retention_days=30)
        written = service.capture_for("T-1").paths[0]
        import os

        ancient = AT.timestamp() - 60 * 24 * 3600
        os.utime(written, (ancient, ancient))

        assert service.prune() == 1
        assert not written.exists()

    def test_recent_photographs_stay(self, tmp_path: Path) -> None:
        service = _service(tmp_path, FakeCamera(1), retention_days=30)
        written = service.capture_for("T-1").paths[0]
        import os

        recent = AT.timestamp() - 5 * 24 * 3600
        os.utime(written, (recent, recent))

        assert service.prune() == 0
        assert written.exists()


class TestFakeCamera:
    def test_it_produces_a_real_jpeg(self) -> None:
        camera = FakeCamera(1)
        camera.open()
        image = camera.capture()
        assert image.jpeg[:2] == b"\xff\xd8"
        assert (image.width, image.height) == (640, 360)

    def test_a_closed_camera_refuses(self) -> None:
        with pytest.raises(CameraError):
            FakeCamera(1).capture()

    def test_the_preview_is_raw_rgb_of_the_declared_size(self) -> None:
        camera = FakeCamera(1, width=64, height=36)
        camera.open()
        frame = camera.latest_preview()
        assert frame is not None
        assert len(frame.rgb) == 64 * 36 * 3
