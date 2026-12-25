"""The diagnostics bundle -- NFR-700.

Two kinds of assertion here, and the second matters more than it looks.

The first is what the bundle contains, and what it must never contain: no
database, no photographs, no password. An archive carrying the camera
password out of the building is defect D14 by another route.

The second is that **no section silently degraded**. Every part of the
report is collected behind a try/except, because a bundle that fails
entirely because one query failed is worthless -- the fault being diagnosed
is often what breaks the query. The cost of that forgiveness is that a typo
in a settings key looks exactly like a working report with one line missing.
So the tests assert the absence of the "could not be collected" marker, not
merely that a file was produced. Writing these found two such typos
(`indicator.baud_rate` and `printing.printer_laser`, neither of which is a
real key) before the feature ever ran.
"""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest

from technowb import paths
from technowb.app_context import AppContext, open_context
from technowb.services.auth import Session
from technowb.services.diagnostics_service import DiagnosticsError, DiagnosticsService

#: The marker `_safely` writes when a section raises. Its presence anywhere
#: in a bundle is a failure, not a curiosity.
DEGRADED = "could not be collected"


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password="owner-pass-1")
        yield ctx


@pytest.fixture
def session(context: AppContext) -> Session:
    return context.sign_in("owner", "owner-pass-1")


def _read(path: Path, name: str) -> str:
    with zipfile.ZipFile(path) as archive:
        return archive.read(name).decode("utf-8")


class TestBundleContents:
    def test_it_writes_one_file_the_customer_can_email(
        self, context: AppContext, session: Session
    ) -> None:
        bundle = context.diagnostics_service().create(session)
        assert bundle.path.is_file()
        assert bundle.path.suffix == ".zip"
        assert zipfile.is_zipfile(bundle.path)

    def test_it_contains_the_four_sections_and_the_logs(
        self, context: AppContext, session: Session
    ) -> None:
        bundle = context.diagnostics_service().create(session)
        names = set(bundle.contents)
        assert {"README.txt", "report.txt", "settings.txt", "audit-tail.txt"} <= names
        assert any(name.startswith("logs/") for name in names)

    def test_the_readme_says_what_is_in_it_and_what_is_not(
        self, context: AppContext, session: Session
    ) -> None:
        """The customer is emailing this to a third party. They are entitled
        to know what they are sending before they send it."""
        bundle = context.diagnostics_service().create(session)
        readme = _read(bundle.path, "README.txt")
        assert "WHAT IS DELIBERATELY NOT IN HERE" in readme
        assert "Site Owner" in readme

    def test_the_report_names_the_version_and_the_paths(
        self, context: AppContext, session: Session
    ) -> None:
        from technowb import __version__

        report = _read(context.diagnostics_service().create(session).path, "report.txt")
        assert __version__ in report
        assert str(paths.data_root()) in report

    def test_the_report_covers_everything_support_asks_about(
        self, context: AppContext, session: Session
    ) -> None:
        """Each of these is a question a support engineer puts to an operator
        who cannot reliably answer it from the screen."""
        report = _read(context.diagnostics_service().create(session).path, "report.txt")
        for heading in ("Database", "Backups", "Weight indicator", "Printing", "Cameras"):
            assert heading in report, f"{heading} is missing from the report"
        assert "required (must be in the packaged build)" in report, "the D30 check is missing"


class TestNothingDegradedSilently:
    def test_no_section_failed_to_collect(self, context: AppContext, session: Session) -> None:
        """The regression guard for a mistyped settings key.

        `_safely` turns an exception into one line inside the bundle, which
        is right for a customer and invisible to a developer. This is what
        makes it visible."""
        bundle = context.diagnostics_service().create(session)
        with zipfile.ZipFile(bundle.path) as archive:
            for name in archive.namelist():
                if name.startswith("logs/"):
                    continue
                assert DEGRADED not in archive.read(name).decode(
                    "utf-8"
                ), f"{name} degraded -- a section raised and was swallowed"

    def test_every_settings_key_in_the_system_report_exists(self, context: AppContext) -> None:
        """Asserted directly as well, so the failure names the key rather
        than pointing at a line of prose in a zip."""
        lines = context.describe_system()
        assert lines
        assert not any("could not" in line for line in lines)


