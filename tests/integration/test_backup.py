"""Backup, verification, retention and restore -- §17.

The predecessor has **no working backup at all**: its backup module is dead
code that raises `NameError` if invoked (defect D17), and the product has
been relying on the project folder happening to sit inside OneDrive.

The tests that matter are the ones about trust: that a damaged archive is
refused rather than restored, that a restore keeps a copy of what it
replaced, and that an archive carries no secrets out of the building.
"""

from __future__ import annotations

import json
import zipfile
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from technowb.adapters.db.models import Ticket
from technowb.app_context import AppContext, open_context
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import TicketDraft
from technowb.services.auth import Session
from technowb.services.backup_service import (
    DATABASE_NAME,
    MANIFEST_NAME,
    BackupError,
    BackupService,
    describe_archive,
    restore_archive,
)

NOW = datetime(2026, 6, 1, 23, 30)


def _ticking(count: int) -> Callable[[], datetime]:
    """A clock that advances a minute per call.

    Backups are named from the clock, so a frozen one would have every
    archive overwrite the last and retention would have nothing to prune.
    """
    stamps = iter([NOW + timedelta(minutes=index) for index in range(count + 2)])
    last = NOW

    def clock() -> datetime:
        nonlocal last
        last = next(stamps, last)
        return last

    return clock


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    return tmp_path


@pytest.fixture
def context(data_root: Path) -> Iterator[AppContext]:
    with open_context(data_root / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password="owner-pass-1")
        yield ctx


@pytest.fixture
def admin(context: AppContext) -> Session:
    signed_in = context.sign_in("owner", "owner-pass-1")
    for key in (
        "masters.auto_create_vehicle",
        "masters.auto_create_party",
        "masters.auto_create_material",
    ):
        context.settings.set(signed_in, key, True)
    context.commit()
    return signed_in


@pytest.fixture
def service(context: AppContext, data_root: Path) -> BackupService:
    return BackupService(
        audit=context.audit,
        clock=lambda: NOW,
        database_path=data_root / "technowb.db",
        backups_dir=data_root / "backups",
        photos_dir=data_root / "photos",
        settings_snapshot={"company.name": "Techno Scale", "email.password": "enc:hunter2"},
    )


def _save(context: AppContext, admin: Session) -> str:
    draft = TicketDraft(
        ticket_type=TicketType.TWO_VISIT,
        vehicle_number="TN38AB1234",
        party="Sri Venkateswara Traders",
        material="River Sand",
        movement=Movement.SALES,
        load_unload=LoadUnload.LOAD,
        first_weight=32500,
        second_weight=12000,
        payment_mode=PaymentMode.CASH,
    )
    ticket = context.ticket_service().save(
        admin,
        draft,
        status=TicketStatus.COMPLETED,
        weighment_charge=Decimal("150.00"),
        total_payable=Decimal("150.00"),
    )
    context.commit()
    return ticket.ticket_number


# ------------------------------------------------------------- taking


