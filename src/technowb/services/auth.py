"""Authentication -- password hashing, lockout, and the signed-in session.

Two of the predecessor's worst defects were here:

**D14** -- passwords were bare unsalted ``hashlib.sha256``. No salt, no KDF,
no iteration count, stored in a world-readable JSON file alongside the SMTP
and camera passwords in clear text.

**D15** -- any stored hash that was not exactly 64 characters was *silently
reset to the shipped factory default*. On a machine whose default password is
printed in the manual, that is a remote-takeover hazard dressed up as a
migration helper. FR-1402 forbids it outright: **never silently reset a
password**.

Argon2id is used here because it is memory-hard, so a stolen database cannot
be attacked with a GPU at the rate SHA-256 allows.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

from technowb.core.permissions import Capability, Role, can, require

__all__ = [
    "AuthenticationError",
    "LockedOutError",
    "PasswordPolicy",
    "Session",
    "UserRecord",
    "hash_password",
    "needs_rehash",
    "verify_password",
]

log = logging.getLogger(__name__)

# Defaults are argon2-cffi's, which track the RFC 9106 guidance. Raising them
# later is safe: `needs_rehash` detects an old hash and the password is
# re-hashed on the next successful sign-in.
_hasher = PasswordHasher()


class AuthenticationError(Exception):
    """Sign-in failed.

    Deliberately says nothing about WHICH half was wrong. Distinguishing
    "no such user" from "wrong password" tells an attacker which usernames
    exist.
    """


class LockedOutError(AuthenticationError):
    """The account is locked after too many failed attempts -- FR-1404."""


@dataclass(frozen=True, slots=True)
class PasswordPolicy:
    """FR-1403, FR-1404. Configurable per site."""

    minimum_length: int = 8
    lockout_threshold: int = 5
    lockout_minutes: int = 15

    def validate(self, password: str) -> None:
        if len(password) < self.minimum_length:
            raise ValueError(f"Password must be at least {self.minimum_length} characters")


@dataclass(slots=True)
class UserRecord:
    """The authentication-relevant fields of a user.

    A plain carrier so this module never touches the ORM -- the repository
    loads and saves it.
    """

    username: str
    full_name: str
    role: Role
    password_hash: str
    # Set once the record has been persisted. Carried into the Session so an
    # audit entry and a ticket can reference the row as well as name the
    # person -- the name is what is read, the id is what joins.
    id: int | None = None
    active: bool = True
    must_change_password: bool = False
    failed_attempts: int = 0
    locked_until: datetime | None = None


@dataclass(frozen=True, slots=True)
class Session:
    """A signed-in user -- FR-1405.

    Every ticket records the operator, and every cancel or override records
    the approver. The predecessor's log recorded what happened but never who
    did it, which made its audit trail unusable.
    """

    username: str
    full_name: str
    role: Role
    signed_in_at: datetime
    user_id: int | None = None
    # FR-303: set when a Supervisor authorises a single action for an
    # Operator, so the audit entry can name both people.
    approved_by: str | None = None

    def can(self, capability: Capability) -> bool:
        return can(self.role, capability)

    def require(self, capability: Capability) -> None:
        require(self.role, capability)

    def with_approval(self, approver: Session) -> Session:
        """A copy carrying a Supervisor's in-place authorisation -- FR-303.

        The approver must actually hold the authority; an Operator cannot
        approve another Operator.
        """
        if approver.role not in (Role.SUPERVISOR, Role.ADMIN):
            raise PermissionError(f"{approver.role.value} cannot authorise another user's action")
        return Session(
            username=self.username,
            full_name=self.full_name,
            role=approver.role,
            signed_in_at=self.signed_in_at,
            user_id=self.user_id,
            approved_by=approver.username,
        )


def hash_password(password: str, *, policy: PasswordPolicy | None = None) -> str:
    """Hash a password with Argon2id -- FR-1401."""
    (policy or PasswordPolicy()).validate(password)
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Check a password against its hash.

    A malformed or unrecognised hash returns False. It does **not** reset the
    password, which is exactly what the predecessor did (D15) -- a corrupt
    hash means "this user cannot sign in until an Admin resets it", not
    "anyone may sign in with the documented default".
    """
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
    except InvalidHashError:
        log.error(
            "stored password hash is malformed -- the account cannot sign in "
            "until an Admin resets it. The password is NOT being reset (FR-1402)."
        )
        return False


def needs_rehash(password_hash: str) -> bool:
    """Whether the hash should be upgraded on the next successful sign-in.

    Lets the Argon2 parameters be raised later without a flag day: each user's
    hash is migrated the next time they sign in correctly.
    """
    try:
        return _hasher.check_needs_rehash(password_hash)
    except InvalidHashError:
        return False


def authenticate(
    user: UserRecord | None,
    password: str,
    *,
    now: datetime,
    policy: PasswordPolicy | None = None,
) -> Session:
    """Sign a user in, or raise.

    ``user`` may be ``None`` for an unknown username; the same error is raised
    either way so the response does not reveal which usernames exist.

    The caller persists the mutated ``UserRecord`` -- the attempt counter and
    lock must survive a restart, or lockout is defeated by closing the app.
    """
    policy = policy or PasswordPolicy()

    if user is None or not user.active:
        # Still hash something, so a missing user does not return measurably
        # faster than a wrong password.
        _hasher.hash(password or "x" * 12)
        raise AuthenticationError("Invalid username or password")

    if user.locked_until is not None and now < user.locked_until:
        remaining = int((user.locked_until - now).total_seconds() / 60) + 1
        raise LockedOutError(
            f"Account locked after {policy.lockout_threshold} failed attempts. "
            f"Try again in {remaining} minute(s)."
        )

    if not verify_password(password, user.password_hash):
        user.failed_attempts += 1
        if user.failed_attempts >= policy.lockout_threshold:
            user.locked_until = now + timedelta(minutes=policy.lockout_minutes)
            log.warning(
                "account %s locked after %d failed attempts",
                user.username,
                user.failed_attempts,
            )
        raise AuthenticationError("Invalid username or password")

    user.failed_attempts = 0
    user.locked_until = None
    return Session(
        username=user.username,
        full_name=user.full_name,
        role=user.role,
        signed_in_at=now,
        user_id=user.id,
    )