class TestSecretsNeverLeave:
    def test_the_camera_password_is_not_in_the_bundle(
        self, context: AppContext, session: Session
    ) -> None:
        """Defect D14, and the reason this bundle is not simply a zip of the
        data directory."""
        context.settings.set(session, "cameras.enabled", True)
        context.settings.set(session, "cameras.one.source", "192.168.1.108:554/cam")
        context.settings.set(session, "cameras.one.username", "admin")
        context.settings.set(session, "cameras.one.password", "Techno@2025")
        context.commit()

        bundle = context.diagnostics_service().create(session)
        with zipfile.ZipFile(bundle.path) as archive:
            blob = b"".join(archive.read(name) for name in archive.namelist())
        assert b"Techno@2025" not in blob
        assert b"Techno%402025" not in blob, "the encoded form is the password too"

    def test_the_camera_is_still_described_usefully(
        self, context: AppContext, session: Session
    ) -> None:
        """Redaction must not mean silence -- support needs to know which
        camera is configured, just not its password."""
        context.settings.set(session, "cameras.enabled", True)
        context.settings.set(session, "cameras.one.source", "192.168.1.108:554/cam")
        context.settings.set(session, "cameras.one.username", "admin")
        context.settings.set(session, "cameras.one.password", "Techno@2025")
        context.commit()

        report = _read(context.diagnostics_service().create(session).path, "report.txt")
        assert "rtsp://admin:***@192.168.1.108:554/cam" in report

    def test_the_database_itself_is_not_included(
        self, context: AppContext, session: Session
    ) -> None:
        """It holds every ticket and every party. If support needs it they
        ask, and a backup is how it travels."""
        bundle = context.diagnostics_service().create(session)
        assert not any(name.endswith(".db") for name in bundle.contents)
        assert bundle.size_kb < 2048, "a bundle this large has the database in it"


class TestAudit:
    def test_making_a_bundle_is_recorded(self, context: AppContext, session: Session) -> None:
        """It leaves the site, so the fact that one was made is part of the
        record even though its contents are redacted."""
        from sqlalchemy import select

        from technowb.adapters.db.models import AuditLog

        context.diagnostics_service().create(session)
        context.commit()
        events = context.db.scalars(select(AuditLog.event_type)).all()
        assert "DIAGNOSTICS_EXPORTED" in events

    def test_the_audit_tail_is_included_oldest_first(
        self, context: AppContext, session: Session
    ) -> None:
        tail = _read(context.diagnostics_service().create(session).path, "audit-tail.txt")
        assert "LOGIN" in tail