class TestTakingABackup:
    def test_it_writes_a_verified_archive(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        _save(context, admin)
        record = service.create(admin, reason="manual")

        assert record.path.is_file()
        assert record.size_bytes > 0
        assert record.ticket_count == 1
        with zipfile.ZipFile(record.path) as archive:
            assert DATABASE_NAME in archive.namelist()
            assert MANIFEST_NAME in archive.namelist()

    def test_the_database_is_copied_through_sqlite(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        """Not `shutil.copy`. A WAL-mode database is a file plus a log, and
        copying the file alone can capture a torn state -- producing an
        archive that restores to a corrupt database and is believed."""
        number = _save(context, admin)
        record = service.create(admin)

        with zipfile.ZipFile(record.path) as archive:
            extracted = record.path.parent / "extracted.db"
            extracted.write_bytes(archive.read(DATABASE_NAME))

        import sqlite3

        connection = sqlite3.connect(extracted)
        try:
            rows = connection.execute("SELECT ticket_number FROM tickets").fetchall()
            assert [row[0] for row in rows] == [
                number
            ], "the committed ticket is in the copy, so the WAL was included"
        finally:
            connection.close()

    def test_secrets_are_excluded(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        """FR-1701, and defect D14 by another route.

        They are DPAPI blobs bound to the machine that wrote them, so they
        would not restore elsewhere anyway -- and an archive carrying the
        SMTP password out of the building is exactly what D14 was.
        """
        record = service.create(admin)
        with zipfile.ZipFile(record.path) as archive:
            raw = archive.read("settings.json").decode()
        settings = json.loads(raw)

        assert "company.name" in settings
        assert "email.password" not in settings
        assert "hunter2" not in raw

    def test_photographs_are_included(
        self, context: AppContext, admin: Session, service: BackupService, data_root: Path
    ) -> None:
        """FR-1701. A photograph is the artefact that settles a dispute, so
        a backup without them protects the ledger and not the evidence."""
        photos = data_root / "photos"
        photos.mkdir(parents=True, exist_ok=True)
        (photos / "TSW-1.jpg").write_bytes(b"not really a jpeg")

        record = service.create(admin)
        with zipfile.ZipFile(record.path) as archive:
            assert "photos/TSW-1.jpg" in archive.namelist()

    def test_taking_a_backup_is_audited(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        from technowb.adapters.db.models import AuditLog

        service.create(admin, reason="manual")
        context.commit()
        entry = context.db.scalar(select(AuditLog).where(AuditLog.event_type == "BACKUP_TAKEN"))
        assert entry is not None
        assert entry.user_name == "Site Owner"

    def test_the_scheduler_needs_no_signed_in_user(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        """FR-1700 runs at 23:30, when nobody is signed in."""
        record = service.create(None, reason="scheduled")
        assert record.path.is_file()


# ---------------------------------------------------------- verifying


class TestVerification:
    def test_a_damaged_archive_is_refused(
        self, context: AppContext, admin: Session, service: BackupService, data_root: Path
    ) -> None:
        """FR-1704. An unverified backup is a hope."""
        record = service.create(admin)
        raw = bytearray(record.path.read_bytes())
        raw[len(raw) // 2] ^= 0xFF
        record.path.write_bytes(bytes(raw))

        with pytest.raises(BackupError):
            restore_archive(
                record.path,
                database_path=data_root / "technowb.db",
                photos_dir=data_root / "photos",
                safety_dir=data_root / "safety",
                now=NOW,
            )

    def test_an_archive_without_a_database_is_refused(
        self, service: BackupService, data_root: Path
    ) -> None:
        empty = data_root / "backups" / "technowb-backup-empty.zip"
        empty.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(empty, "w") as archive:
            archive.writestr("readme.txt", "nothing useful here")

        with pytest.raises(BackupError, match="does not contain a database"):
            restore_archive(
                empty,
                database_path=data_root / "technowb.db",
                photos_dir=data_root / "photos",
                safety_dir=data_root / "safety",
                now=NOW,
            )


# ---------------------------------------------------------- retention


class TestRetention:
    def test_old_backups_are_pruned(
        self, context: AppContext, admin: Session, data_root: Path
    ) -> None:
        """FR-1702."""
        service = BackupService(
            audit=context.audit,
            clock=_ticking(5),
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
            retention=3,
        )
        for _ in range(5):
            service.create(admin)

        assert len(service.list_backups()) == 3

    def test_the_newest_are_the_ones_kept(
        self, context: AppContext, admin: Session, data_root: Path
    ) -> None:
        service = BackupService(
            audit=context.audit,
            clock=_ticking(4),
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
            retention=2,
        )
        for _ in range(4):
            service.create(admin)

        kept = service.list_backups()
        assert len(kept) == 2
        assert kept[0].created_at > kept[1].created_at


class TestSecondaryTarget:
    def test_the_archive_is_copied_onward(
        self, context: AppContext, admin: Session, data_root: Path
    ) -> None:
        """FR-1703. A backup that lives only on the failed disk is not one."""
        secondary = data_root / "usb"
        service = BackupService(
            audit=context.audit,
            clock=lambda: NOW,
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
            secondary_dir=secondary,
        )
        record = service.create(admin)
        assert (secondary / record.path.name).is_file()

    def test_an_unreachable_secondary_does_not_lose_the_primary(
        self, context: AppContext, admin: Session, data_root: Path
    ) -> None:
        """A USB stick that was unplugged must not discard a backup that is
        already written and verified."""
        blocker = data_root / "blocked"
        blocker.write_text("I am a file, not a directory")

        service = BackupService(
            audit=context.audit,
            clock=lambda: NOW,
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
            secondary_dir=blocker / "backups",
        )
        record = service.create(admin)
        assert record.path.is_file(), "the primary survived"


# ------------------------------------------------------------- status


class TestStatus:
    def test_no_backup_is_reported_as_stale(self, service: BackupService) -> None:
        """FR-1706. The site has no protection at all, and must be told so."""
        status = service.status()
        assert status.last is None
        assert status.is_stale is True
        assert "not protected" in status.message

    def test_a_fresh_backup_is_not_stale(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        service.create(admin)
        status = service.status()
        assert status.is_stale is False
        assert "Last backup" in status.message

    def test_an_old_backup_is_reported_as_overdue(
        self, context: AppContext, admin: Session, data_root: Path
    ) -> None:
        taken_at = NOW
        service = BackupService(
            audit=context.audit,
            clock=lambda: taken_at,
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
            stale_after_hours=48,
        )
        service.create(admin)

        later = BackupService(
            audit=context.audit,
            clock=lambda: taken_at + timedelta(hours=72),
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
            stale_after_hours=48,
        )
        status = later.status()
        assert status.is_stale is True
        assert "overdue" in status.message


class TestSchedule:
    def test_a_backup_is_due_after_the_scheduled_time(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        """FR-1700, and deliberately not a timer that fires at 23:30: a cabin
        PC is switched off at night, and a backup that only happens when the
        machine is awake at the right minute never happens."""
        assert service.is_due(at=NOW, scheduled_hour=23, scheduled_minute=30) is True

    def test_nothing_is_due_before_the_scheduled_time(self, service: BackupService) -> None:
        morning = NOW.replace(hour=9, minute=0)
        assert service.is_due(at=morning, scheduled_hour=23, scheduled_minute=30) is False

    def test_a_backup_already_taken_today_is_not_due_again(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        service.create(admin)
        assert service.is_due(at=NOW, scheduled_hour=23, scheduled_minute=30) is False

    def test_yesterdays_backup_does_not_satisfy_today(
        self, context: AppContext, admin: Session, data_root: Path
    ) -> None:
        yesterday = NOW - timedelta(days=1)
        service = BackupService(
            audit=context.audit,
            clock=lambda: yesterday,
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
        )
        service.create(admin)

        today = BackupService(
            audit=context.audit,
            clock=lambda: NOW,
            database_path=data_root / "technowb.db",
            backups_dir=data_root / "backups",
            photos_dir=data_root / "photos",
        )
        assert today.is_due(at=NOW, scheduled_hour=23, scheduled_minute=30) is True


# ------------------------------------------------------------ restore


class TestRestore:
    def test_it_brings_the_tickets_back(
        self, context: AppContext, admin: Session, service: BackupService, data_root: Path
    ) -> None:
        """FR-1705. An untested restore path is not a backup strategy."""
        number = _save(context, admin)
        record = service.create(admin)

        database = data_root / "technowb.db"
        context.close()  # the file is replaced, so nothing may hold it open

        restore_archive(
            record.path,
            database_path=database,
            photos_dir=data_root / "photos",
            safety_dir=data_root / "safety",
            now=NOW,
        )

        with open_context(database, migrate=False) as restored:
            tickets = restored.db.scalars(select(Ticket)).all()
            assert [ticket.ticket_number for ticket in tickets] == [number]

    def test_the_previous_database_is_kept(
        self, context: AppContext, admin: Session, service: BackupService, data_root: Path
    ) -> None:
        """The most dangerous moment in any backup system is the restore,
        and what it is most likely to destroy is the data that was there a
        second ago."""
        _save(context, admin)
        record = service.create(admin)
        _save(context, admin)  # a second ticket, present only in the live file

        database = data_root / "technowb.db"
        context.close()

        safety = restore_archive(
            record.path,
            database_path=database,
            photos_dir=data_root / "photos",
            safety_dir=data_root / "safety",
            now=NOW,
        )

        assert safety.is_file()
        import sqlite3

        connection = sqlite3.connect(safety)
        try:
            count = connection.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
        finally:
            connection.close()
        assert count == 2, "the overwritten database is recoverable"

    def test_a_bad_archive_leaves_the_live_database_alone(
        self, context: AppContext, admin: Session, service: BackupService, data_root: Path
    ) -> None:
        """Checked BEFORE the live database is touched, so a bad archive
        costs nothing."""
        number = _save(context, admin)
        database = data_root / "technowb.db"
        context.close()
        # Read AFTER closing: closing checkpoints the WAL into the main
        # file, so a snapshot taken before it would differ for reasons that
        # have nothing to do with the restore.
        before = database.read_bytes()

        broken = data_root / "backups" / "technowb-backup-broken.zip"
        broken.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(broken, "w") as archive:
            archive.writestr(DATABASE_NAME, b"this is not a database")
            archive.writestr(MANIFEST_NAME, json.dumps({"format": 1}))

        with pytest.raises(BackupError):
            restore_archive(
                broken,
                database_path=database,
                photos_dir=data_root / "photos",
                safety_dir=data_root / "safety",
                now=NOW,
            )

        assert database.read_bytes() == before, "untouched"
        with open_context(database, migrate=False) as still_there:
            assert still_there.db.scalars(select(Ticket)).one().ticket_number == number

    def test_photographs_are_restored(
        self, context: AppContext, admin: Session, service: BackupService, data_root: Path
    ) -> None:
        photos = data_root / "photos"
        photos.mkdir(parents=True, exist_ok=True)
        (photos / "TSW-1.jpg").write_bytes(b"evidence")
        record = service.create(admin)

        (photos / "TSW-1.jpg").unlink()
        context.close()
        restore_archive(
            record.path,
            database_path=data_root / "technowb.db",
            photos_dir=photos,
            safety_dir=data_root / "safety",
            now=NOW,
        )
        assert (photos / "TSW-1.jpg").read_bytes() == b"evidence"

    def test_the_wal_siblings_are_removed(
        self, context: AppContext, admin: Session, service: BackupService, data_root: Path
    ) -> None:
        """A stale -wal belongs to the database being replaced. Leaving it
        lets SQLite reapply a log that no longer matches the file."""
        _save(context, admin)
        record = service.create(admin)
        database = data_root / "technowb.db"
        context.close()

        wal = Path(str(database) + "-wal")
        wal.write_bytes(b"stale log")
        restore_archive(
            record.path,
            database_path=database,
            photos_dir=data_root / "photos",
            safety_dir=data_root / "safety",
            now=NOW,
        )
        assert not wal.exists()


class TestDescribeArchive:
    def test_it_reads_the_manifest_without_extracting(
        self, context: AppContext, admin: Session, service: BackupService
    ) -> None:
        """FR-1705: the restore dialog shows the date and contents before
        anything is touched. 'Pick a file and hope' is not a procedure."""
        _save(context, admin)
        record = service.create(admin)

        described = describe_archive(record.path)
        assert described.ticket_count == 1
        assert described.created_at == NOW
        assert described.verified is True
        assert "1 ticket(s)" in described.description

    def test_an_unreadable_archive_is_described_as_unverified(self, data_root: Path) -> None:
        junk = data_root / "technowb-backup-junk.zip"
        junk.write_bytes(b"not a zip at all")
        described = describe_archive(junk)
        assert described.verified is False
