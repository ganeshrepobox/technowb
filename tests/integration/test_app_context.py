"""The composition root -- first run, sign-in, and the wiring.

This is the first test that exercises the product the way it actually starts:
migrate, open, find there is nobody to sign in as, create the owner's
account, and sign in. Everything the dialogs do is a thin layer over this, so
the behaviour is asserted here rather than through Qt.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import select

from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.models import AuditLog, User
from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Capability, Role
from technowb.services.auth import AuthenticationError, LockedOutError

OWNER_PASSWORD = "owner-pass-1"


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    return tmp_path / "technowb.db"


@pytest.fixture
def context(database_path: Path) -> Iterator[AppContext]:
    with open_context(database_path) as ctx:
        yield ctx


def _first_admin(context: AppContext) -> None:
    context.create_first_admin(username="owner", full_name="Site Owner", password=OWNER_PASSWORD)


# ----------------------------------------------------------- first run


def test_a_fresh_installation_has_no_account(context: AppContext) -> None:
    """No shipped Admin, no password in the manual -- the other half of D15."""
    assert context.needs_first_run() is True
    assert context.db.scalars(select(User)).all() == []


def test_the_first_admin_can_be_created(context: AppContext) -> None:
    _first_admin(context)
    assert context.needs_first_run() is False
    record = context.users.find("owner")
    assert record is not None
    assert record.role is Role.ADMIN
    assert record.active is True


def test_the_first_admin_is_not_forced_to_change_its_password(context: AppContext) -> None:
    """The owner chose it thirty seconds ago; nobody else knows it."""
    _first_admin(context)
    record = context.users.find("owner")
    assert record is not None
    assert record.must_change_password is False


def test_the_first_run_path_closes_behind_itself(context: AppContext) -> None:
    """Once an Admin exists, accounts are created by a named Admin and audited.

    An unaudited, unauthenticated account-creation path left open would be a
    back door regardless of which screen reached it.
    """
    _first_admin(context)
    with pytest.raises(RuntimeError, match="already exists"):
        context.create_first_admin(username="sneaky", full_name="Sneaky", password="sneaky-pass-1")


def test_first_run_returns_if_every_admin_is_disabled(context: AppContext) -> None:
    """A restored or hand-edited database can still reach this state, and the
    owner needs a way back in that is not "edit the database"."""
    _first_admin(context)
    record = context.users.find("owner")
    assert record is not None and record.id is not None
    context.users.set_active(record.id, active=False)
    context.db.commit()
    assert context.needs_first_run() is True


def test_the_first_admin_password_must_meet_the_policy(context: AppContext) -> None:
    with pytest.raises(ValueError, match="at least 8"):
        context.create_first_admin(username="owner", full_name="Site Owner", password="short")


# ------------------------------------------------------------- sign-in


def test_signing_in_returns_a_usable_session(context: AppContext) -> None:
    _first_admin(context)
    session = context.sign_in("owner", OWNER_PASSWORD)
    assert session.username == "owner"
    assert session.role is Role.ADMIN
    assert session.user_id is not None
    assert session.can(Capability.CHANGE_SETTINGS)


def test_signing_in_is_case_insensitive(context: AppContext) -> None:
    _first_admin(context)
    assert context.sign_in("OWNER", OWNER_PASSWORD).username == "owner"


def test_a_successful_sign_in_is_audited(context: AppContext) -> None:
    _first_admin(context)
    context.sign_in("owner", OWNER_PASSWORD)
    entry = context.db.scalar(select(AuditLog).where(AuditLog.event_type == "LOGIN"))
    assert entry is not None
    assert entry.user_name == "Site Owner"
    assert entry.user_id is not None


def test_a_wrong_password_is_refused_and_audited(context: AppContext) -> None:
    """FR-1404. The predecessor recorded nothing, so password guessing left
    no trace at all (AS-IS §A7.1)."""
    _first_admin(context)
    with pytest.raises(AuthenticationError):
        context.sign_in("owner", "guessing")
    entry = context.db.scalar(select(AuditLog).where(AuditLog.event_type == "LOGIN_FAILED"))
    assert entry is not None
    assert entry.user_name == "owner"


def test_an_unknown_username_is_audited_too(context: AppContext) -> None:
    """Somebody trying names that do not exist is the signal, not the noise."""
    _first_admin(context)
    with pytest.raises(AuthenticationError):
        context.sign_in("nobody", OWNER_PASSWORD)
    entry = context.db.scalar(select(AuditLog).where(AuditLog.event_type == "LOGIN_FAILED"))
    assert entry is not None
    assert entry.user_name == "nobody"
    assert entry.user_id is None


def test_the_error_does_not_say_which_half_was_wrong(context: AppContext) -> None:
    _first_admin(context)
    with pytest.raises(AuthenticationError) as unknown:
        context.sign_in("nobody", OWNER_PASSWORD)
    with pytest.raises(AuthenticationError) as wrong:
        context.sign_in("owner", "guessing")
    assert str(unknown.value) == str(wrong.value)


def test_the_failed_attempt_counter_is_committed(context: AppContext, database_path: Path) -> None:
    """Read back through a *separate* connection.

    This is the assertion that a lockout survives closing the application --
    which is the one thing a determined guesser will try first, and which an
    in-memory counter would not survive.
    """
    _first_admin(context)
    for _ in range(3):
        with pytest.raises(AuthenticationError):
            context.sign_in("owner", "guessing")

    engine = create_database_engine(database_path)
    try:
        with create_session_factory(engine)() as other:
            row = other.scalar(select(User).where(User.username == "owner"))
            assert row is not None
            assert row.failed_attempts == 3
    finally:
        engine.dispose()


def test_the_account_locks_and_stays_locked(context: AppContext) -> None:
    _first_admin(context)
    for _ in range(5):
        with pytest.raises(AuthenticationError):
            context.sign_in("owner", "guessing")

    with pytest.raises(LockedOutError):
        context.sign_in("owner", OWNER_PASSWORD)


def test_a_successful_sign_in_clears_the_counter(context: AppContext) -> None:
    _first_admin(context)
    for _ in range(2):
        with pytest.raises(AuthenticationError):
            context.sign_in("owner", "guessing")
    context.sign_in("owner", OWNER_PASSWORD)

    record = context.users.find("owner")
    assert record is not None
    assert record.failed_attempts == 0


def test_signing_out_is_audited(context: AppContext) -> None:
    _first_admin(context)
    session = context.sign_in("owner", OWNER_PASSWORD)
    context.sign_out(session)
    assert context.db.scalar(select(AuditLog).where(AuditLog.event_type == "LOGOUT")) is not None


# -------------------------------------------------------------- policy


def test_the_password_policy_comes_from_the_settings(context: AppContext) -> None:
    """§13.2. A site that wants twelve characters should not need a rebuild."""
    _first_admin(context)
    session = context.sign_in("owner", OWNER_PASSWORD)
    context.settings.set(session, "users.password_minimum_length", 12)
    context.refresh_policy()

    assert context.password_policy().minimum_length == 12
    with pytest.raises(ValueError, match="at least 12"):
        context.user_service.create_user(
            session,
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password="nineChars",
        )


def test_the_lockout_threshold_comes_from_the_settings(context: AppContext) -> None:
    _first_admin(context)
    session = context.sign_in("owner", OWNER_PASSWORD)
    context.settings.set(session, "users.lockout_threshold", 3)

    for _ in range(3):
        with pytest.raises(AuthenticationError):
            context.sign_in("owner", "guessing")
    with pytest.raises(LockedOutError):
        context.sign_in("owner", OWNER_PASSWORD)


# -------------------------------------------------------- the wiring


def test_the_settings_service_reads_and_writes(context: AppContext) -> None:
    _first_admin(context)
    session = context.sign_in("owner", OWNER_PASSWORD)
    assert context.settings.integer("printing.copies") == 2
    context.settings.set(session, "printing.copies", 3)
    assert context.settings.integer("printing.copies") == 3


def test_a_settings_change_reaches_the_database(context: AppContext, database_path: Path) -> None:
    _first_admin(context)
    session = context.sign_in("owner", OWNER_PASSWORD)
    context.settings.set(session, "company.name", "Techno Scale")
    context.commit()

    engine = create_database_engine(database_path)
    try:
        with create_session_factory(engine)() as other:
            from technowb.adapters.db.models import Setting

            row = other.get(Setting, "company.name")
            assert row is not None
            assert row.value == "Techno Scale"
    finally:
        engine.dispose()


def test_opening_the_context_migrates_to_head(database_path: Path) -> None:
    """NFR-502: the upgrade path is the same code in development and in the
    installer, rather than a separate script exercised only at release."""
    assert not database_path.exists()
    with open_context(database_path) as ctx:
        version = ctx.db.scalar(select(User).limit(1))
        assert version is None  # the query itself proves the table exists
    assert database_path.exists()


def test_closing_twice_is_harmless(database_path: Path) -> None:
    """The window's closeEvent and the `with` block can both fire."""
    ctx = open_context(database_path)
    ctx.close()
    ctx.close()
