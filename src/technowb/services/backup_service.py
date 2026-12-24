"""Backup, verification, retention and restore -- §17.

There is **no working automatic backup in the predecessor at all**: its
backup module is dead code that raises `NameError` if invoked (defect D17).
The only copies it ever takes are the pre-wipe ones before a reset. In
practice the product has been relying on the project folder happening to sit
inside OneDrive.

Four things make this a backup rather than a copy:

**The database is copied through SQLite's own backup API**, not by copying
the file. A live SQLite database in WAL mode is a file *plus* a write-ahead
log; copying the file alone can capture a torn state, and a backup that
restores to a corrupt database is worse than none because it is believed.

**Every archive is verified after writing** (FR-1704) -- the zip is tested
and the database inside it is opened and `PRAGMA integrity_check` run. An
unverified backup is a hope.

**Secrets are excluded, never copied** (FR-1701). They are DPAPI blobs bound
to the machine that wrote them, so they could not be restored elsewhere
anyway -- and an archive that carries the SMTP password out of the building
is the shape of defect D14.

**Restore writes a safety copy first** (FR-1705). The most dangerous moment
in any backup system is the restore, and the thing most likely to be
destroyed is the data that was there a second ago.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from technowb import paths
from technowb.core.settings_registry import secret_keys
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import Session

__all__ = ["BackupError", "BackupRecord", "BackupService", "BackupStatus", "restore_archive"]

log = logging.getLogger(__name__)

MANIFEST_NAME = "manifest.json"
DATABASE_NAME = "technowb.db"
SETTINGS_NAME = "settings.json"
PHOTOS_PREFIX = "photos/"

#: Written into every manifest so a future version can tell what it is
#: looking at before it tries to restore it.
ARCHIVE_FORMAT = 1


class BackupError(Exception):
    """A backup or restore failed, with a reason the operator can act on."""


@dataclass(frozen=True, slots=True)
class BackupRecord:
    """One archive on disk."""

    path: Path
    created_at: datetime
    size_bytes: int
    ticket_count: int = 0
    verified: bool = True

    @property
    def size_mb(self) -> float:
        return self.size_bytes / (1024 * 1024)

    @property
    def description(self) -> str:
        return (
            f"{self.created_at:%d-%m-%Y %H:%M} -- {self.ticket_count} ticket(s), "
            f"{self.size_mb:.1f} MB"
        )


@dataclass(frozen=True, slots=True)
class BackupStatus:
    """FR-1706: what the operator and the diagnostics screen are shown."""

    last: BackupRecord | None
    count: int
    stale_after: timedelta
    now: datetime

    @property
    def is_stale(self) -> bool:
        """FR-1706. No backup at all counts as stale -- loudly."""
        if self.last is None:
            return True
        return (self.now - self.last.created_at) > self.stale_after

    @property
    def message(self) -> str:
        if self.last is None:
            return "No backup has ever been taken. The site's records are not protected."
        age = self.now - self.last.created_at
        hours = int(age.total_seconds() // 3600)
        summary = (
            f"Last backup {self.last.created_at:%d-%m-%Y %H:%M} "
            f"({self.last.size_mb:.1f} MB, {self.count} kept)"
        )
        if self.is_stale:
            return f"{summary} -- {hours} hours ago. This is overdue."
        return summary


class _Clock(Protocol):
    def __call__(self) -> datetime: ...


@dataclass
class BackupService:
    """Takes, verifies, prunes and lists backups."""

    audit: AuditTrail
    clock: _Clock
    database_path: Path
    backups_dir: Path
    photos_dir: Path
    #: FR-1702. Older archives beyond this are pruned.
    retention: int = 30
    #: FR-1703. A backup that lives only on the failed disk is not a backup.
    secondary_dir: Path | None = None
    #: FR-1706.
    stale_after_hours: int = 48
    #: Injected so a backup can carry the settings without this service
    #: knowing how settings are stored.
    settings_snapshot: dict[str, str] | None = None

    # ------------------------------------------------------------ taking

    def create(self, session: Session | None = None, *, reason: str = "scheduled") -> BackupRecord:
        """Write one verified archive, copy it onward, and prune.

        ``session`` is optional because the scheduler has no signed-in user
        at 23:30. When there is one, the backup is audited against them.
        """
        now = self.clock()
        self.backups_dir.mkdir(parents=True, exist_ok=True)
        target = self.backups_dir / f"technowb-backup-{now:%Y%m%d-%H%M%S}.zip"

        try:
            record = self._write(target, now)
        except Exception as exc:
            log.exception("backup failed")
            raise BackupError(f"The backup could not be written: {exc}") from exc

        # FR-1704: verified after writing, or it does not count as taken.
        self._verify(target)

        self._copy_to_secondary(target)
        self._prune()

        if session is not None:
            self.audit.record(
                session,
                AuditEvent.BACKUP_TAKEN,
                f"Backup written to {target.name} ({record.size_mb:.1f} MB)",
                entity_type="backup",
                entity_id=target.name,
                new_value={"reason": reason, "tickets": record.ticket_count},
            )
        log.info("backup written: %s (%.1f MB)", target, record.size_mb)
        return record

    def _write(self, target: Path, now: datetime) -> BackupRecord:
        ticket_count = 0
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
            # Likewise staged outside the backups folder: the copy picks up
            # its own `-wal` and `-shm` siblings while it is being written.
            with tempfile.TemporaryDirectory(prefix="technowb-backup-") as scratch:
                staged = Path(scratch) / DATABASE_NAME
                ticket_count = self._copy_database(staged)
                archive.write(staged, DATABASE_NAME)

            if self.settings_snapshot is not None:
                archive.writestr(
                    SETTINGS_NAME,
                    json.dumps(self._safe_settings(), indent=2, sort_keys=True),
                )

            if self.photos_dir.is_dir():
                for photo in sorted(self.photos_dir.rglob("*")):
                    if photo.is_file():
                        archive.write(
                            photo, PHOTOS_PREFIX + str(photo.relative_to(self.photos_dir))
                        )

            archive.writestr(
                MANIFEST_NAME,
                json.dumps(
                    {
                        "format": ARCHIVE_FORMAT,
                        "created_at": now.isoformat(),
                        "ticket_count": ticket_count,
                        "database": DATABASE_NAME,
                        "secrets_excluded": True,
                    },
                    indent=2,
                ),
            )

        return BackupRecord(
            path=target,
            created_at=now,
            size_bytes=target.stat().st_size,
            ticket_count=ticket_count,
        )

    def _copy_database(self, destination: Path) -> int:
        """Copy the live database through SQLite's backup API.

        Not `shutil.copy`. A database in WAL mode is a file plus a
        write-ahead log, and copying the file alone can capture a torn
        state -- which produces an archive that restores to a corrupt
        database and is believed, because it looked like a backup.
        """
        source = sqlite3.connect(f"file:{self.database_path}?mode=ro", uri=True)
        try:
            copy = sqlite3.connect(destination)
            try:
                source.backup(copy)
                row = copy.execute("SELECT COUNT(*) FROM tickets").fetchone()
                return int(row[0]) if row else 0
            finally:
                copy.close()
        finally:
            source.close()

    def _safe_settings(self) -> dict[str, str]:
        """FR-1701: secrets excluded, not copied.

        They are DPAPI blobs bound to the machine that wrote them, so they
        would not restore anywhere else -- and an archive carrying the SMTP
        password out of the building is defect D14 by another route.
        """
        snapshot = dict(self.settings_snapshot or {})
        for key in secret_keys():
            snapshot.pop(key, None)
        return snapshot

    # -------------------------------------------------------- verifying

    def _verify(self, archive_path: Path) -> None:
        """FR-1704. Archive integrity *and* a database consistency check.

        Testing the zip alone would pass an archive containing a perfectly
        stored corrupt database.
        """
        try:
            with zipfile.ZipFile(archive_path) as archive:
                broken = archive.testzip()
                if broken is not None:
                    raise BackupError(f"The backup archive is damaged at {broken}")
                names = set(archive.namelist())
                missing = {DATABASE_NAME, MANIFEST_NAME} - names
                if missing:
                    raise BackupError(f"The backup is missing {', '.join(sorted(missing))}")

                # Verified in a temporary directory, not beside the archive.
                # Opening a SQLite file creates `-wal` and `-shm` siblings
                # even read-only, and unlinking only the database left two
                # stray files per backup in the backups folder -- 730 a year
                # on a site taking daily backups.
                with tempfile.TemporaryDirectory(prefix="technowb-verify-") as scratch:
                    staged = Path(scratch) / DATABASE_NAME
                    staged.write_bytes(archive.read(DATABASE_NAME))
                    _check_database(staged)
        except BackupError:
            raise
        except Exception as exc:
            raise BackupError(f"The backup could not be verified: {exc}") from exc

    # ------------------------------------------------- secondary, prune

    def _copy_to_secondary(self, archive_path: Path) -> None:
        """FR-1703. A failure here is reported, not fatal.

        The primary copy is already written and verified; a USB stick that
        was unplugged must not discard it.
        """
        if self.secondary_dir is None:
            return
        try:
            self.secondary_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(archive_path, self.secondary_dir / archive_path.name)
        except OSError as exc:
            log.error(
                "the secondary backup target %s could not be written (%s). "
                "The primary backup is intact.",
                self.secondary_dir,
                exc,
            )

    def _prune(self) -> None:
        """FR-1702. Keep the newest N, in both targets."""
        for folder in (self.backups_dir, self.secondary_dir):
            if folder is None or not folder.is_dir():
                continue
            archives = sorted(
                folder.glob("technowb-backup-*.zip"),
                key=lambda item: item.stat().st_mtime,
                reverse=True,
            )
            for stale in archives[self.retention :]:
                try:
                    stale.unlink()
                    log.info("pruned old backup %s", stale.name)
                except OSError:
                    log.exception("could not prune %s", stale)

    # --------------------------------------------------------- listing

    def list_backups(self) -> list[BackupRecord]:
        """FR-1705: what the restore dialog offers, newest first."""
        if not self.backups_dir.is_dir():
            return []
        records: list[BackupRecord] = []
        for archive_path in sorted(self.backups_dir.glob("technowb-backup-*.zip")):
            records.append(describe_archive(archive_path))
        return sorted(records, key=lambda record: record.created_at, reverse=True)

    def status(self) -> BackupStatus:
        """FR-1706."""
        records = self.list_backups()
        return BackupStatus(
            last=records[0] if records else None,
            count=len(records),
            stale_after=timedelta(hours=self.stale_after_hours),
            now=self.clock(),
        )

    def is_due(self, *, at: datetime, scheduled_hour: int, scheduled_minute: int) -> bool:
        """FR-1700: whether the daily backup should run now.

        True when the scheduled time has passed today and no backup has been
        taken since it. Deliberately not a timer that fires at 23:30: a cabin
        PC is switched off at night, and a backup that only happens when the
        machine is awake at the right minute never happens.
        """
        scheduled = at.replace(
            hour=scheduled_hour, minute=scheduled_minute, second=0, microsecond=0
        )
        if at < scheduled:
            return False
        last = self.status().last
        return last is None or last.created_at < scheduled


# ----------------------------------------------------------- restoring


def describe_archive(archive_path: Path) -> BackupRecord:
    """Read an archive's manifest without extracting it -- FR-1705.

    The restore dialog shows the date and contents before anything is
    touched, because "pick a file and hope" is not a restore procedure.
    """
    created_at = datetime.fromtimestamp(archive_path.stat().st_mtime)
    tickets = 0
    verified = False
    try:
        with zipfile.ZipFile(archive_path) as archive:
            names = set(archive.namelist())
            verified = DATABASE_NAME in names
            if MANIFEST_NAME in names:
                manifest = json.loads(archive.read(MANIFEST_NAME))
                tickets = int(manifest.get("ticket_count", 0))
                stamp = manifest.get("created_at")
                if stamp:
                    created_at = datetime.fromisoformat(stamp)
    except (OSError, zipfile.BadZipFile, ValueError):
        log.exception("could not read %s", archive_path)
    return BackupRecord(
        path=archive_path,
        created_at=created_at,
        size_bytes=archive_path.stat().st_size,
        ticket_count=tickets,
        verified=verified,
    )


def restore_archive(
    archive_path: Path,
    *,
    database_path: Path,
    photos_dir: Path,
    safety_dir: Path,
    now: datetime,
) -> Path:
    """Replace the live data with an archive's -- FR-1705.

    **The application must have closed the database first.** This replaces
    the file; doing that under a live connection is how a restore corrupts
    the thing it was asked to rescue.

    A safety copy of the current database is written before anything is
    overwritten, and its path is returned. The most dangerous moment in any
    backup system is the restore, and what it is most likely to destroy is
    the data that was there a second ago.
    """
    if not archive_path.is_file():
        raise BackupError(f"There is no backup at {archive_path}")

    with zipfile.ZipFile(archive_path) as archive:
        if archive.testzip() is not None:
            raise BackupError("The backup archive is damaged and cannot be restored")
        if DATABASE_NAME not in set(archive.namelist()):
            raise BackupError("The backup does not contain a database")

        staged = database_path.with_suffix(".restoring")
        staged.write_bytes(archive.read(DATABASE_NAME))
        try:
            # Checked BEFORE the live database is touched, so a bad archive
            # costs nothing.
            _check_database(staged)
        except BackupError:
            staged.unlink(missing_ok=True)
            raise

        safety_dir.mkdir(parents=True, exist_ok=True)
        safety_copy = safety_dir / f"before-restore-{now:%Y%m%d-%H%M%S}.db"
        if database_path.is_file():
            shutil.copy2(database_path, safety_copy)

        # WAL and shared-memory siblings belong to the database being
        # replaced; leaving them would let SQLite reapply a log that no
        # longer matches the file.
        for suffix in ("-wal", "-shm"):
            Path(str(database_path) + suffix).unlink(missing_ok=True)
        staged.replace(database_path)

        photos = [name for name in archive.namelist() if name.startswith(PHOTOS_PREFIX)]
        if photos:
            photos_dir.mkdir(parents=True, exist_ok=True)
            for name in photos:
                destination = photos_dir / name[len(PHOTOS_PREFIX) :]
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(name))

    log.warning(
        "restored from %s; the previous database was saved to %s", archive_path, safety_copy
    )
    return safety_copy


def _check_database(path: Path) -> None:
    """`PRAGMA integrity_check`, which is the point of verifying at all."""
    connection = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        row = connection.execute("PRAGMA integrity_check").fetchone()
    except sqlite3.DatabaseError as exc:
        raise BackupError(f"The database in the backup is not readable: {exc}") from exc
    finally:
        connection.close()
    if not row or row[0] != "ok":
        raise BackupError(f"The database in the backup failed its integrity check: {row}")


def default_service(audit: AuditTrail, clock: _Clock, **overrides: object) -> BackupService:
    """A service pointed at the installed data tree."""
    return BackupService(
        audit=audit,
        clock=clock,
        database_path=paths.database_file(),
        backups_dir=paths.backups_dir(),
        photos_dir=paths.photos_dir(),
        **overrides,  # type: ignore[arg-type]
    )
