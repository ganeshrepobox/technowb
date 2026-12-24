"""Tickets: number allocation, saving, and lookup.

Two requirements shape this module more than the rest.

**FR-705 / defect D27 — allocation is atomic or it fails.** The predecessor
read its next number from a JSON file, and if that read failed for any reason
it fell back to **1**. On a site with ten thousand tickets that silently
produces a duplicate of the very first one, and because nothing enforced
uniqueness (D26) the duplicate was saved. Here the counter lives in a row
that is updated in the same transaction as the ticket, and a failure to
allocate fails the save. There is no fallback value, because every possible
fallback is wrong.

**FR-702 — one row per physical ticket.** A two-visit weighment is one row
that moves PENDING to COMPLETED, not two rows sharing a number. The
predecessor wrote a row per save, which is why its reprint had to ask the
operator which of two identical-looking records they meant.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.models import Ticket, TicketSequence
from technowb.core.numbering import TicketNumberFormat
from technowb.core.types import TicketStatus

__all__ = ["AllocationError", "TicketRepository"]


class AllocationError(RuntimeError):
    """A ticket number could not be allocated.

    Fatal to the save by design. The predecessor treated this as recoverable
    and recovered to 1 (D27).
    """


@dataclass(frozen=True, slots=True)
class TicketRepository:
    """Ticket persistence. Shares the caller's transaction (FR-1605)."""

    db: DbSession

    # ------------------------------------------------------- allocation

    def allocate_number(self, number_format: TicketNumberFormat, *, on: date, now: datetime) -> str:
        """Take the next ticket number in this date's series -- FR-705.

        The row is locked for the duration of the transaction by the write
        itself; SQLite serialises writers, and FR-100 makes this a single-PC
        product with one writer anyway. What matters is that the increment
        and the ticket insert commit together, so a crash between them cannot
        consume a number without issuing a ticket, nor issue one twice.

        Gaps are acceptable and expected -- a rolled-back save burns a number
        (FR-707 reports them). A **duplicate** is not acceptable, so the
        trade is made in that direction deliberately.
        """
        series = number_format.series_key(on)
        row = self.db.get(TicketSequence, series)
        if row is None:
            row = TicketSequence(series_key=series, last_allocated=0, updated_at=now)
            self.db.add(row)
            self.db.flush()

        row.last_allocated += 1
        row.updated_at = now
        self.db.flush()

        number = number_format.format(row.last_allocated, on=on)
        if self.find_by_number(number) is not None:
            # Reachable if the sequence row was reset or restored out of step
            # with the tickets -- exactly the state D27 produced. Refuse
            # rather than overwrite a real ticket.
            raise AllocationError(
                f"Ticket number {number} already exists. The number sequence for "
                f"series {series} is out of step with the tickets; a Supervisor "
                "must correct it before weighing can continue."
            )
        return number

    def last_allocated(self, number_format: TicketNumberFormat, *, on: date) -> int:
        """The highest number issued in this series -- FR-707."""
        row = self.db.get(TicketSequence, number_format.series_key(on))
        return 0 if row is None else row.last_allocated

    # ------------------------------------------------------------ lookup

    def find_by_number(self, ticket_number: str) -> Ticket | None:
        return self.db.scalars(select(Ticket).where(Ticket.ticket_number == ticket_number)).first()

    def find_by_legacy_number(self, legacy_number: str) -> Ticket | None:
        """FR-708: an old slip in a customer's file must still be findable."""
        return self.db.scalars(
            select(Ticket).where(Ticket.legacy_ticket_number == legacy_number)
        ).first()

    def get(self, ticket_id: int) -> Ticket | None:
        return self.db.get(Ticket, ticket_id)

    def open_for_vehicle(self, vehicle_id: int) -> Ticket | None:
        """The PENDING first-weight ticket for this vehicle, if any.

        BR-400: a vehicle with an open ticket is completing that one, not
        starting another. Returns the oldest, so a site that has somehow
        accumulated two completes them in the order they were created rather
        than stranding the older one forever.
        """
        open_tickets = self.all_open_for_vehicle(vehicle_id)
        return open_tickets[0] if open_tickets else None

    def all_open_for_vehicle(self, vehicle_id: int) -> list[Ticket]:
        """Every open ticket for this vehicle, oldest first -- BR-409.

        More than one is permitted and happens: a tipper that brings two
        loads before returning for either weigh-out. BR-410 then makes the
        operator choose, which is only possible if they can all be listed.
        """
        return list(
            self.db.scalars(
                select(Ticket)
                .where(
                    Ticket.vehicle_id == vehicle_id,
                    Ticket.status == TicketStatus.PENDING.value,
                )
                .order_by(Ticket.created_at)
            )
        )

    def pending(self) -> list[Ticket]:
        """Every open ticket, oldest first -- FR-405, FR-1116."""
        return list(
            self.db.scalars(
                select(Ticket)
                .where(Ticket.status == TicketStatus.PENDING.value)
                .order_by(Ticket.created_at)
            )
        )

    # ------------------------------------------------------------ writing

    def add(self, ticket: Ticket) -> Ticket:
        """Insert a ticket. The caller commits."""
        self.db.add(ticket)
        self.db.flush()
        return ticket

    def record_reprint(self, ticket: Ticket, *, now: datetime) -> int:
        """Count a reprint -- FR-811, FR-813.

        The count is on the ticket rather than derived from the audit log, so
        the slip can be watermarked `REPRINT n` without a second query on the
        print path.
        """
        ticket.reprint_count += 1
        ticket.updated_at = now
        self.db.flush()
        return ticket.reprint_count
