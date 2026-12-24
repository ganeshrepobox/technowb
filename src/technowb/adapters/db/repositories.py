"""SQLite-backed repositories for users, settings and the audit log.

These are the adapters behind the service-layer Protocols: ``AuditSink``
(services/audit.py) and ``SettingsStore`` (services/settings_service.py). The
services never see the ORM, so the permission matrix, the lockout policy and
the settings defaults are all testable without a database.

Each repository takes an open SQLAlchemy session rather than opening its own.
FR-1605 requires a weighment and its audit entry to commit together, which is
only possible if both are written in the caller's transaction.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.models import AuditLog, Setting, User
from technowb.core.permissions import Role
from technowb.services.audit import AuditEntry
from technowb.services.auth import UserRecord

__all__ = [
    "SqlAuditSink",
    "SqlSettingsStore",
    "SqlUserRepository",
    "normalise_username",
]


def normalise_username(username: str) -> str:
    """Fold a username to its stored form.

    Case-insensitive and trimmed. Two accounts differing only in case -- or
    one with a trailing space pasted in from a spreadsheet -- would be two
    accounts to the database and one to everybody who works in the cabin,
    which is how an audit trail ends up attributing a shift to a person who
    was not there.
    """
    return username.strip().lower()


# --------------------------------------------------------------- audit


@dataclass(frozen=True, slots=True)
class SqlAuditSink:
    """Writes audit entries -- implements ``services.audit.AuditSink``.

    Append only. There is deliberately no update or delete here: FR-1209 puts
    the enforcement in a database trigger, and this class offers no method
    that would need it lifted.
    """

    db: DbSession

    def append(self, entry: AuditEntry) -> None:
        self.db.add(
            AuditLog(
                occurred_at=entry.occurred_at,
                user_id=entry.user_id,
                user_name=entry.user_name,
                user_role=entry.user_role,
                event_type=entry.event_type.value,
                entity_type=entry.entity_type,
                entity_id=entry.entity_id,
                description=entry.description,
                old_value=entry.old_value,
                new_value=entry.new_value,
                reason=entry.reason,
                approved_by=entry.approved_by,
            )
        )


# ------------------------------------------------------------- settings


@dataclass(frozen=True, slots=True)
class SqlSettingsStore:
    """Persists settings -- implements ``services.SettingsStore``.

    Only changed keys have a row (FR-1302); see the settings registry for why
    an absent key is the normal case rather than an error.
    """

    db: DbSession

    def load(self) -> dict[str, str]:
        rows = self.db.execute(select(Setting.key, Setting.value)).all()
        return dict(rows)  # type: ignore[arg-type]

    def save(
        self,
        key: str,
        value: str,
        *,
        is_secret: bool,
        updated_at: datetime,
        updated_by_id: int | None,
    ) -> None:
        existing = self.db.get(Setting, key)
        if existing is None:
            self.db.add(
                Setting(
                    key=key,
                    value=value,
                    is_secret=is_secret,
                    updated_at=updated_at,
                    updated_by_id=updated_by_id,
                )
            )
            return
        existing.value = value
        existing.is_secret = is_secret
        existing.updated_at = updated_at
        existing.updated_by_id = updated_by_id

    def delete(self, key: str) -> None:
        existing = self.db.get(Setting, key)
        if existing is not None:
            self.db.delete(existing)


# ---------------------------------------------------------------- users


@dataclass(frozen=True, slots=True)
class SqlUserRepository:
    """User accounts -- FR-1400.

    Users are deactivated, never deleted, while audit entries reference them.
    An audit trail naming a user who no longer exists is not an audit trail,
    and the foreign key would refuse the delete anyway (FR-1601).
    """

    db: DbSession

    def find(self, username: str) -> UserRecord | None:
        """Look a user up for sign-in.

        Returns ``None`` for an unknown username; ``services.auth`` is
        responsible for making that indistinguishable from a wrong password.
        """
        row = self.db.scalar(select(User).where(User.username == normalise_username(username)))
        return None if row is None else _to_record(row)

    def get(self, user_id: int) -> UserRecord | None:
        row = self.db.get(User, user_id)
        return None if row is None else _to_record(row)

    def list_all(self, *, include_inactive: bool = True) -> list[UserRecord]:
        statement = select(User).order_by(User.username)
        if not include_inactive:
            statement = statement.where(User.active.is_(True))
        return [_to_record(row) for row in self.db.scalars(statement)]

    def count_active_admins(self) -> int:
        """How many Admins can still sign in.

        Checked before deactivating or demoting one: a site that locks itself
        out of its own Admin account cannot change a setting, add a user or
        activate a licence, and the product is offline with no password-reset
        channel to fall back on.
        """
        statement = select(User).where(
            User.role == Role.ADMIN.value,
            User.active.is_(True),
        )
        return len(list(self.db.scalars(statement)))

    def create(
        self,
        *,
        username: str,
        full_name: str,
        role: Role,
        password_hash: str,
        created_at: datetime,
        must_change_password: bool = True,
    ) -> UserRecord:
        """Add an account. The caller checks MANAGE_USERS and audits it.

        ``must_change_password`` defaults to true: an account created by the
        Admin has a password the Admin knows, so it is not yet a credential
        that identifies one person.
        """
        row = User(
            username=normalise_username(username),
            full_name=full_name.strip(),
            role=role.value,
            password_hash=password_hash,
            active=True,
            must_change_password=must_change_password,
            failed_attempts=0,
            locked_until=None,
            created_at=created_at,
        )
        self.db.add(row)
        self.db.flush()
        return _to_record(row)

    def save(self, record: UserRecord) -> None:
        """Persist the authentication state back to the row -- FR-1404.

        The failed-attempt counter and the lock expiry must survive a restart.
        A lockout held only in memory is defeated by closing the application,
        which is one keystroke away on the screen that reports it.
        """
        if record.id is None:
            raise ValueError("Cannot save a user record that has never been stored")
        row = self.db.get(User, record.id)
        if row is None:
            raise LookupError(f"User {record.id} no longer exists")
        row.full_name = record.full_name
        row.role = record.role.value
        row.password_hash = record.password_hash
        row.active = record.active
        row.must_change_password = record.must_change_password
        row.failed_attempts = record.failed_attempts
        row.locked_until = record.locked_until

    def set_active(self, user_id: int, *, active: bool) -> None:
        row = self.db.get(User, user_id)
        if row is None:
            raise LookupError(f"User {user_id} no longer exists")
        row.active = active
        if active:
            # Re-enabling an account that was locked out should not leave it
            # locked; the Admin's intent is that the person can sign in.
            row.failed_attempts = 0
            row.locked_until = None


def _to_record(row: User) -> UserRecord:
    return UserRecord(
        id=row.id,
        username=row.username,
        full_name=row.full_name,
        role=Role(row.role),
        password_hash=row.password_hash,
        active=row.active,
        must_change_password=row.must_change_password,
        failed_attempts=row.failed_attempts,
        locked_until=row.locked_until,
    )
