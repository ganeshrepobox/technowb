"""Resolving camera sources, and the credential bug -- FR-815, FR-820.

Most of this file is about one character. The owner's own camera password
is `Techno@2025`, and the predecessor's f-string composition turns it into a
URL FFmpeg reads as a host called `2025@192.168.1.108` (defect D29). The
camera has presumably never worked, and nothing said so.
"""

from __future__ import annotations

import pytest

from technowb.core.camera_source import (
    CameraKind,
    build_stream_url,
    encode_userinfo,
    normalise_stream_url,
    redact_url,
    resolve_camera_source,
)


class TestEncodeUserinfo:
    def test_an_at_sign_is_escaped(self) -> None:
        """FR-820, defect D29. The one that matters on the owner's site."""
        assert encode_userinfo("Techno@2025") == "Techno%402025"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (":", "%3A"),
            ("/", "%2F"),
            ("?", "%3F"),
            ("#", "%23"),
            ("[", "%5B"),
            ("]", "%5D"),
            (" ", "%20"),
            ("\\", "%5C"),
        ],
    )
    def test_every_character_that_would_end_the_userinfo(self, raw: str, expected: str) -> None:
        assert encode_userinfo(raw) == expected

    def test_ordinary_passwords_are_untouched(self) -> None:
        """An encoder that mangles a working password is worse than none."""
        assert encode_userinfo("admin123") == "admin123"
        assert encode_userinfo("a-b_c.d~e") == "a-b_c.d~e"

    def test_encoding_is_idempotent(self) -> None:
        """A password pasted in already-encoded form must survive.

        Encoding it again would give %2540 -- a camera that still refuses
        the password, and a defect indistinguishable from D29 itself.
        """
        once = encode_userinfo("Techno@2025")
        assert encode_userinfo(once) == once

    def test_a_lone_percent_is_escaped(self) -> None:
        """`50%` is a legitimate password. It is not an escape."""
        assert encode_userinfo("50%") == "50%25"
        assert encode_userinfo("50%zz") == "50%25zz"

    def test_non_ascii_is_encoded_as_utf8(self) -> None:
        assert encode_userinfo("pass\u00e9") == "pass%C3%A9"


class TestBuildStreamUrl:
    def test_the_live_camera(self) -> None:
        """The exact configuration recorded in AS-IS §A5."""
        assert build_stream_url(
            "192.168.1.108:554/cam/realmonitor?channel=1&subtype=0",
            username="admin",
            password="Techno@2025",
        ) == ("rtsp://admin:Techno%402025@192.168.1.108:554" "/cam/realmonitor?channel=1&subtype=0")

    def test_without_credentials(self) -> None:
        assert build_stream_url("192.168.1.108:554/stream") == "rtsp://192.168.1.108:554/stream"

    def test_a_username_with_no_password(self) -> None:
        assert build_stream_url("10.0.0.5", username="admin") == "rtsp://admin@10.0.0.5"

    def test_a_blank_host_builds_nothing(self) -> None:
        assert build_stream_url("   ") == ""

    def test_a_complete_url_in_the_host_field_is_normalised(self) -> None:
        """Pasting the whole URL in is what an installer actually does."""
        assert (
            build_stream_url("rtsp://admin:Techno@2025@192.168.1.108:554/stream")
            == "rtsp://admin:Techno%402025@192.168.1.108:554/stream"
        )


class TestNormaliseStreamUrl:
    def test_a_url_the_predecessor_composed_is_repaired(self) -> None:
        """The authority is read from the *right*: the host is what follows
        the last `@`, which is what FFmpeg gets wrong."""
        assert (
            normalise_stream_url("rtsp://admin:Techno@2025@192.168.1.108:554/cam?channel=1")
            == "rtsp://admin:Techno%402025@192.168.1.108:554/cam?channel=1"
        )

    def test_a_url_without_credentials_is_unchanged(self) -> None:
        assert normalise_stream_url("rtsp://192.168.1.108:554/stream") == (
            "rtsp://192.168.1.108:554/stream"
        )

    def test_an_at_sign_in_the_path_is_not_mistaken_for_userinfo(self) -> None:
        """The authority ends at the first `/`. An `@` after it is path."""
        assert normalise_stream_url("rtsp://192.168.1.108/live@main") == (
            "rtsp://192.168.1.108/live@main"
        )

    def test_explicit_credentials_replace_what_the_url_carries(self) -> None:
        """A site keeps the password in the settings field, where it is
        stored as a DPAPI secret, not in the source field (D14)."""
        assert (
            normalise_stream_url(
                "rtsp://old:stale@192.168.1.108/stream",
                username="admin",
                password="Techno@2025",
            )
            == "rtsp://admin:Techno%402025@192.168.1.108/stream"
        )

    def test_something_that_is_not_a_url_is_returned_as_given(self) -> None:
        assert normalise_stream_url("0") == "0"


class TestRedactUrl:
    def test_the_password_is_removed(self) -> None:
        """D14: the predecessor wrote whole RTSP URLs into its log file."""
        assert redact_url("rtsp://admin:Techno%402025@192.168.1.108/stream") == (
            "rtsp://admin:***@192.168.1.108/stream"
        )

    def test_a_url_with_no_password_is_unchanged(self) -> None:
        assert redact_url("rtsp://192.168.1.108/stream") == "rtsp://192.168.1.108/stream"


class TestResolveCameraSource:
    def test_a_digit_is_a_usb_index(self) -> None:
        """K14: the predecessor's first rule, and still the common case --
        most sites run a webcam on the cabin PC."""
        source = resolve_camera_source("0")
        assert source.kind is CameraKind.DEVICE_INDEX
        assert source.device_index == 0

    def test_a_url_is_a_network_stream(self) -> None:
        source = resolve_camera_source("rtsp://192.168.1.108/stream")
        assert source.kind is CameraKind.NETWORK_URL
        assert source.address == "rtsp://192.168.1.108/stream"

    def test_a_url_gets_the_configured_credentials(self) -> None:
        source = resolve_camera_source(
            "rtsp://192.168.1.108:554/cam", username="admin", password="Techno@2025"
        )
        assert source.address == "rtsp://admin:Techno%402025@192.168.1.108:554/cam"

    def test_a_bare_address_becomes_a_url(self) -> None:
        """How these cameras are written on an installation sheet."""
        source = resolve_camera_source("192.168.1.108:554/cam", username="admin", password="p@ss")
        assert source.kind is CameraKind.NETWORK_URL
        assert source.address == "rtsp://admin:p%40ss@192.168.1.108:554/cam"

    def test_nothing_configured(self) -> None:
        source = resolve_camera_source("")
        assert source.kind is CameraKind.NONE
        assert source.is_configured is False

    @pytest.mark.parametrize("raw", ["C:/video/demo.mp4", "demo.mp4", r"D:\clips\truck.avi"])
    def test_a_file_is_passed_through(self, raw: str) -> None:
        """Preserved from the predecessor: a video file is a valid source,
        and it is how the product gets demonstrated without a camera."""
        source = resolve_camera_source(raw)
        assert source.kind is CameraKind.OTHER
        assert source.address == raw

    def test_the_description_never_carries_the_password(self) -> None:
        """What goes on the screen, in the log and in an audit entry."""
        source = resolve_camera_source(
            "192.168.1.108:554/cam", username="admin", password="Techno@2025"
        )
        assert "Techno" not in source.description
        assert source.description == "rtsp://admin:***@192.168.1.108:554/cam"

    def test_a_usb_camera_describes_itself_plainly(self) -> None:
        assert resolve_camera_source("1").description == "USB camera 1"
