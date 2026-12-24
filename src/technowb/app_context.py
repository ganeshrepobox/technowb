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
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, func, select
from sqlalchemy.orm import Session as DbSession

from technowb import paths
from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.models import User
from technowb.adapters.db.repositories import (
    SqlAuditSink,
    SqlSettingsStore,
    SqlUserRepository,
)
from technowb.adapters.dpapi_secrets import DpapiSecretProtector, dpapi_available
from technowb.core.permissions import Role
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import (
    AuthenticationError,
    PasswordPolicy,
    Session,
    authenticate,
    hash_password,
    needs_rehash,
)
from technowb.services.settings_service import SettingsService
from technowb.services.user_service import UserService

__all__ = ["AppContext", "migrations_config", "open_context"]

log = logging.getLogger(__name__)


def migrations_config(database_path: Path | None = None) -> Config:
    """Alembic configuration pointing at the installed migrations.

    Resolved relative to this package rather than the working directory: in a
    packaged build there is no repository root to be relative to.
    """
    package_root = Path(__file__).resolve().parent
    project_root = package_root.parent.parent
    config = Config(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "migrations"))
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
