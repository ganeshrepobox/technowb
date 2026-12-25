"""The audit log -- FR-1209 to FR-1213.

A **business record**, not a diagnostics log. The diagnostics log is rotating
and disposable; this is retained seven years (FR-1212), included in backups,
and cannot be edited or deleted from within the application at any role --
enforced by a database trigger, not by this module.

The predecessor's log recorded *what happened* but **never who did it**
(AS-IS §A7). An audit trail without a name on each entry cannot answer the
only question anyone ever asks of it. Every entry here carries the user's
name and role, denormalised deliberately so the entry still reads correctly
after that user is renamed or deactivated.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any, Protocol

from technowb.services.auth import Session

__all__ = ["AuditEntry", "AuditEvent", "AuditSink", "AuditTrail"]

log = logging.getLogger(__name__)


class AuditEvent(StrEnum):
    """The events FR-1211 requires, at minimum."""

    # Tickets
    TICKET_CREATED = "TICKET_CREATED"
    TICKET_COMPLETED = "TICKET_COMPLETED"
    TICKET_CANCELLED = "TICKET_CANCELLED"
    TICKET_VOIDED = "TICKET_VOIDED"
    TICKET_REPRINTED = "TICKET_REPRINTED"
    # Weights
    MANUAL_WEIGHT = "MANUAL_WEIGHT"
    UNSTABLE_CAPTURE = "UNSTABLE_CAPTURE"
    # Money
    RATE_OVERRIDE = "RATE_OVERRIDE"
    CHARGE_OVERRIDE = "CHARGE_OVERRIDE"
    CREDIT_LIMIT_OVERRIDE = "CREDIT_LIMIT_OVERRIDE"
    PAYMENT_RECORDED = "PAYMENT_RECORDED"
    # Masters
    MASTER_CREATED = "MASTER_CREATED"
    MASTER_EDITED = "MASTER_EDITED"
    MASTER_DEACTIVATED = "MASTER_DEACTIVATED"
    STORED_TARE_CHANGED = "STORED_TARE_CHANGED"
    # Security
    LOGIN = "LOGIN"
    LOGIN_FAILED = "LOGIN_FAILED"
    LOGOUT = "LOGOUT"
    USER_CREATED = "USER_CREATED"
    USER_EDITED = "USER_EDITED"
    USER_DISABLED = "USER_DISABLED"
    PASSWORD_CHANGED = "PASSWORD_CHANGED"
    PASSWORD_RESET = "PASSWORD_RESET"
    # System
    SETTINGS_CHANGED = "SETTINGS_CHANGED"
    LICENCE_ACTIVATED = "LICENCE_ACTIVATED"
    DATA_RESET = "DATA_RESET"
    FACTORY_RESET = "FACTORY_RESET"
    BACKUP_TAKEN = "BACKUP_TAKEN"
    # NFR-700. A diagnostics bundle leaves the site, so the fact that one
    # was made is part of the record even though its contents are redacted.
    DIAGNOSTICS_EXPORTED = "DIAGNOSTICS_EXPORTED"
    RESTORE_PERFORMED = "RESTORE_PERFORMED"
    MIGRATION_RUN = "MIGRATION_RUN"

    @property
    def requires_reason(self) -> bool:
        """Events that are meaningless without one.

        FR-1201 and FR-515 make the reason mandatory in the database too; this
        catches it before the write so the message names the event rather than
        surfacing a constraint violation.
        """
        return self in {
            AuditEvent.TICKET_CANCELLED,
            AuditEvent.TICKET_VOIDED,
            AuditEvent.MANUAL_WEIGHT,
            AuditEvent.UNSTABLE_CAPTURE,
            AuditEvent.CREDIT_LIMIT_OVERRIDE,
            AuditEvent.DATA_RESET,
            AuditEvent.FACTORY_RESET,
        }


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """One immutable record -- FR-1210."""

    occurred_at: datetime
    user_name: str
    user_role: str
    event_type: AuditEvent
    description: str
    # The name is what is read; the id is what joins. Nullable because a
    # failed sign-in has no user to point at, and because an entry must
    # outlive the account it names.
    user_id: int | None = None
    entity_type: str | None = None
    entity_id: str | None = None
    old_value: str | None = None
    new_value: str | None = None
    reason: str | None = None
    # FR-303: when a Supervisor authorised an Operator's action, BOTH names
    # must appear or the override is effectively anonymous.
    approved_by: str | None = None


class AuditSink(Protocol):
    """Where entries are written. The repository implements this."""

    def append(self, entry: AuditEntry) -> None: ...


def _serialise(value: Any) -> str | None:
    """Render an old/new value for storage.

    Decimal is stringified rather than floated -- an audit entry recording a
    money change must not itself introduce a rounding error (FR-1603).
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dict | list):
        return json.dumps(value, default=str, sort_keys=True)
    return str(value)


@dataclass
class AuditTrail:
    """Writes audit entries for the signed-in user.

    Constructed per session so no caller has to remember to pass the user --
    forgetting that is precisely how the predecessor's log ended up with no
    names in it.
    """

    sink: AuditSink
    clock: Callable[[], datetime]

    def record(
        self,
        session: Session,
        event: AuditEvent,
        description: str,
        *,
        entity_type: str | None = None,
        entity_id: str | None = None,
        old_value: Any = None,
        new_value: Any = None,
        reason: str | None = None,
    ) -> AuditEntry:
        """Append one entry and return it.

        Raises before writing if a reason-requiring event has none -- better a
        clear error here than a database constraint violation three frames up.
        """
        if event.requires_reason and not (reason and reason.strip()):
            raise ValueError(f"{event.value} requires a reason (FR-1201)")

        entry = AuditEntry(
            occurred_at=self.clock(),
            user_name=session.full_name or session.username,
            user_role=session.role.value,
            user_id=session.user_id,
            event_type=event,
            description=description,
            entity_type=entity_type,
            entity_id=entity_id,
            old_value=_serialise(old_value),
            new_value=_serialise(new_value),
            reason=reason.strip() if reason else None,
            approved_by=session.approved_by,
        )
        self.sink.append(entry)
        return entry

    def record_failed_login(self, username: str, *, reason: str) -> AuditEntry:
        """A failed sign-in has no session, so it is recorded separately.

        FR-1404 requires every failed attempt to be audited. The predecessor
        recorded none at all, so a password-guessing attempt left no trace
        whatsoever (AS-IS §A7.1).
        """
        entry = AuditEntry(
            occurred_at=self.clock(),
            user_name=username or "(unknown)",
            user_role="(none)",
            event_type=AuditEvent.LOGIN_FAILED,
            description=f"Failed sign-in for {username or '(unknown)'}",
            reason=reason,
        )
        self.sink.append(entry)
        return entry

    def record_change(
        self,
        session: Session,
        event: AuditEvent,
        *,
        entity_type: str,
        entity_id: str,
        field: str,
        before: Any,
        after: Any,
        reason: str | None = None,
    ) -> AuditEntry:
        """A field change, with its old and new values -- FR-1210.

        "Settings changed" without saying which setting, from what, to what,
        is not an audit entry; it is a note that something happened.
        """
        return self.record(
            session,
            event,
            f"{entity_type} {entity_id}: {field} changed",
            entity_type=entity_type,
            entity_id=entity_id,
            old_value={field: before},
            new_value={field: after},
            reason=reason,
        )