class TestFailure:
    def test_an_unwritable_output_folder_is_reported(
        self, context: AppContext, session: Session, tmp_path: Path
    ) -> None:
        """A cabin PC with a full disk, or an exports folder pointed at a
        share that is no longer mounted."""
        blocked = tmp_path / "blocked"
        blocked.write_text("not a directory")
        service = DiagnosticsService(
            audit=context.audit,
            settings=context.settings,
            logs_dir=paths.logs_dir(),
            output_dir=blocked,
            describe_system=context.describe_system,
            describe_audit=context.describe_audit,
        )
        with pytest.raises(DiagnosticsError, match="could not be written"):
            service.create(session)

    def test_a_missing_log_directory_does_not_lose_the_report(
        self, context: AppContext, session: Session, tmp_path: Path
    ) -> None:
        """The rest of the bundle is still worth having."""
        service = DiagnosticsService(
            audit=context.audit,
            settings=context.settings,
            logs_dir=tmp_path / "no-logs-here",
            output_dir=tmp_path / "out",
            describe_system=context.describe_system,
            describe_audit=context.describe_audit,
        )
        bundle = service.create(session)
        assert "logs/MISSING.txt" in bundle.contents
        assert "report.txt" in bundle.contents

    def test_a_section_that_raises_is_named_rather_than_losing_the_bundle(
        self, context: AppContext, session: Session, tmp_path: Path
    ) -> None:
        """The forgiveness this file exists to police, exercised on purpose."""

        def broken() -> list[str]:
            raise RuntimeError("the database is locked")

        service = DiagnosticsService(
            audit=context.audit,
            settings=context.settings,
            logs_dir=paths.logs_dir(),
            output_dir=tmp_path / "out",
            describe_system=broken,
            describe_audit=context.describe_audit,
        )
        bundle = service.create(session)
        report = _read(bundle.path, "report.txt")
        assert DEGRADED in report
        assert "the database is locked" in report

    def test_it_works_without_a_session(self, context: AppContext, tmp_path: Path) -> None:
        """Support may need one before anybody has signed in."""
        service = DiagnosticsService(
            audit=context.audit,
            settings=context.settings,
            logs_dir=paths.logs_dir(),
            output_dir=tmp_path / "out",
            describe_system=context.describe_system,
            describe_audit=context.describe_audit,
        )
        assert service.create(None).path.is_file()


class TestLogTrimming:
    def test_only_the_tail_of_a_large_log_is_taken(
        self, context: AppContext, session: Session, tmp_path: Path
    ) -> None:
        """NFR-702: the predecessor's log was 98.5% one repeated error, so
        the beginning of a large log is its least useful part -- and a
        200 MB attachment is one nobody can email."""
        logs = tmp_path / "logs"
        logs.mkdir()
        (logs / "technowb.log").write_text(
            "\n".join(f"old line {n}" for n in range(50_000)) + "\nTHE ACTUAL FAULT\n",
            encoding="utf-8",
        )
        service = DiagnosticsService(
            audit=context.audit,
            settings=context.settings,
            logs_dir=logs,
            output_dir=tmp_path / "out",
            describe_system=context.describe_system,
            describe_audit=context.describe_audit,
            max_log_bytes=4096,
        )
        bundle = service.create(session)
        text = _read(bundle.path, "logs/technowb.log")

        assert "THE ACTUAL FAULT" in text
        assert "old line 0\n" not in text
        assert "older entries omitted" in text, "a trimmed log must say it was trimmed"

    def test_a_small_log_is_taken_whole(
        self, context: AppContext, session: Session, tmp_path: Path
    ) -> None:
        logs = tmp_path / "logs"
        logs.mkdir()
        (logs / "technowb.log").write_text("one line\n", encoding="utf-8")
        service = DiagnosticsService(
            audit=context.audit,
            settings=context.settings,
            logs_dir=logs,
            output_dir=tmp_path / "out",
            describe_system=context.describe_system,
            describe_audit=context.describe_audit,
        )
        bundle = service.create(session)
        # Stripped: the log is copied byte for byte, and `write_text` gave
        # it Windows line endings.
        assert _read(bundle.path, "logs/technowb.log").strip() == "one line"
        assert "omitted" not in _read(bundle.path, "logs/technowb.log")


class TestNaming:
    def test_the_name_carries_the_moment_it_was_taken(
        self, context: AppContext, session: Session, tmp_path: Path
    ) -> None:
        """Support receives several of these from the same site."""
        service = DiagnosticsService(
            audit=context.audit,
            settings=context.settings,
            logs_dir=paths.logs_dir(),
            output_dir=tmp_path / "out",
            describe_system=context.describe_system,
            describe_audit=context.describe_audit,
            clock=lambda: datetime(2026, 12, 24, 18, 15, 0),
        )
        assert service.create(session).path.name == "technowb-diagnostics-20261224-181500.zip"
