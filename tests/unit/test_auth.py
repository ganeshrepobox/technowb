"""Authentication -- FR-1401 to FR-1405.

The centrepiece is the D15 regression. The predecessor reset any password
hash it could not parse to the shipped factory default, which on a product
whose default password is printed in the manual is a takeover waiting for a
corrupt file. FR-1402 forbids it, and the test below asserts the refusal
rather than trusting the comment.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import UTC, datetime, timedelta

import pytest

from technowb.core.permissions import Capability, Role
from technowb.services import auth
from technowb.services.auth import (
    AuthenticationError,
    LockedOutError,
    PasswordPolicy,
    Session,
    UserRecord,
    authenticate,
    hash_password,
    needs_rehash,
    verify_password,
)

NOW = datetime(2026, 6, 1, 9, 30, tzinfo=UTC)
PASSWORD = "correct-horse-7"


def _user(**overrides: object) -> UserRecord:
    fields: dict[str, object] = {
        "username": "ravi",
        "full_name": "Ravi Kumar",
        "role": Role.OPERATOR,
        "password_hash": hash_password(PASSWORD),
    }
    fields.update(overrides)
    return UserRecord(**fields)  # type: ignore[arg-type]


# --------------------------------------------------------------- hashing


def test_hash_is_argon2id() -> None:
    """FR-1401. Not SHA-256, which is what D14 was."""
    assert hash_password(PASSWORD).startswith("$argon2id$")


def test_hash_is_salted() -> None:
    """Two users with the same password must not share a hash.

    The predecessor's unsalted digests meant one cracked password revealed
    every account that had chosen it, across every site.
    """
    assert hash_password(PASSWORD) != hash_password(PASSWORD)


def test_verify_accepts_the_right_password() -> None:
    assert verify_password(PASSWORD, hash_password(PASSWORD))


def test_verify_rejects_the_wrong_password() -> None:
    assert not verify_password("wrong", hash_password(PASSWORD))


def test_password_policy_enforces_minimum_length() -> None:
    with pytest.raises(ValueError, match="at least 8"):
        hash_password("short")


def test_password_policy_length_is_configurable() -> None:
    policy = PasswordPolicy(minimum_length=12)
    with pytest.raises(ValueError, match="at least 12"):
        hash_password("nineChars", policy=policy)


# ------------------------------------------------------------ D15/FR-1402


def test_malformed_hash_is_rejected_not_reset(caplog: pytest.LogCaptureFixture) -> None:
    """D15/FR-1402: a corrupt hash locks the account; it does not open it."""
    with caplog.at_level(logging.ERROR, logger="technowb.services.auth"):
        assert not verify_password(PASSWORD, "not-a-hash")
    assert "NOT being reset" in caplog.text
    assert "FR-1402" in caplog.text


@pytest.mark.parametrize("password", ["admin", "CUSTOMER", "123456", ""])
def test_no_password_opens_a_malformed_hash(password: str) -> None:
    """Including the predecessor's documented defaults."""
    assert not verify_password(password, "")
    assert not verify_password(password, "garbage")


def test_a_legacy_sha256_hash_does_not_verify() -> None:
    """The exact shape of the predecessor's stored credential.

    A 64-character hex digest is structurally plausible, so a lenient
    implementation might try to treat it as a hash and succeed. It must not:
    the migration has to re-establish the password, not honour the old digest.
    """
    legacy = hashlib.sha256(PASSWORD.encode()).hexdigest()
    assert len(legacy) == 64
    assert not verify_password(PASSWORD, legacy)


def test_needs_rehash_tolerates_a_malformed_hash() -> None:
    """It must not raise -- this runs on the sign-in path."""
    assert needs_rehash("not-a-hash") is False


def test_needs_rehash_is_false_for_a_current_hash() -> None:
    assert needs_rehash(hash_password(PASSWORD)) is False


# ------------------------------------------------------------ authenticate


def test_successful_sign_in_returns_a_session() -> None:
    user = _user()
    session = authenticate(user, PASSWORD, now=NOW)
    assert session.username == "ravi"
    assert session.full_name == "Ravi Kumar"
    assert session.role is Role.OPERATOR
    assert session.signed_in_at == NOW
    assert session.approved_by is None


def test_unknown_user_and_wrong_password_are_indistinguishable() -> None:
    """Anything else enumerates usernames for an attacker."""
    with pytest.raises(AuthenticationError) as unknown:
        authenticate(None, PASSWORD, now=NOW)
    with pytest.raises(AuthenticationError) as wrong:
        authenticate(_user(), "wrong-password", now=NOW)
    assert str(unknown.value) == str(wrong.value)


