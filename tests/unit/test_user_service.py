"""User administration -- FR-1400 to FR-1405.

The last-Admin guard gets the most attention here. On an offline product with
no password-reset channel, removing the only Admin is not an inconvenience:
it ends the site's ability to change a setting, add a user or renew its
licence, and the only remedy is editing the database by hand.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from technowb.core.permissions import Role
from technowb.services.audit import AuditEntry, AuditEvent, AuditTrail
from technowb.services.auth import PasswordPolicy, Session, UserRecord, hash_password
from technowb.services.user_service import UserAdminError, UserService

NOW = datetime(2026, 6, 1, 9, 0, tzinfo=UTC)
PASSWORD = "operator-pass-1"


class FakeUsers:
    """An in-memory user table."""

    def __init__(self) -> None:
        self.rows: dict[int, UserRecord] = {}
        self._next_id = 1

    def add(self, record: UserRecord) -> UserRecord:
        stored = replace(record, id=self._next_id)
        self.rows[self._next_id] = stored
        self._next_id += 1
        return stored

    def find(self, username: str) -> UserRecord | None:
        wanted = username.strip().lower()
        for record in self.rows.values():
            if record.username == wanted:
                return record
        return None

    def get(self, user_id: int) -> UserRecord | None:
        return self.rows.get(user_id)

    def list_all(self, *, include_inactive: bool = True) -> list[UserRecord]:
        rows = list(self.rows.values())
        if not include_inactive:
            rows = [row for row in rows if row.active]
        return sorted(rows, key=lambda row: row.username)

    def count_active_admins(self) -> int:
        return sum(1 for row in self.rows.values() if row.role is Role.ADMIN and row.active)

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
        return self.add(
            UserRecord(
                username=username.strip().lower(),
                full_name=full_name.strip(),
                role=role,
                password_hash=password_hash,
                must_change_password=must_change_password,
            )
        )

    def save(self, record: UserRecord) -> None:
        if record.id is None:
            raise ValueError("never stored")
        self.rows[record.id] = record

    def set_active(self, user_id: int, *, active: bool) -> None:
        row = self.rows[user_id]
        row.active = active


class CollectingSink:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def append(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


@pytest.fixture
def users() -> FakeUsers:
    return FakeUsers()


@pytest.fixture
def sink() -> CollectingSink:
    return CollectingSink()


@pytest.fixture
def service(users: FakeUsers, sink: CollectingSink) -> UserService:
    return UserService(
        users=users,
        audit=AuditTrail(sink=sink, clock=lambda: NOW),
        clock=lambda: NOW,
        # A low cost keeps this suite quick; the production policy lives in
        # the settings registry and is asserted in test_auth.py.
        policy=PasswordPolicy(minimum_length=8),
    )


def _admin(users: FakeUsers, username: str = "owner") -> Session:
    record = users.add(
        UserRecord(
            username=username,
            full_name=username.title(),
            role=Role.ADMIN,
            password_hash=hash_password("admin-pass-1"),
        )
    )
    return Session(
        username=record.username,
        full_name=record.full_name,
        role=Role.ADMIN,
        signed_in_at=NOW,
        user_id=record.id,
    )


def _session_for(record: UserRecord) -> Session:
    return Session(
        username=record.username,
        full_name=record.full_name,
        role=record.role,
        signed_in_at=NOW,
        user_id=record.id,
    )


# --------------------------------------------------------- permissions


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.SUPERVISOR, Role.VIEWER])
def test_only_an_admin_may_manage_users(users: FakeUsers, service: UserService, role: Role) -> None:
    """FR-302, and §3.2: MANAGE_USERS is Admin-only.

    A Supervisor who could create accounts could create an Admin, which makes
    the distinction between the two roles decorative.
    """
    session = Session(username="meena", full_name="Meena", role=role, signed_in_at=NOW, user_id=99)
    with pytest.raises(PermissionError):
        service.create_user(
            session, username="ravi", full_name="Ravi", role=Role.OPERATOR, password=PASSWORD
        )
    with pytest.raises(PermissionError):
        service.list_users(session)


# ------------------------------------------------------------ creating


def test_create_user_stores_the_account(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    record = service.create_user(
        admin, username="Ravi", full_name="Ravi Kumar", role=Role.OPERATOR, password=PASSWORD
    )
    assert record.username == "ravi", "the username is folded to its stored form"
    assert record.full_name == "Ravi Kumar"
    assert record.role is Role.OPERATOR
    assert record.active


def test_a_new_account_must_change_its_password(users: FakeUsers, service: UserService) -> None:
    """Until it does, the Admin knows the password too, so it identifies an
    office rather than a person -- and FR-1405 puts a person on every ticket."""
    admin = _admin(users)
    record = service.create_user(
        admin, username="ravi", full_name="Ravi Kumar", role=Role.OPERATOR, password=PASSWORD
    )
    assert record.must_change_password is True


def test_the_password_is_hashed_not_stored(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    record = service.create_user(
        admin, username="ravi", full_name="Ravi Kumar", role=Role.OPERATOR, password=PASSWORD
    )
    assert PASSWORD not in record.password_hash
    assert record.password_hash.startswith("$argon2id$")


def test_creating_a_user_is_audited(
    users: FakeUsers, service: UserService, sink: CollectingSink
) -> None:
    admin = _admin(users)
    service.create_user(
        admin, username="ravi", full_name="Ravi Kumar", role=Role.OPERATOR, password=PASSWORD
    )
    (entry,) = sink.entries
    assert entry.event_type is AuditEvent.USER_CREATED
    assert "Ravi Kumar" in entry.description
    assert entry.user_name == "Owner"


def test_the_audit_entry_never_contains_the_password(
    users: FakeUsers, service: UserService, sink: CollectingSink
) -> None:
    admin = _admin(users)
    service.create_user(
        admin, username="ravi", full_name="Ravi Kumar", role=Role.OPERATOR, password=PASSWORD
    )
    assert PASSWORD not in str(sink.entries[0])


def test_a_duplicate_username_is_refused(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    service.create_user(
        admin, username="ravi", full_name="Ravi Kumar", role=Role.OPERATOR, password=PASSWORD
    )
    with pytest.raises(UserAdminError, match="already exists"):
        service.create_user(
            admin, username="RAVI", full_name="Ravi K", role=Role.OPERATOR, password=PASSWORD
        )


def test_a_full_name_is_required(users: FakeUsers, service: UserService) -> None:
    """The audit log shows the full name, not the login."""
    admin = _admin(users)
    with pytest.raises(UserAdminError, match="full name"):
        service.create_user(
            admin, username="ravi", full_name="   ", role=Role.OPERATOR, password=PASSWORD
        )


def test_a_username_is_required(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    with pytest.raises(UserAdminError, match="username is required"):
        service.create_user(
            admin, username="  ", full_name="Ravi Kumar", role=Role.OPERATOR, password=PASSWORD
        )


def test_a_weak_password_is_refused(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    with pytest.raises(ValueError, match="at least 8"):
        service.create_user(
            admin, username="ravi", full_name="Ravi Kumar", role=Role.OPERATOR, password="abc"
        )


# -------------------------------------------------------- last Admin


def test_the_last_admin_cannot_be_disabled(users: FakeUsers, service: UserService) -> None:
    """The guard that matters. There is no way back from this on an offline
    installation with no password-reset channel.

    Reaching it needs a signed-in Admin whose own account has since been
    disabled by someone else -- otherwise the session itself is the second
    active Admin, and the self-disable rule refuses first. That is a real
    sequence, not a contrivance: the owner stays signed in all shift.
    """
    stale = _admin(users)
    sole = users.add(
        UserRecord(
            username="sole",
            full_name="Sole Admin",
            role=Role.ADMIN,
            password_hash=hash_password("admin-pass-3"),
        )
    )
    assert stale.user_id is not None
    users.rows[stale.user_id].active = False
    assert users.count_active_admins() == 1

    assert sole.id is not None
    with pytest.raises(UserAdminError, match="only active Admin"):
        service.set_active(stale, user_id=sole.id, active=False)
    assert users.rows[sole.id].active is True


def test_disabling_an_admin_is_allowed_while_another_remains(
    users: FakeUsers, service: UserService
) -> None:
    admin = _admin(users)
    other = users.add(
        UserRecord(
            username="second",
            full_name="Second Admin",
            role=Role.ADMIN,
            password_hash=hash_password("admin-pass-2"),
        )
    )
    assert other.id is not None
    record = service.set_active(admin, user_id=other.id, active=False)
    assert record.active is False


def test_an_admin_cannot_disable_their_own_account(users: FakeUsers, service: UserService) -> None:
    """Even with another Admin available: signing yourself out mid-action
    leaves the application in a state nothing handles."""
    admin = _admin(users)
    users.add(
        UserRecord(
            username="second",
            full_name="Second Admin",
            role=Role.ADMIN,
            password_hash=hash_password("admin-pass-2"),
        )
    )
    assert admin.user_id is not None
    with pytest.raises(UserAdminError, match="signed in with"):
        service.set_active(admin, user_id=admin.user_id, active=False)


def test_the_last_admin_cannot_be_demoted(users: FakeUsers, service: UserService) -> None:
    """What happens when the owner decides they are "really just a supervisor"."""
    admin = _admin(users)
    assert admin.user_id is not None
    with pytest.raises(UserAdminError, match="only active Admin"):
        service.change_role(admin, admin.user_id, Role.SUPERVISOR)


def test_an_admin_can_be_demoted_while_another_remains(
    users: FakeUsers, service: UserService
) -> None:
    admin = _admin(users)
    users.add(
        UserRecord(
            username="second",
            full_name="Second Admin",
            role=Role.ADMIN,
            password_hash=hash_password("admin-pass-2"),
        )
    )
    assert admin.user_id is not None
    record = service.change_role(admin, admin.user_id, Role.SUPERVISOR)
    assert record.role is Role.SUPERVISOR


def test_promoting_to_admin_is_never_blocked(users: FakeUsers, service: UserService) -> None:
    """The guard is about losing the last Admin, not about gaining one."""
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    assert operator.id is not None
    assert service.change_role(admin, operator.id, Role.ADMIN).role is Role.ADMIN


def test_a_role_change_is_audited(
    users: FakeUsers, service: UserService, sink: CollectingSink
) -> None:
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    assert operator.id is not None
    service.change_role(admin, operator.id, Role.SUPERVISOR)
    (entry,) = sink.entries
    assert entry.event_type is AuditEvent.USER_EDITED
    assert "OPERATOR" in (entry.old_value or "")
    assert "SUPERVISOR" in (entry.new_value or "")


# ------------------------------------------------------------ editing


def test_rename_changes_the_display_name(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    assert operator.id is not None
    record = service.rename(admin, operator.id, "Ravi Kumaran")
    assert record.full_name == "Ravi Kumaran"
    assert record.username == "ravi", "the login itself does not move"


def test_rename_refuses_a_blank_name(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    assert operator.id is not None
    with pytest.raises(UserAdminError):
        service.rename(admin, operator.id, "  ")


def test_editing_a_user_who_has_gone_is_reported(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    with pytest.raises(UserAdminError, match="no longer exists"):
        service.rename(admin, 4242, "Nobody")


def test_re_enabling_clears_the_lockout(users: FakeUsers, service: UserService) -> None:
    """The Admin's intent in re-enabling an account is that the person can
    sign in, not that they wait out a lock first."""
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
            active=False,
            failed_attempts=5,
            locked_until=NOW,
        )
    )
    assert operator.id is not None
    record = service.set_active(admin, user_id=operator.id, active=True)
    assert record.active is True
    assert record.failed_attempts == 0
    assert record.locked_until is None


def test_unlock_clears_a_lock_before_it_expires(
    users: FakeUsers, service: UserService, sink: CollectingSink
) -> None:
    """FR-1404. Waiting fifteen minutes with a truck on the deck is not an
    option the site will accept."""
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
            failed_attempts=5,
            locked_until=NOW,
        )
    )
    assert operator.id is not None
    record = service.unlock(admin, operator.id)
    assert record.failed_attempts == 0
    assert record.locked_until is None
    assert sink.entries[0].event_type is AuditEvent.USER_EDITED


# ---------------------------------------------------------- passwords


def test_a_user_changes_their_own_password(users: FakeUsers, service: UserService) -> None:
    record = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
            must_change_password=True,
        )
    )
    original_hash = record.password_hash
    updated = service.change_own_password(
        _session_for(record), current_password=PASSWORD, new_password="brand-new-pass"
    )
    assert updated.must_change_password is False
    assert updated.password_hash != original_hash


def test_changing_your_own_password_needs_the_current_one(
    users: FakeUsers, service: UserService
) -> None:
    """A cabin PC left signed in must not let the next person through the
    door take the account over."""
    record = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    with pytest.raises(UserAdminError, match="current password"):
        service.change_own_password(
            _session_for(record), current_password="guessing", new_password="brand-new-pass"
        )


def test_the_new_password_must_differ(users: FakeUsers, service: UserService) -> None:
    record = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    with pytest.raises(UserAdminError, match="different"):
        service.change_own_password(
            _session_for(record), current_password=PASSWORD, new_password=PASSWORD
        )


def test_changing_your_own_password_needs_no_admin_rights(
    users: FakeUsers, service: UserService, sink: CollectingSink
) -> None:
    """An Operator must be able to do this; requiring MANAGE_USERS would mean
    only the Admin could ever change a password."""
    record = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    service.change_own_password(
        _session_for(record), current_password=PASSWORD, new_password="brand-new-pass"
    )
    assert sink.entries[0].event_type is AuditEvent.PASSWORD_CHANGED


def test_an_admin_reset_forces_a_change_at_next_sign_in(
    users: FakeUsers, service: UserService
) -> None:
    """FR-1402. The Admin's temporary password must stop being a working
    credential as soon as the user signs in with it."""
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
            failed_attempts=3,
        )
    )
    assert operator.id is not None
    record = service.reset_password(admin, operator.id, "temporary-pass-9")
    assert record.must_change_password is True
    assert record.failed_attempts == 0


def test_a_reset_is_attributed_and_audited(
    users: FakeUsers, service: UserService, sink: CollectingSink
) -> None:
    """The distinction from D15 in one assertion: a reset has a person's name
    on it. The predecessor's silent reset had none, because nobody did it."""
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    assert operator.id is not None
    service.reset_password(admin, operator.id, "temporary-pass-9")
    (entry,) = sink.entries
    assert entry.event_type is AuditEvent.PASSWORD_RESET
    assert entry.user_name == "Owner"
    assert "ravi" in entry.description
    assert "temporary-pass-9" not in str(entry)


def test_only_an_admin_may_reset_someone_elses_password(
    users: FakeUsers, service: UserService
) -> None:
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    supervisor = users.add(
        UserRecord(
            username="meena",
            full_name="Meena",
            role=Role.SUPERVISOR,
            password_hash=hash_password("super-pass-1"),
        )
    )
    assert operator.id is not None
    with pytest.raises(PermissionError):
        service.reset_password(_session_for(supervisor), operator.id, "temporary-pass-9")


def test_a_reset_password_must_meet_the_policy(users: FakeUsers, service: UserService) -> None:
    admin = _admin(users)
    operator = users.add(
        UserRecord(
            username="ravi",
            full_name="Ravi Kumar",
            role=Role.OPERATOR,
            password_hash=hash_password(PASSWORD),
        )
    )
    assert operator.id is not None
    with pytest.raises(ValueError, match="at least 8"):
        service.reset_password(admin, operator.id, "abc")
