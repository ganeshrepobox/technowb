"""Composition root -- where the adapters are wired to the services.

Everything above this line is testable without a database, a serial port or
Qt, because nothing above it knows which implementation it is talking to.
This module is the one place that does.

**One long-lived database session.** FR-100 makes this a single-PC,
single-process product, and the UI is single-threaded, so a session per
action would buy isolation nobody needs while making the settings cache
incoherent. Writes commit explicitly at the end of each action; a failure
rolls back to the last commit. The weighment save path, which must commit a
ticket and its photographs and its audit entry together (FR-1605), uses
``engine.session_scope`` for its own transaction instead.

**No default Admin account.** A fresh installation has no users at all, and
the application refuses to go further than the first-run screen until the
owner has created one. Shipping an account whose password is printed in the
manual is the other half of defect D15 -- and the half that would still be a
hazard even with the silent reset fixed.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session as DbSession

from technowb import paths
from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.masters_repository import MastersRepository
from technowb.adapters.db.models import User
from technowb.adapters.db.repositories import (
    SqlAuditSink,
    SqlSettingsStore,
    SqlUserRepository,
)
from technowb.adapters.db.ticket_repository import TicketRepository
from technowb.adapters.dpapi_secrets import DpapiSecretProtector, dpapi_available
from technowb.core.camera_source import CameraSource, resolve_camera_source
from technowb.core.numbering import NumberingError, TicketNumberFormat
from technowb.core.permissions import Role
from technowb.core.settings_registry import SettingGroup, group_specs
from technowb.core.stability import StabilityConfig
from technowb.core.types import GstTreatment
from technowb.core.validation import WeightLimits
from technowb.ports.camera import Camera
from technowb.ports.printer import PrintTarget
from technowb.ports.secrets import SecretProtectionUnavailable
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import (
    AuthenticationError,
    PasswordPolicy,
    Session,
    authenticate,
    hash_password,
    needs_rehash,
)
from technowb.services.backup_service import BackupRecord, BackupService
from technowb.services.diagnostics_service import DiagnosticsService
from technowb.services.photo_service import PhotoService
from technowb.services.settings_service import SettingsService
from technowb.services.ticket_service import MasterPolicy, TicketService
from technowb.services.user_service import UserService
from technowb.services.weighment_service import GstPolicy

__all__ = ["AppContext", "migrations_config", "open_context"]

log = logging.getLogger(__name__)


def migrations_config(database_path: Path | None = None) -> Config:
    """Alembic configuration pointing at the installed migrations.

    Resolved through :func:`paths.resource_root`, which is the repository
    root from source and the PyInstaller bundle directory when frozen. It
    used to be computed here as two directories above the package, which
    gave the install directory in a packaged build -- somewhere the build
    never put anything. See defect D31 in ``paths.resource_root``.
    """
    root = paths.resource_root()
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "migrations"))
    target = database_path or paths.database_file()
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{target}")
    return config


def _now() -> datetime:
    """Local wall-clock time, which is what the schema stores (FR-1604).

    Deliberately naive: a weighbridge is one site in one timezone, and a
    ticket timestamped in UTC would not match the slip the driver is holding.
    """
    return datetime.now()


@dataclass
class AppContext:
    """The wired application. Built by :func:`open_context`."""

    engine: Engine
    db: DbSession
    settings: SettingsService
    users: SqlUserRepository
    user_service: UserService
    audit: AuditTrail
    _closed: bool = field(default=False, init=False, repr=False)

    # -------------------------------------------------------- first run

    def needs_first_run(self) -> bool:
        """Whether the installation has no usable account yet.

        True on a fresh install, and also if every account has been disabled --
        which the last-Admin guard is meant to prevent, but which a restored
        database or a hand edit could still produce. Either way the owner has
        to create an Admin before anything else happens.
        """
        active_admins = self.db.scalar(
            select(func.count())
            .select_from(User)
            .where(User.role == Role.ADMIN.value, User.active.is_(True))
        )
        return not active_admins

    def create_first_admin(self, *, username: str, full_name: str, password: str) -> None:
        """Create the owner's Admin account on a fresh install.

        Bypasses the MANAGE_USERS check for the obvious reason that there is
        nobody to hold it yet. It is allowed **only** while no active Admin
        exists; once one does, every later account goes through
        ``UserService.create_user`` and is attributed to a named Admin.
        """
        if not self.needs_first_run():
            raise RuntimeError("An Admin account already exists; use Users to add another")

        policy = self.password_policy()
        self.users.create(
            username=username,
            full_name=full_name,
            role=Role.ADMIN,
            password_hash=hash_password(password, policy=policy),
            created_at=_now(),
            # Not forced: the owner chose this password a moment ago, so
            # nobody else knows it and making them retype it teaches them that
            # prompts are noise.
            must_change_password=False,
        )
        self.db.commit()
        log.info("first-run Admin account created for %s", username)

    # --------------------------------------------------------- sign-in

    def sign_in(self, username: str, password: str) -> Session:
        """Authenticate and record the attempt -- FR-1404, FR-1405.

        The whole sign-in path lives here rather than in the dialog so it can
        be tested without Qt, and so the three things that must happen
        together on a failure -- increment the counter, audit the attempt,
        commit -- cannot be done by one caller and forgotten by the next.

        The counter is committed on failure. A lockout that is only in memory
        is defeated by closing the application, which is one keystroke away
        from the screen that reports it.
        """
        record = self.users.find(username)
        policy = self.password_policy()
        try:
            session = authenticate(record, password, now=_now(), policy=policy)
        except AuthenticationError as exc:
            if record is not None:
                self.users.save(record)
            self.audit.record_failed_login(username, reason=str(exc))
            self.db.commit()
            raise

        assert record is not None  # authenticate() would have raised
        if needs_rehash(record.password_hash):
            # Migrate the hash to the current Argon2 parameters now that we
            # have the plaintext. The alternative is a flag day for every
            # site, which an offline product cannot have.
            record.password_hash = hash_password(password, policy=policy)
            log.info("re-hashed the stored password for %s", record.username)
        self.users.save(record)
        self.audit.record(session, AuditEvent.LOGIN, f"{record.username} signed in")
        self.db.commit()
        return session

    def sign_out(self, session: Session) -> None:
        self.audit.record(session, AuditEvent.LOGOUT, f"{session.username} signed out")
        self.db.commit()

    # ------------------------------------------------ site configuration
    #
    # Everything below turns settings into the value objects the services
    # take. Without it the services run on their constructor defaults, which
    # is how a site can configure a 40-tonne capacity and still be warned at
    # 60: the setting exists, the dialog writes it, and nothing reads it.

    def weight_limits(self) -> WeightLimits:
        """FR-511 to FR-513."""
        return WeightLimits(
            minimum_kg=self.settings.integer("weighbridge.range_min_kg"),
            maximum_kg=self.settings.integer("weighbridge.range_max_kg"),
            rated_capacity_kg=self.settings.integer("weighbridge.capacity_kg"),
            minimum_ticketable_kg=self.settings.integer("weighbridge.minimum_ticketable_kg"),
        )

    def stability_config(self) -> StabilityConfig:
        """FR-506, FR-507. Bridge damping varies; both values are per-site."""
        return StabilityConfig(
            tolerance_kg=self.settings.integer("indicator.stability_tolerance_kg"),
            hold_seconds=float(self.settings.decimal("indicator.stability_hold_seconds")),
        )

    def gst_policy(self) -> GstPolicy:
        """FR-1003, FR-1104."""
        return GstPolicy(
            enabled=self.settings.flag("charges.gst_enabled"),
            rate_percent=self.settings.decimal("charges.gst_rate_percent"),
            treatment=GstTreatment(self.settings.text("charges.gst_treatment")),
            inter_state=self.settings.text("charges.gst_split") == "IGST",
        )

    def mandatory_field_names(self) -> frozenset[str]:
        """FR-600. Only the fields a site has switched on are checked.

        The registry key is `mandatory.<draft field>`, so the mapping is the
        key's own suffix rather than a second table that can disagree with it.
        """
        return frozenset(
            spec.key.split(".", 1)[1]
            for spec in group_specs(SettingGroup.MANDATORY)
            if self.settings.flag(spec.key)
        )

    def number_format(self) -> TicketNumberFormat:
        """FR-700, FR-701.

        A site that has not set a prefix gets `TSW`, because a ticket number
        must exist before the first weighment and refusing to start over an
        unset setting would strand a new installation.
        """
        prefix = self.settings.text("company.site_prefix").strip().upper() or "TSW"
        try:
            return TicketNumberFormat(
                site_prefix=prefix,
                separator=self.settings.text("numbering.separator") or "/",
                include_financial_year=self.settings.flag("numbering.include_financial_year"),
                financial_year_start_month=self.settings.integer(
                    "numbering.financial_year_start_month"
                ),
                sequence_width=self.settings.integer("numbering.padding_width"),
            )
        except NumberingError:
            log.exception(
                "the configured ticket number format is invalid; falling back to the "
                "default so weighing can continue. Correct it in Settings."
            )
            return TicketNumberFormat(site_prefix="TSW")

    def print_target(self, layout: str) -> PrintTarget:
        """Which printer this layout goes to, and how many copies -- FR-803.

        A cabin commonly has two printers: a thermal roll beside the operator
        and an office laser elsewhere. The predecessor printed to whatever
        Windows called default, so it could reliably reach neither. The
        overrides are blank by default, which means a single-printer site
        configures one value and is done.
        """
        override = ""
        if layout == "THERMAL":
            override = self.settings.text("printing.printer_thermal")
        elif layout == "DOT":
            override = self.settings.text("printing.printer_dot")
        return PrintTarget(
            name=(override or self.settings.text("printing.target_printer")).strip(),
            copies=self.settings.integer("printing.copies"),
        )

    def master_policy(self) -> MasterPolicy:
        """FR-907: which masters an operator may create mid-weighment."""
        return MasterPolicy(
            vehicles=self.settings.flag("masters.auto_create_vehicle"),
            parties=self.settings.flag("masters.auto_create_party"),
            materials=self.settings.flag("masters.auto_create_material"),
            products=self.settings.flag("masters.auto_create_material"),
            containers=True,
            locations=True,
        )

    def backup_service(self) -> BackupService:
        """FR-1700 to FR-1706, configured from the site's settings."""
        secondary = self.settings.text("backup.secondary_path").strip()
        local = self.settings.text("backup.local_path").strip()
        return BackupService(
            audit=self.audit,
            clock=_now,
            database_path=paths.database_file(),
            backups_dir=Path(local) if local else paths.backups_dir(),
            photos_dir=paths.photos_dir(),
            retention=self.settings.integer("backup.retention_count"),
            secondary_dir=Path(secondary) if secondary else None,
            stale_after_hours=self.settings.integer("backup.stale_after_hours"),
            # Secrets are stripped by the service; this is the raw stored
            # form, which for a secret is already ciphertext.
            settings_snapshot=dict(self.settings.export()),
        )

    def backup_if_due(self) -> BackupRecord | None:
        """FR-1700. Called at start-up and periodically while running.

        Returns the record when one was taken, so the window can say so.
        Never raises: a failed backup is reported, and must not stop an
        operator weighing a truck.
        """
        if not self.settings.flag("backup.enabled"):
            return None
        service = self.backup_service()
        try:
            if not service.is_due(
                at=_now(),
                scheduled_hour=self.settings.integer("backup.hour"),
                scheduled_minute=self.settings.integer("backup.minute"),
            ):
                return None
            record = service.create(None, reason="scheduled")
        except Exception:
            log.exception("the scheduled backup failed")
            return None
        self.db.commit()
        return record

    # --------------------------------------------------------- cameras

    def camera_sources(self) -> dict[int, CameraSource]:
        """The configured cameras, resolved -- FR-815, FR-820.

        The password is decrypted here and nowhere else above it. A site
        whose DPAPI blob cannot be read (the database was copied from
        another machine) gets a camera without credentials rather than a
        refusal to start, and the log says why.
        """
        if not self.settings.flag("cameras.enabled"):
            return {}
        sources: dict[int, CameraSource] = {}
        for number, word in ((1, "one"), (2, "two")):
            source = resolve_camera_source(
                self.settings.text(f"cameras.{word}.source"),
                username=self.settings.text(f"cameras.{word}.username"),
                password=self._camera_password(word),
            )
            if source.is_configured:
                sources[number] = source
        return sources

    def _camera_password(self, word: str) -> str:
        key = f"cameras.{word}.password"
        if not self.settings.has_secret(key):
            return ""
        try:
            return self.settings.secret(key)
        except SecretProtectionUnavailable:
            log.warning(
                "the stored password for %s cannot be read on this machine; "
                "re-enter it in Settings",
                key,
            )
            return ""

    def open_cameras(self) -> list[Camera]:
        """Open every configured camera. Never raises -- FR-815.

        Called once, by the window that shows the previews, because a camera
        is a long-lived connection: opening one per save would cost five
        seconds of RTSP handshake at the worst possible moment.
        """
        sources = self.camera_sources()
        if not sources:
            return []
        from technowb.adapters.opencv_camera import OpenCvCamera

        cameras: list[Camera] = []
        for number, source in sorted(sources.items()):
            camera = OpenCvCamera(
                number,
                source,
                jpeg_quality=self.settings.integer("cameras.image_quality"),
                preview_width_px=self.settings.integer("cameras.preview_width_px"),
            )
            try:
                camera.open()
            except Exception:
                log.exception("camera %s could not be opened", number)
            cameras.append(camera)
        return cameras

    def photo_service(self, cameras: Sequence[Camera]) -> PhotoService:
        """FR-816. Empty when capture-on-save is off, so the service exists
        and records nothing rather than the caller having to remember."""
        capturing = cameras if self.settings.flag("cameras.capture_on_save") else ()
        return PhotoService(
            cameras=capturing,
            photos_dir=paths.photos_dir(),
            data_root=paths.data_root(),
            retention_days=self.settings.integer("cameras.retention_days"),
            now=_now,
        )

    # ----------------------------------------------------- diagnostics

    def diagnostics_service(self) -> DiagnosticsService:
        """NFR-700. The bundle a customer emails to support.

        The two `describe_` callables are supplied here rather than inside
        the service because each needs a database session or the live
        settings, and a service that held either could not be tested without
        one.
        """
        return DiagnosticsService(
            audit=self.audit,
            settings=self.settings,
            logs_dir=paths.logs_dir(),
            output_dir=paths.exports_dir(),
            describe_system=self.describe_system,
            describe_audit=self.describe_audit,
            clock=_now,
        )

    def describe_system(self) -> list[str]:
        """The state of everything a support engineer would ask about.

        Every value here is one a customer is asked for over the phone and
        cannot reliably read out: which printer, which COM port, how many
        tickets, when the last backup was. Credentials are not included --
        camera sources are described through ``CameraSource.description``,
        which redacts the password (D14).
        """
        from technowb.adapters.db.models import AuditLog, Party, Ticket, Vehicle

        lines: list[str] = ["Database"]
        database = paths.database_file()
        size = database.stat().st_size / (1024 * 1024) if database.exists() else 0.0
        lines.append(f"  file          {database} ({size:.1f} MB)")
        for label, model in (
            ("tickets", Ticket),
            ("vehicles", Vehicle),
            ("parties", Party),
            ("audit rows", AuditLog),
        ):
            count = self.db.scalar(select(func.count()).select_from(model))
            lines.append(f"  {label:<13} {count}")
        lines.append(f"  schema        {self._schema_version()}")

        lines.append("")
        lines.append("Backups")
        try:
            status = self.backup_service().status()
            lines.append(f"  {status.message}")
            lines.append(f"  archives      {len(self.backup_service().list_backups())}")
        except Exception as exc:  # pragma: no cover - defensive
            lines.append(f"  [could not be read: {exc!r}]")

        lines.append("")
        lines.append("Weight indicator")
        for key in (
            "indicator.port",
            "indicator.baud",
            "indicator.data_bits",
            "indicator.parity",
            "indicator.stop_bits",
        ):
            lines.append(f"  {key:<24} {self.settings.raw(key)}")

        lines.append("")
        lines.append("Printing")
        for key in (
            "printing.layout",
            "printing.printer_type",
            "printing.target_printer",
            "printing.printer_thermal",
            "printing.printer_dot",
            "printing.print_on_save",
        ):
            lines.append(f"  {key:<24} {self.settings.raw(key) or '(not set)'}")

        lines.append("")
        lines.append("Cameras")
        sources = self.camera_sources()
        if not sources:
            enabled = self.settings.flag("cameras.enabled")
            lines.append("  none configured" if enabled else "  switched off")
        for number, source in sorted(sources.items()):
            lines.append(f"  camera {number}      {source.description}")

        lines.append("")
        lines.append("Numbering")
        # The LAST issued number, not a sample of the next one: asking the
        # allocator would consume a number, and a diagnostics bundle must
        # never change the thing it is describing.
        last = self.db.scalar(select(func.max(Ticket.ticket_number)))
        lines.append(f"  last issued   {last or '(none yet)'}")
        lines.append(
            f"  format        {self.settings.raw('numbering.prefix')}"
            f"{self.settings.raw('numbering.separator')}"
            f"<year>{self.settings.raw('numbering.separator')}"
            f"{'0' * self.settings.integer('numbering.padding_width')}"
        )
        return lines

    def describe_audit(self, limit: int) -> list[str]:
        """The tail of the audit trail, oldest first."""
        from technowb.adapters.db.models import AuditLog

        rows = list(
            self.db.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all()
        )
        return [
            f"{row.occurred_at:%d-%m-%Y %H:%M:%S}  {row.user_name:<16} "
            f"{row.event_type:<22} {row.description}"
            for row in reversed(rows)
        ]

    def _schema_version(self) -> str:
        from sqlalchemy import text

        try:
            version = self.db.scalar(text("SELECT version_num FROM alembic_version"))
        except Exception:  # pragma: no cover - defensive
            return "(unreadable)"
        return str(version) if version else "(none)"

    def ticket_service(self) -> TicketService:
        """Built per call, so a settings change takes effect on the next
        weighment rather than at the next restart."""
        return TicketService(
            tickets=TicketRepository(self.db),
            masters=MastersRepository(self.db),
            audit=self.audit,
            clock=_now,
            number_format=self.number_format(),
            policy=self.master_policy(),
        )

    # ---------------------------------------------------------- policy

    def password_policy(self) -> PasswordPolicy:
        """The site's configured policy -- §13.2 Users."""
        return PasswordPolicy(
            minimum_length=self.settings.integer("users.password_minimum_length"),
            lockout_threshold=self.settings.integer("users.lockout_threshold"),
            lockout_minutes=self.settings.integer("users.lockout_minutes"),
        )

    def refresh_policy(self) -> None:
        """Re-read the password policy after the Settings dialog changes it."""
        self.user_service.policy = self.password_policy()

    # --------------------------------------------------------- lifetime

    def commit(self) -> None:
        self.db.commit()

    def rollback(self) -> None:
        self.db.rollback()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.db.close()
        self.engine.dispose()

    def __enter__(self) -> AppContext:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def open_context(
    database_path: Path | None = None,
    *,
    migrate: bool = True,
) -> AppContext:
    """Open the database, bring it to head, and wire the services.

    Migrations run **before** the engine is created so that a schema change
    cannot be half-applied against a live connection. NFR-502 makes this the
    upgrade path for every installed site, so it is the same code in
    development and in the installer rather than a separate script that only
    gets exercised at release time.
    """
    target = database_path or paths.database_file()
    if migrate:
        command.upgrade(migrations_config(target), "head")

    if not dpapi_available():  # pragma: no cover - Windows-only product
        log.error(
            "Windows DPAPI is unavailable, so stored passwords (SMTP, cameras) "
            "cannot be read or written. Nothing will be stored in the clear."
        )

    engine = create_database_engine(target)
    db = create_session_factory(engine)()

    audit = AuditTrail(sink=SqlAuditSink(db), clock=_now)
    users = SqlUserRepository(db)
    settings = SettingsService(
        store=SqlSettingsStore(db),
        protector=DpapiSecretProtector(),
        audit=audit,
        clock=_now,
    )
    context = AppContext(
        engine=engine,
        db=db,
        settings=settings,
        users=users,
        user_service=UserService(users=users, audit=audit, clock=_now),
        audit=audit,
    )
    context.refresh_policy()
    return context
