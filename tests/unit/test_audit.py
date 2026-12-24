"""The audit trail -- FR-1209 to FR-1213.

The predecessor's log recorded what happened and never who did it (AS-IS
§A7), which is why the first test here is that every entry carries a name.
An audit trail that cannot answer "who cancelled this ticket" is a diagnostics
log with a longer retention period.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal

import pytest

from technowb.core.permissions import Role
from technowb.services.audit import AuditEntry, AuditEvent, AuditTrail
from technowb.services.auth import Session

NOW = datetime(2026, 6, 1, 14, 5, tzinfo=UTC)


class FakeSink:
    """Collects entries in memory. The repository is the real implementation."""

    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []

    def append(self, entry: AuditEntry) -> None:
        self.entries.append(entry)


@pytest.fixture
def sink() -> FakeSink:
    return FakeSink()


@pytest.fixture
def trail(sink: FakeSink) -> AuditTrail:
    return AuditTrail(sink=sink, clock=lambda: NOW)


def _session(
    username: str = "ravi",
    full_name: str = "Ravi Kumar",
    role: Role = Role.OPERATOR,
    approved_by: str | None = None,
) -> Session:
    return Session(
        username=username,
        full_name=full_name,
        role=role,
        signed_in_at=NOW,
        approved_by=approved_by,
    )


# --------------------------------------------------------- who did it


def test_every_entry_names_the_user(trail: AuditTrail, sink: FakeSink) -> None:
    """The whole point of FR-1209. AS-IS §A7 recorded no name at all."""
    trail.record(_session(), AuditEvent.TICKET_CREATED, "Ticket 1041 created")
    (entry,) = sink.entries
    assert entry.user_name == "Ravi Kumar"
    assert entry.user_role == "OPERATOR"


def test_username_is_used_when_there_is_no_full_name(trail: AuditTrail, sink: FakeSink) -> None:
    """An entry must never read as having been done by nobody."""
    trail.record(_session(full_name=""), AuditEvent.TICKET_CREATED, "Ticket 1041 created")
    assert sink.entries[0].user_name == "ravi"


def test_the_name_is_denormalised(trail: AuditTrail, sink: FakeSink) -> None:
    """FR-1210: stored as text, not as a foreign key.

    A renamed or deactivated user must not change what a two-year-old entry
    says, and must not be undeletable merely because the audit log points at
    them.
    """
    trail.record(_session(), AuditEvent.TICKET_CREATED, "Ticket 1041 created")
    entry = sink.entries[0]
    assert isinstance(entry.user_name, str)
    assert isinstance(entry.user_role, str)


def test_an_approved_action_names_both_people(trail: AuditTrail, sink: FakeSink) -> None:
    """FR-303. Without the approver, an override is anonymous."""
    session = _session(approved_by="meena")
    trail.record(
        session,
        AuditEvent.MANUAL_WEIGHT,
        "First weight entered manually",
        reason="Indicator cable replaced mid-shift",
    )
    entry = sink.entries[0]
    assert entry.user_name == "Ravi Kumar"
    assert entry.approved_by == "meena"


def test_an_unapproved_action_has_no_approver(trail: AuditTrail, sink: FakeSink) -> None:
    trail.record(_session(), AuditEvent.TICKET_CREATED, "Ticket 1041 created")
    assert sink.entries[0].approved_by is None


def test_the_clock_is_injected(sink: FakeSink) -> None:
    """So the retention window and the day-end report can be tested at all."""
    stamps = iter([NOW, NOW.replace(hour=15)])
    trail = AuditTrail(sink=sink, clock=lambda: next(stamps))
    trail.record(_session(), AuditEvent.LOGIN, "Signed in")
    trail.record(_session(), AuditEvent.LOGOUT, "Signed out")
    assert [entry.occurred_at.hour for entry in sink.entries] == [14, 15]


# ------------------------------------------------------------- reasons

_REASON_REQUIRED = [
    AuditEvent.TICKET_CANCELLED,
    AuditEvent.TICKET_VOIDED,
    AuditEvent.MANUAL_WEIGHT,
    AuditEvent.UNSTABLE_CAPTURE,
    AuditEvent.CREDIT_LIMIT_OVERRIDE,
    AuditEvent.DATA_RESET,
    AuditEvent.FACTORY_RESET,
]


@pytest.mark.parametrize("event", _REASON_REQUIRED)
def test_reason_requiring_events_are_flagged(event: AuditEvent) -> None:
    assert event.requires_reason


@pytest.mark.parametrize("event", _REASON_REQUIRED)
@pytest.mark.parametrize("reason", [None, "", "   ", "\t\n"])
def test_a_blank_reason_is_refused(
    trail: AuditTrail, sink: FakeSink, event: AuditEvent, reason: str | None
) -> None:
    """FR-1201. "Cancelled -- reason: (blank)" is not a reason.

    Refused before the write, so the message names the event instead of
    surfacing a database constraint violation several frames up.
    """
    with pytest.raises(ValueError, match=event.value):
        trail.record(_session(), event, "something happened", reason=reason)
    assert sink.entries == [], "a refused entry must not reach the sink"


def test_the_reason_is_stripped(trail: AuditTrail, sink: FakeSink) -> None:
    trail.record(
        _session(),
        AuditEvent.TICKET_CANCELLED,
        "Ticket 1041 cancelled",
        reason="  Truck left without second weight  ",
    )
    assert sink.entries[0].reason == "Truck left without second weight"


def test_ordinary_events_need_no_reason(trail: AuditTrail, sink: FakeSink) -> None:
    trail.record(_session(), AuditEvent.TICKET_COMPLETED, "Ticket 1041 completed")
    assert sink.entries[0].reason is None


@pytest.mark.parametrize("event", [AuditEvent.LOGIN, AuditEvent.BACKUP_TAKEN])
def test_a_reason_is_still_accepted_where_optional(
    trail: AuditTrail, sink: FakeSink, event: AuditEvent
) -> None:
    trail.record(_session(), event, "x", reason="scheduled")
    assert sink.entries[0].reason == "scheduled"


# --------------------------------------------------------- serialisation


def test_decimal_is_stored_as_text_not_float(trail: AuditTrail, sink: FakeSink) -> None:
    """FR-1603. An audit entry about a money change must not round it.

    ``str(Decimal("1234.55"))`` is exact; ``float`` is not, and an audit log
    that disagrees with the ticket by a paise is worse than no audit log.
    """
    trail.record(
        _session(role=Role.SUPERVISOR),
        AuditEvent.RATE_OVERRIDE,
        "Rate changed",
        old_value=Decimal("1234.55"),
        new_value=Decimal("1300.05"),
    )
    entry = sink.entries[0]
    assert entry.old_value == "1234.55"
    assert entry.new_value == "1300.05"


def test_a_value_of_none_stays_none(trail: AuditTrail, sink: FakeSink) -> None:
    """ "None" as the literal text would read as a value that was set."""
    trail.record(_session(), AuditEvent.TICKET_CREATED, "x", old_value=None, new_value="1041")
    entry = sink.entries[0]
    assert entry.old_value is None
    assert entry.new_value == "1041"


def test_structured_values_are_json_with_stable_key_order(
    trail: AuditTrail, sink: FakeSink
) -> None:
    """Sorted keys so two entries recording the same change compare equal."""
    trail.record(
        _session(role=Role.ADMIN),
        AuditEvent.SETTINGS_CHANGED,
        "Serial port changed",
        new_value={"port": "COM3", "baud": 9600},
    )
    assert sink.entries[0].new_value == json.dumps({"baud": 9600, "port": "COM3"}, sort_keys=True)


def test_a_value_the_serialiser_does_not_know_is_still_recorded(
    trail: AuditTrail, sink: FakeSink
) -> None:
    """Losing the value is worse than recording its repr."""
    trail.record(_session(role=Role.ADMIN), AuditEvent.SETTINGS_CHANGED, "x", new_value=NOW)
    assert "2026-06-01" in (sink.entries[0].new_value or "")


# ------------------------------------------------------------- failed sign-in


def test_a_failed_sign_in_is_recorded(trail: AuditTrail, sink: FakeSink) -> None:
    """FR-1404. The predecessor recorded none, so password guessing was
    invisible (AS-IS §A7.1)."""
    trail.record_failed_login("ravi", reason="Wrong password")
    entry = sink.entries[0]
    assert entry.event_type is AuditEvent.LOGIN_FAILED
    assert entry.user_name == "ravi"
    assert entry.user_role == "(none)"
    assert entry.reason == "Wrong password"


def test_a_failed_sign_in_for_an_unknown_name_is_still_recorded(
    trail: AuditTrail, sink: FakeSink
) -> None:
    """An attacker trying usernames that do not exist is the signal, not noise."""
    trail.record_failed_login("", reason="No such user")
    assert sink.entries[0].user_name == "(unknown)"


# ------------------------------------------------------------- field changes


def test_a_field_change_records_both_values(trail: AuditTrail, sink: FakeSink) -> None:
    """FR-1210. "Settings changed" alone is a note, not an audit entry."""
    entry = trail.record_change(
        _session(role=Role.SUPERVISOR),
        AuditEvent.MASTER_EDITED,
        entity_type="party",
        entity_id="42",
        field="credit_limit",
        before=Decimal("50000.00"),
        after=Decimal("75000.00"),
    )
    assert entry.entity_type == "party"
    assert entry.entity_id == "42"
    assert "credit_limit" in entry.description
    assert json.loads(entry.old_value or "") == {"credit_limit": "50000.00"}
    assert json.loads(entry.new_value or "") == {"credit_limit": "75000.00"}


def test_a_field_change_can_carry_a_reason(trail: AuditTrail, sink: FakeSink) -> None:
    entry = trail.record_change(
        _session(role=Role.SUPERVISOR),
        AuditEvent.STORED_TARE_CHANGED,
        entity_type="vehicle",
        entity_id="TN38AB1234",
        field="stored_tare_kg",
        before=12000,
        after=12150,
        reason="Reweighed empty on 01-Jun",
    )
    assert entry.reason == "Reweighed empty on 01-Jun"


# ------------------------------------------------------------- the event set


def test_the_entry_is_frozen() -> None:
    """FR-1210: immutable. Editing history in place is the defect we are
    replacing, so the carrier itself refuses assignment."""
    entry = AuditEntry(
        occurred_at=NOW,
        user_name="Ravi Kumar",
        user_role="OPERATOR",
        event_type=AuditEvent.LOGIN,
        description="Signed in",
    )
    with pytest.raises((AttributeError, TypeError)):
        entry.description = "Signed out"  # type: ignore[misc]


@pytest.mark.parametrize(
    "name",
    [
        "TICKET_CREATED",
        "TICKET_CANCELLED",
        "MANUAL_WEIGHT",
        "RATE_OVERRIDE",
        "STORED_TARE_CHANGED",
        "LOGIN",
        "LOGIN_FAILED",
        "PASSWORD_RESET",
        "SETTINGS_CHANGED",
        "DATA_RESET",
        "RESTORE_PERFORMED",
    ],
)
def test_the_minimum_event_set_exists(name: str) -> None:
    """FR-1211 names these explicitly; removing one is a spec change."""
    assert name in AuditEvent.__members__


def test_event_values_match_their_names() -> None:
    """The value is what is written to the database and read back seven years
    later, so it must not drift from the name used in code."""
    for event in AuditEvent:
        assert event.value == event.name
