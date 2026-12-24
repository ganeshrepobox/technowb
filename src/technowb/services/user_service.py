"""User administration -- FR-1400 to FR-1405.

The policy that is easy to get wrong and expensive to get wrong is the
**last Admin**. This product is offline, single-site, and has no
password-reset channel: there is no email link, no support back door, and no
second machine to sign in from. An Admin who deactivates or demotes the only
remaining Admin account has locked the site out of its own settings, its user
list and its licence activation, and the only remedy is a database edit by
hand. Every path that could do it is refused here.

The second is **FR-1402**: a password reset must be a deliberate, audited act
by a named Admin. The predecessor reset passwords silently whenever a stored
hash looked malformed (D15), so the audit log recorded nothing and the
account fell back to the password printed in the manual.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

from technowb.core.permissions import Capability, Role
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import (
    PasswordPolicy,
    Session,
    UserRecord,
    hash_password,
    verify_password,
)

__all__ = ["UserAdminError", "UserRepository", "UserService"]


class UserAdminError(Exception):
    """A user-administration action was refused on policy grounds."""


class UserRepository(Protocol):
    """Persistence for user accounts -- ``adapters.db.repositories``."""

    def find(self, username: str) -> UserRecord | None: ...

    def get(self, user_id: int) -> UserRecord | None: ...

    def list_all(self, *, include_inactive: bool = True) -> list[UserRecord]: ...

    def count_active_admins(self) -> int: ...

    def create(
        self,
        *,
        username: str,
        full_name: str,
        role: Role,
        password_hash: str,
        created_at: datetime,
        must_change_password: bool = True,
    ) -> UserRecord: ...

    def save(self, record: UserRecord) -> None: ...

    def set_active(self, user_id: int, *, active: bool) -> None: ...


class _Clock(Protocol):
    def __call__(self) -> datetime: ...


@dataclass
class UserService:
    """Create, edit, disable and reset users -- FR-1400."""

    users: UserRepository
    audit: AuditTrail
    clock: _Clock
    policy: PasswordPolicy = field(default_factory=PasswordPolicy)

    # ------------------------------------------------------------ reading

    def list_users(self, session: Session, *, include_inactive: bool = True) -> list[UserRecord]:
        session.require(Capability.MANAGE_USERS)
        return self.users.list_all(include_inactive=include_inactive)

    # ----------------------------------------------------------- creating

    def create_user(
        self,
        session: Session,
        *,
        username: str,
        full_name: str,
        role: Role,
        password: str,
    ) -> UserRecord:
        """Add an account -- FR-1400.

        The new account must change its password at first sign-in: until then
        the Admin knows it too, so it identifies an office, not a person, and
        FR-1405's "every ticket records the operator" would be a half-truth.
        """
        session.require(Capability.MANAGE_USERS)
        name = username.strip()
        if not name:
            raise UserAdminError("A username is required")
        if not full_name.strip():
            raise UserAdminError("A full name is required -- the audit log shows it, not the login")
        if self.users.find(name) is not None:
            raise UserAdminError(f"A user named {name!r} already exists")
        self.policy.validate(password)

        record = self.users.create(
            username=name,
            full_name=full_name,
            role=role,
            password_hash=hash_password(password, policy=self.policy),
            created_at=self.clock(),
            must_change_password=True,
        )
        self.audit.record(
            session,
            AuditEvent.USER_CREATED,
            f"Created {role.value} account for {record.full_name} ({record.username})",
            entity_type="user",
            entity_id=str(record.id),
            new_value={"username": record.username, "role": role.value},
        )
        return record

    # ------------------------------------------------------------ editing

    def rename(self, session: Session, user_id: int, full_name: str) -> UserRecord:
        """Change the displayed name. The username itself is immutable.

        Renaming the login would orphan nothing -- audit entries store the name
        as text -- but it would make two years of history read as a different
        person, so the account name stays and the display name moves.
        """
        session.require(Capability.MANAGE_USERS)
        record = self._require_user(user_id)
        new_name = full_name.strip()
        if not new_name:
            raise UserAdminError("A full name is required")
        if new_name == record.full_name:
            return record

        before = record.full_name
        record.full_name = new_name
        self.users.save(record)
        self.audit.record_change(
            session,
            AuditEvent.USER_EDITED,
            entity_type="user",
            entity_id=str(user_id),
            field="full_name",
            before=before,
            after=new_name,
        )
        return record

    def change_role(self, session: Session, user_id: int, role: Role) -> UserRecord:
        """Move a user between roles -- FR-1400.

        Refuses to remove the last Admin, including when the Admin is
        demoting themselves. That is not a hypothetical: it is what happens
        when the owner decides they are "really just a supervisor".
        """
        session.require(Capability.MANAGE_USERS)
        record = self._require_user(user_id)
        if role is record.role:
            return record
        if record.role is Role.ADMIN and record.active:
            self._guard_last_admin(
                f"{record.full_name} is the only active Admin, so the role cannot be changed. "
                "Create another Admin first."
            )

        before = record.role
        record.role = role
        self.users.save(record)
        self.audit.record_change(
            session,
            AuditEvent.USER_EDITED,
            entity_type="user",
            entity_id=str(user_id),
            field="role",
            before=before.value,
            after=role.value,
        )
        return record

    def set_active(self, session: Session, user_id: int, *, active: bool) -> UserRecord:
        """Disable or re-enable an account -- FR-1400.

        Never a delete: audit entries reference the account, and a trail
        naming a user who no longer exists is not a trail.
        """
        session.require(Capability.MANAGE_USERS)
        record = self._require_user(user_id)
        if record.active == active:
            return record
        if not active:
            if record.username == session.username:
                raise UserAdminError(
                    "You cannot disable the account you are signed in with. "
                    "Ask another Admin to do it."
                )
            if record.role is Role.ADMIN:
                self._guard_last_admin(
                    f"{record.full_name} is the only active Admin. Disabling it would lock "
                    "this site out of Settings, Users and Licence, and there is no "
                    "password-reset channel on an offline installation."
                )

        self.users.set_active(user_id, active=active)
        record.active = active
        if active:
            record.failed_attempts = 0
            record.locked_until = None
        self.audit.record(
            session,
            AuditEvent.USER_EDITED if active else AuditEvent.USER_DISABLED,
            f"{'Enabled' if active else 'Disabled'} {record.username}",
            entity_type="user",
            entity_id=str(user_id),
            old_value={"active": not active},
            new_value={"active": active},
        )
        return record

    def unlock(self, session: Session, user_id: int) -> UserRecord:
        """Clear a lockout before it expires -- FR-1404.

        The Admin is standing next to the operator who mistyped their
        password five times; waiting fifteen minutes with a truck on the deck
        is not an option the site will accept.
        """
        session.require(Capability.MANAGE_USERS)
        record = self._require_user(user_id)
        if record.failed_attempts == 0 and record.locked_until is None:
            return record

        record.failed_attempts = 0
        record.locked_until = None
        self.users.save(record)
        self.audit.record(
            session,
            AuditEvent.USER_EDITED,
            f"Cleared the sign-in lockout on {record.username}",
            entity_type="user",
            entity_id=str(user_id),
        )
        return record

    # --------------------------------------------------------- passwords

    def change_own_password(
        self, session: Session, *, current_password: str, new_password: str
    ) -> UserRecord:
        """A user changes their own password -- FR-1403.

        The current password is required even though the session is already
        authenticated: a cabin PC left signed in while the operator steps out
        must not let the next person through the door take the account over.
        """
        record = self.users.find(session.username)
        if record is None:
            raise UserAdminError("Your account no longer exists; sign in again")
        if not verify_password(current_password, record.password_hash):
            raise UserAdminError("The current password is not correct")
        if verify_password(new_password, record.password_hash):
            raise UserAdminError("The new password must be different from the current one")
        self.policy.validate(new_password)

        record.password_hash = hash_password(new_password, policy=self.policy)
        record.must_change_password = False
        self.users.save(record)
        self.audit.record(
            session,
            AuditEvent.PASSWORD_CHANGED,
            f"{record.username} changed their own password",
            entity_type="user",
            entity_id=str(record.id),
        )
        return record

    def reset_password(self, session: Session, user_id: int, new_password: str) -> UserRecord:
        """An Admin resets someone's password -- FR-1400, FR-1402.

        Deliberate, attributed and audited -- which is the whole distinction
        from D15. The predecessor reset a password whenever its stored hash
        looked wrong, with no record of it having happened and no person
        responsible. Here a reset requires an Admin, names them, and forces
        the user to choose their own password at the next sign-in so the
        Admin's temporary one stops being a working credential.
        """
        session.require(Capability.MANAGE_USERS)
        record = self._require_user(user_id)
        self.policy.validate(new_password)

        record.password_hash = hash_password(new_password, policy=self.policy)
        record.must_change_password = True
        record.failed_attempts = 0
        record.locked_until = None
        self.users.save(record)
        self.audit.record(
            session,
            AuditEvent.PASSWORD_RESET,
            f"Reset the password for {record.username}; they must change it at next sign-in",
            entity_type="user",
            entity_id=str(user_id),
        )
        return record

    # ------------------------------------------------------------ helpers

    def _require_user(self, user_id: int) -> UserRecord:
        record = self.users.get(user_id)
        if record is None:
            raise UserAdminError(f"User {user_id} no longer exists")
        return record

    def _guard_last_admin(self, message: str) -> None:
        if self.users.count_active_admins() <= 1:
            raise UserAdminError(message)