def test_unknown_user_still_costs_a_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    """Otherwise the response time answers the question the message refuses to.

    Argon2 takes tens of milliseconds; returning immediately for an unknown
    username would make user enumeration trivial over a shared network.
    """
    calls: list[str] = []
    real = auth._hasher

    class RecordingHasher:
        """Delegates to the real hasher -- argon2's own object is read-only."""

        def hash(self, password: str) -> str:
            calls.append(password)
            return real.hash(password)

        def verify(self, password_hash: str, password: str) -> bool:
            return real.verify(password_hash, password)

    monkeypatch.setattr(auth, "_hasher", RecordingHasher())
    with pytest.raises(AuthenticationError):
        authenticate(None, PASSWORD, now=NOW)
    assert calls, "no hash was computed for an unknown username"


def test_empty_password_for_an_unknown_user_does_not_crash() -> None:
    """The dummy hash must satisfy the policy it is handed to."""
    with pytest.raises(AuthenticationError):
        authenticate(None, "", now=NOW)


def test_deactivated_user_cannot_sign_in() -> None:
    with pytest.raises(AuthenticationError):
        authenticate(_user(active=False), PASSWORD, now=NOW)


# ----------------------------------------------------------------- lockout


def test_failed_attempts_accumulate_on_the_record() -> None:
    """FR-1404. The counter is persisted by the caller, not held in memory:
    a counter that resets when the app closes is not a lockout.
    """
    user = _user()
    for expected in (1, 2, 3):
        with pytest.raises(AuthenticationError):
            authenticate(user, "wrong", now=NOW)
        assert user.failed_attempts == expected
    assert user.locked_until is None


def test_account_locks_on_the_threshold_attempt() -> None:
    user = _user()
    for _ in range(5):
        with pytest.raises(AuthenticationError):
            authenticate(user, "wrong", now=NOW)
    assert user.failed_attempts == 5
    assert user.locked_until == NOW + timedelta(minutes=15)


def test_a_locked_account_refuses_even_the_right_password() -> None:
    user = _user(failed_attempts=5, locked_until=NOW + timedelta(minutes=10))
    with pytest.raises(LockedOutError) as excinfo:
        authenticate(user, PASSWORD, now=NOW)
    assert "minute" in str(excinfo.value)


def test_lockout_expires() -> None:
    user = _user(failed_attempts=5, locked_until=NOW)
    session = authenticate(user, PASSWORD, now=NOW + timedelta(seconds=1))
    assert session.username == "ravi"
    assert user.failed_attempts == 0
    assert user.locked_until is None


def test_lockout_window_is_configurable() -> None:
    policy = PasswordPolicy(lockout_threshold=3, lockout_minutes=30)
    user = _user()
    for _ in range(3):
        with pytest.raises(AuthenticationError):
            authenticate(user, "wrong", now=NOW, policy=policy)
    assert user.locked_until == NOW + timedelta(minutes=30)


def test_a_successful_sign_in_clears_the_counter() -> None:
    user = _user(failed_attempts=4)
    authenticate(user, PASSWORD, now=NOW)
    assert user.failed_attempts == 0


def test_locked_out_is_an_authentication_error() -> None:
    """So a caller can catch one exception on the sign-in path."""
    assert issubclass(LockedOutError, AuthenticationError)


# ----------------------------------------------------------------- session


def test_session_delegates_to_the_matrix() -> None:
    session = authenticate(_user(), PASSWORD, now=NOW)
    assert session.can(Capability.WEIGH)
    assert not session.can(Capability.RESET_DATA)
    with pytest.raises(PermissionError):
        session.require(Capability.RESET_DATA)


def _session(username: str, role: Role) -> Session:
    return Session(username=username, full_name=username.title(), role=role, signed_in_at=NOW)


def test_supervisor_approval_names_both_people() -> None:
    """FR-303. An override attributed to nobody is not an override."""
    operator = _session("ravi", Role.OPERATOR)
    approved = operator.with_approval(_session("meena", Role.SUPERVISOR))
    assert approved.username == "ravi"
    assert approved.approved_by == "meena"
    assert approved.can(Capability.CANCEL_TICKET)


def test_an_admin_may_also_approve() -> None:
    operator = _session("ravi", Role.OPERATOR)
    assert operator.with_approval(_session("owner", Role.ADMIN)).approved_by == "owner"


@pytest.mark.parametrize("role", [Role.OPERATOR, Role.VIEWER])
def test_an_unauthorised_user_cannot_approve(role: Role) -> None:
    """Two Operators must not be able to authorise each other."""
    operator = _session("ravi", Role.OPERATOR)
    with pytest.raises(PermissionError):
        operator.with_approval(_session("sunil", role))


def test_approval_does_not_mutate_the_original_session() -> None:
    """The elevation is for one action; the operator stays an Operator."""
    operator = _session("ravi", Role.OPERATOR)
    operator.with_approval(_session("meena", Role.SUPERVISOR))
    assert operator.role is Role.OPERATOR
    assert operator.approved_by is None
