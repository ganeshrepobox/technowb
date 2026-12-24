"""Users, settings and the audit log against a real migrated database.

The unit suites exercise the policy against fakes. This one exercises the
things only SQLite can answer: that the append-only trigger actually refuses
an update, that the foreign keys are enforced, that the role CHECK constraint
rejects an invented role, and that a settings row survives the round trip
through a text column.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.models import AuditLog, Setting, User
from technowb.adapters.db.repositories import (
    SqlAuditSink,
    SqlSettingsStore,
    SqlUserRepository,
    normalise_username,
)
from technowb.core.permissions import Role
from technowb.services.audit import AuditEntry, AuditEvent, AuditTrail
from technowb.services.auth import Session, UserRecord, authenticate, hash_password
from technowb.services.settings_service import SettingsService
from technowb.services.user_service import UserService

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
# The schema stores naive local datetimes (FR-1604 requires real date/time
# columns; the product is single-site and single-timezone).
STAMP = datetime(2026, 6, 1, 9, 0)


def alembic_config(database_path: Path) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path}")
    return config


@pytest.fixture
def db(tmp_path: Path) -> Iterator[DbSession]:
    """A session against a database built by the migrations."""
    database_path = tmp_path / "repositories.db"
    command.upgrade(alembic_config(database_path), "head")
    engine = create_database_engine(database_path)
    factory = create_session_factory(engine)
    session = factory()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _owner(db: DbSession) -> Session:
    repository = SqlUserRepository(db)
    record = repository.create(
        username="owner",
        full_name="Site Owner",
        role=Role.ADMIN,
        password_hash=hash_password("admin-pass-1"),
        created_at=STAMP,
        must_change_password=False,
    )
    return Session(
        username=record.username,
        full_name=record.full_name,
        role=Role.ADMIN,
        signed_in_at=NOW,
        user_id=record.id,
    )


# ---------------------------------------------------------------- users


def test_a_created_user_can_be_found(db: DbSession) -> None:
    repository = SqlUserRepository(db)
    repository.create(
        username="Ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password_hash=hash_password("operator-pass-1"),
        created_at=STAMP,
    )
    found = repository.find("ravi")
    assert found is not None
    assert found.full_name == "Ravi Kumar"
    assert found.role is Role.OPERATOR
    assert found.id is not None


@pytest.mark.parametrize("typed", ["ravi", "RAVI", "Ravi", "  ravi  "])
def test_sign_in_is_case_insensitive(db: DbSession, typed: str) -> None:
    """An operator typing their name with the caps lock on is still them, and
    must not become a second account in the audit trail."""
    repository = SqlUserRepository(db)
    repository.create(
        username="Ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password_hash=hash_password("operator-pass-1"),
        created_at=STAMP,
    )
    assert repository.find(typed) is not None


def test_an_unknown_user_is_none_not_an_error(db: DbSession) -> None:
    assert SqlUserRepository(db).find("nobody") is None


def test_a_duplicate_username_is_refused_by_the_database(db: DbSession) -> None:
    """Not merely by the service. The UNIQUE constraint is the one that holds
    when a second code path is added later."""
    repository = SqlUserRepository(db)
    repository.create(
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password_hash=hash_password("operator-pass-1"),
        created_at=STAMP,
    )
    with pytest.raises(IntegrityError, match="UNIQUE"):
        repository.create(
            username="ravi",
            full_name="Ravi Again",
            role=Role.OPERATOR,
            password_hash=hash_password("operator-pass-2"),
            created_at=STAMP,
        )


def test_an_invented_role_is_refused(db: DbSession) -> None:
    """ck_users_role. A role the permission matrix does not know would be a
    user who can do nothing, or everything, depending on the lookup."""
    db.add(
        User(
            username="ghost",
            full_name="Ghost",
            role="SUPERUSER",
            password_hash=hash_password("ghost-pass-1"),
            active=True,
            must_change_password=False,
            failed_attempts=0,
            created_at=STAMP,
        )
    )
    with pytest.raises(IntegrityError):
        db.flush()


def test_the_lockout_state_survives_a_restart(db: DbSession, tmp_path: Path) -> None:
    """FR-1404. A counter held only in memory is defeated by closing the
    application, which is one keystroke from the screen that reports it.
    """
    repository = SqlUserRepository(db)
    record = repository.create(
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password_hash=hash_password("operator-pass-1"),
        created_at=STAMP,
    )
    for _ in range(5):
        with pytest.raises(Exception, match="(?i)invalid|locked"):
            authenticate(record, "wrong", now=NOW)
    repository.save(record)
    db.commit()

    reloaded = SqlUserRepository(db).find("ravi")
    assert reloaded is not None
    assert reloaded.failed_attempts == 5
    assert reloaded.locked_until is not None


def test_counting_active_admins(db: DbSession) -> None:
    repository = SqlUserRepository(db)
    _owner(db)
    second = repository.create(
        username="second",
        full_name="Second Admin",
        role=Role.ADMIN,
        password_hash=hash_password("admin-pass-2"),
        created_at=STAMP,
    )
    repository.create(
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password_hash=hash_password("operator-pass-1"),
        created_at=STAMP,
    )
    assert repository.count_active_admins() == 2
    assert second.id is not None
    repository.set_active(second.id, active=False)
    assert repository.count_active_admins() == 1


def test_a_user_is_never_deleted_while_audited(db: DbSession) -> None:
    """FR-1400/FR-1601. The foreign key refuses it, so no later code path can
    leave the audit log naming a user who does not exist."""
    session = _owner(db)
    SqlAuditSink(db).append(
        AuditEntry(
            occurred_at=STAMP,
            user_name=session.full_name,
            user_role=session.role.value,
            user_id=session.user_id,
            event_type=AuditEvent.LOGIN,
            description="Signed in",
        )
    )
    db.commit()

    row = db.scalar(select(User).where(User.username == "owner"))
    assert row is not None
    db.delete(row)
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_deactivating_clears_the_lockout(db: DbSession) -> None:
    repository = SqlUserRepository(db)
    record = repository.create(
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password_hash=hash_password("operator-pass-1"),
        created_at=STAMP,
    )
    record.failed_attempts = 5
    record.locked_until = STAMP
    repository.save(record)
    assert record.id is not None

    repository.set_active(record.id, active=True)
    refreshed = repository.get(record.id)
    assert refreshed is not None
    assert refreshed.failed_attempts == 0
    assert refreshed.locked_until is None


# ------------------------------------------------------------- settings


def test_a_setting_round_trips_through_the_database(db: DbSession) -> None:
    store = SqlSettingsStore(db)
    store.save(
        "company.name", "Techno Scale", is_secret=False, updated_at=STAMP, updated_by_id=None
    )
    db.commit()
    assert SqlSettingsStore(db).load()["company.name"] == "Techno Scale"


def test_saving_the_same_key_twice_updates_rather_than_duplicates(db: DbSession) -> None:
    store = SqlSettingsStore(db)
    store.save("printing.copies", "3", is_secret=False, updated_at=STAMP, updated_by_id=None)
    store.save("printing.copies", "4", is_secret=False, updated_at=STAMP, updated_by_id=None)
    db.commit()
    rows = db.scalars(select(Setting).where(Setting.key == "printing.copies")).all()
    assert len(rows) == 1
    assert rows[0].value == "4"


def test_deleting_a_setting_leaves_no_row(db: DbSession) -> None:
    """FR-1302: "reset" and "never changed" must be the same state."""
    store = SqlSettingsStore(db)
    store.save("printing.copies", "3", is_secret=False, updated_at=STAMP, updated_by_id=None)
    db.commit()
    store.delete("printing.copies")
    db.commit()
    assert "printing.copies" not in SqlSettingsStore(db).load()


def test_deleting_an_absent_setting_is_not_an_error(db: DbSession) -> None:
    SqlSettingsStore(db).delete("printing.copies")


def test_the_whole_settings_stack_writes_through(db: DbSession) -> None:
    """The service, the store and the audit sink in one transaction."""

    class PassThrough:
        def protect(self, plaintext: str) -> str:
            return f"enc:{plaintext}"

        def unprotect(self, ciphertext: str) -> str:
            return ciphertext.removeprefix("enc:")

    session = _owner(db)
    service = SettingsService(
        store=SqlSettingsStore(db),
        protector=PassThrough(),
        audit=AuditTrail(sink=SqlAuditSink(db), clock=lambda: STAMP),
        clock=lambda: STAMP,
    )
    service.set(session, "weighbridge.capacity_kg", 50000)
    db.commit()

    row = db.get(Setting, "weighbridge.capacity_kg")
    assert row is not None
    assert row.value == "50000"
    assert row.updated_by_id == session.user_id

    entry = db.scalar(select(AuditLog).where(AuditLog.entity_id == "weighbridge.capacity_kg"))
    assert entry is not None
    assert entry.event_type == AuditEvent.SETTINGS_CHANGED.value
    assert entry.user_name == "Site Owner"


def test_a_secret_reaches_the_table_marked_as_one(db: DbSession) -> None:
    store = SqlSettingsStore(db)
    store.save("email.password", "enc:blob", is_secret=True, updated_at=STAMP, updated_by_id=None)
    db.commit()
    row = db.get(Setting, "email.password")
    assert row is not None
    assert row.is_secret is True


# ----------------------------------------------------------- audit log


def test_an_audit_entry_is_written_with_every_field(db: DbSession) -> None:
    session = _owner(db)
    SqlAuditSink(db).append(
        AuditEntry(
            occurred_at=STAMP,
            user_name="Ravi Kumar",
            user_role=Role.OPERATOR.value,
            user_id=session.user_id,
            event_type=AuditEvent.TICKET_CANCELLED,
            description="Ticket 1041 cancelled",
            entity_type="ticket",
            entity_id="1041",
            old_value="OPEN",
            new_value="CANCELLED",
            reason="Truck left without the second weight",
            approved_by="meena",
        )
    )
    db.commit()

    row = db.scalar(select(AuditLog))
    assert row is not None
    assert row.user_name == "Ravi Kumar"
    assert row.user_role == "OPERATOR"
    assert row.event_type == "TICKET_CANCELLED"
    assert row.reason == "Truck left without the second weight"
    assert row.approved_by == "meena", "FR-303: both names, or the override is anonymous"


def test_an_audit_entry_cannot_be_updated(db: DbSession) -> None:
    """FR-1209, by trigger rather than by convention.

    Application code can be forgotten in the next code path someone writes; a
    trigger cannot.
    """
    _owner(db)
    SqlAuditSink(db).append(
        AuditEntry(
            occurred_at=STAMP,
            user_name="Site Owner",
            user_role=Role.ADMIN.value,
            event_type=AuditEvent.LOGIN,
            description="Signed in",
        )
    )
    db.commit()

    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text("UPDATE audit_log SET description = 'Signed out'"))
    db.rollback()


def test_an_audit_entry_cannot_be_deleted(db: DbSession) -> None:
    _owner(db)
    SqlAuditSink(db).append(
        AuditEntry(
            occurred_at=STAMP,
            user_name="Site Owner",
            user_role=Role.ADMIN.value,
            event_type=AuditEvent.LOGIN,
            description="Signed in",
        )
    )
    db.commit()

    with pytest.raises(IntegrityError, match="append-only"):
        db.execute(text("DELETE FROM audit_log"))
    db.rollback()


def test_a_failed_sign_in_is_recorded_without_a_user_id(db: DbSession) -> None:
    """There is no account to point at, and that is the case most worth
    recording -- somebody is trying usernames that do not exist."""
    AuditTrail(sink=SqlAuditSink(db), clock=lambda: STAMP).record_failed_login(
        "ravi", reason="No such user"
    )
    db.commit()
    row = db.scalar(select(AuditLog))
    assert row is not None
    assert row.user_id is None
    assert row.event_type == "LOGIN_FAILED"


# ------------------------------------------------- the stack end to end


def test_creating_a_user_writes_the_account_and_the_audit_entry(db: DbSession) -> None:
    """FR-1605: one transaction. A user created with no audit entry, or an
    audit entry for a user that was not created, are both wrong."""
    session = _owner(db)
    service = UserService(
        users=SqlUserRepository(db),
        audit=AuditTrail(sink=SqlAuditSink(db), clock=lambda: STAMP),
        clock=lambda: STAMP,
    )
    record = service.create_user(
        session,
        username="Ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password="operator-pass-1",
    )
    db.commit()

    stored = db.scalar(select(User).where(User.username == "ravi"))
    assert stored is not None
    assert stored.must_change_password is True

    entry = db.scalar(select(AuditLog).where(AuditLog.event_type == "USER_CREATED"))
    assert entry is not None
    assert entry.entity_id == str(record.id)
    assert entry.user_name == "Site Owner"


def test_a_rolled_back_creation_leaves_nothing_behind(db: DbSession) -> None:
    """The other half of FR-1605."""
    session = _owner(db)
    db.commit()
    service = UserService(
        users=SqlUserRepository(db),
        audit=AuditTrail(sink=SqlAuditSink(db), clock=lambda: STAMP),
        clock=lambda: STAMP,
    )
    service.create_user(
        session,
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password="operator-pass-1",
    )
    db.rollback()

    assert db.scalar(select(User).where(User.username == "ravi")) is None
    assert db.scalar(select(AuditLog).where(AuditLog.event_type == "USER_CREATED")) is None


def test_signing_in_works_against_a_stored_account(db: DbSession) -> None:
    repository = SqlUserRepository(db)
    repository.create(
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password_hash=hash_password("operator-pass-1"),
        created_at=STAMP,
    )
    db.commit()

    record = repository.find("RAVI")
    assert record is not None
    signed_in = authenticate(record, "operator-pass-1", now=NOW)
    assert signed_in.user_id == record.id
    assert signed_in.role is Role.OPERATOR


def test_normalise_username_is_what_the_table_stores() -> None:
    assert normalise_username("  Ravi Kumar  ") == "ravi kumar"


def test_a_record_that_was_never_stored_cannot_be_saved(db: DbSession) -> None:
    """Catches the mistake of saving a fabricated record and silently writing
    nothing."""
    with pytest.raises(ValueError, match="never been stored"):
        SqlUserRepository(db).save(
            UserRecord(
                username="ghost",
                full_name="Ghost",
                role=Role.OPERATOR,
                password_hash=hash_password("ghost-pass-1"),
            )
        )
