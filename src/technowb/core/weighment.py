"""The weighment lifecycle state machine -- docs/REQUIREMENTS.md section 4.1.

```
   (new) --> DRAFT --> PENDING --> COMPLETED --> CANCELLED
               |          |
               |          +------> VOIDED
               |
               +--> (discarded, never persisted)
```

BR-400: transitions are one-directional. A COMPLETED ticket can only become
CANCELLED; CANCELLED and VOIDED are terminal. There is no un-cancel -- a
corrected ticket is a NEW ticket that references the cancelled one (FR-1206).

BR-401: a ticket number is consumed the moment a ticket first reaches PENDING
or COMPLETED and is never reused, including by a cancelled ticket. Gaps in
the series are therefore expected and correct (FR-706).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from technowb.core.types import TicketStatus, TicketType

__all__ = [
    "PendingTicketView",
    "TransitionError",
    "can_transition",
    "is_stale",
    "require_transition",
    "resolve_initial_status",
    "stale_bucket",
]


class TransitionError(ValueError):
    """An attempted status change is not permitted by BR-400."""


# The complete set of permitted moves. Anything absent is forbidden, which
# makes the rule auditable at a glance rather than scattered across if-blocks.
_ALLOWED: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.DRAFT: frozenset({TicketStatus.PENDING, TicketStatus.COMPLETED}),
    TicketStatus.PENDING: frozenset({TicketStatus.COMPLETED, TicketStatus.VOIDED}),
    TicketStatus.COMPLETED: frozenset({TicketStatus.CANCELLED}),
    TicketStatus.CANCELLED: frozenset(),
    TicketStatus.VOIDED: frozenset(),
}

# Statuses excluded from every total, in every report (FR-1203, FR-1208).
# Reports filter on this rather than each listing its own exclusions, so a
# new terminal state cannot be forgotten in one report and not another.
EXCLUDED_FROM_TOTALS: frozenset[TicketStatus] = frozenset(
    {TicketStatus.CANCELLED, TicketStatus.VOIDED, TicketStatus.DRAFT}
)


def can_transition(current: TicketStatus, target: TicketStatus) -> bool:
    """Whether ``current -> target`` is permitted."""
    return target in _ALLOWED[current]


def require_transition(current: TicketStatus, target: TicketStatus) -> None:
    """Raise unless the transition is permitted.

    The message explains the rule rather than just refusing, because the most
    likely caller error is attempting to un-cancel -- and the answer there is
    "create a replacement ticket", not "try a different status".
    """
    if can_transition(current, target):
        return

    if current in (TicketStatus.CANCELLED, TicketStatus.VOIDED):
        raise TransitionError(
            f"A {current} ticket is final and cannot become {target}. "
            "Create a new ticket referencing it instead (FR-1206)."
        )
    raise TransitionError(f"A {current} ticket cannot become {target}")


def resolve_initial_status(ticket_type: TicketType, *, has_second_weight: bool) -> TicketStatus:
    """The status a newly saved ticket takes.

    Only the two-visit mode can produce a PENDING ticket, and only when its
    second weight is still outstanding. The other three modes complete in one
    sitting:

    - STORED_TARE nets against the vehicle master (BR-402)
    - SINGLE_VISIT has both weights in hand -- the mode the predecessor
      blocked outright (defect D3)
    - WEIGH_ONLY records one weight and the fee, with no net at all (BR-406),
      and never creates a pending record (BR-407)
    """
    if ticket_type is TicketType.TWO_VISIT and not has_second_weight:
        return TicketStatus.PENDING
    return TicketStatus.COMPLETED


@dataclass(frozen=True, slots=True)
class PendingTicketView:
    """One row of the Open Tickets view -- FR-405, FR-1116.

    Carries material and age because the predecessor's chooser showed neither
    (BR-410), leaving an operator picking between two pending tickets for the
    same vehicle with almost nothing to go on.
    """

    ticket_number: str
    vehicle_number: str
    party_name: str
    material_name: str
    first_weight_kg: int
    captured_at: datetime

    def age(self, *, now: datetime) -> timedelta:
        return now - self.captured_at


def is_stale(captured_at: datetime, *, now: datetime, threshold_hours: int = 24) -> bool:
    """Whether a pending ticket has aged past the configured threshold.

    FR-406, default 24 hours. Staleness only flags a ticket for attention --
    BR-411 forbids auto-voiding, because a vehicle genuinely still on site
    looks identical to one that never came back, and only a human can tell
    them apart. FR-407 requires a Supervisor and a reason.
    """
    return (now - captured_at) >= timedelta(hours=threshold_hours)


def stale_bucket(captured_at: datetime, *, now: datetime) -> str:
    """Ageing bucket for the Open Tickets report -- FR-1116."""
    hours = (now - captured_at).total_seconds() / 3600
    if hours < 4:
        return "under 4h"
    if hours < 12:
        return "4-12h"
    if hours < 24:
        return "12-24h"
    return "over 24h"
