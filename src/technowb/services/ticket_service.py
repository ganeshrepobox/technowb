"""Saving a weighment -- FR-700s, FR-1200s, FR-1605.

One method matters here: :meth:`TicketService.save`. It allocates the ticket
number, resolves the masters, writes the ticket and writes the audit entry,
and **either all of that commits or none of it does** (FR-1605). The
predecessor saved a ticket by writing an Excel file, then a PDF, then a JSON
index entry, with no transaction over any of it -- so a failure part-way left
a ticket that existed in one place and not the others, and its reports could
not see tickets whose PDF had failed (defect D6).

The second concern is that a ticket, once saved, is never edited and never
deleted (BR-1200). A wrong ticket is **cancelled with a reason**, keeping its
number, staying visible, and dropping out of every total. The predecessor
offered "delete bill by number" from a menu with no permission check at all.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol

from technowb.adapters.db.masters_repository import MastersRepository
from technowb.adapters.db.models import Ticket
from technowb.adapters.db.ticket_repository import TicketRepository
from technowb.core.calculations import net_from_two_weights
from technowb.core.numbering import TicketNumberFormat
from technowb.core.permissions import Capability
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus
from technowb.core.validation import TicketDraft
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import Session
from technowb.services.weighment_service import PendingTicket

__all__ = ["MasterPolicy", "SaveRefused", "TicketService"]

log = logging.getLogger(__name__)


class SaveRefused(Exception):
    """The ticket could not be saved, with a reason for the operator."""


@dataclass(frozen=True, slots=True)
class MasterPolicy:
    """FR-907: which masters may be created on the fly, and by whom.

    A cabin cannot stop to fill in a master form with a truck on the deck,
    but a site that wants its party list controlled must be able to say so.
    Resolved from `masters.*` in the settings registry by the caller.
    """

    vehicles: bool = True
    parties: bool = False
    materials: bool = False
    products: bool = False
    containers: bool = True
    locations: bool = True


class _Clock(Protocol):
    def __call__(self) -> datetime: ...


@dataclass
class TicketService:
    """Saves, completes and cancels tickets."""

    tickets: TicketRepository
    masters: MastersRepository
    audit: AuditTrail
    clock: _Clock
    number_format: TicketNumberFormat
    policy: MasterPolicy = field(default_factory=MasterPolicy)

    # --------------------------------------------------------------- save

    def save(
        self,
        session: Session,
        draft: TicketDraft,
        *,
        status: TicketStatus,
        weighment_charge: Decimal,
        total_payable: Decimal,
        gst_amount: Decimal | None = None,
        first_weight_at: datetime | None = None,
        second_weight_at: datetime | None = None,
        stored_tare_kg: int | None = None,
        stored_tare_captured_at: datetime | None = None,
        manual_weight: bool = False,
        manual_weight_reason: str | None = None,
        unstable_capture: bool = False,
        simulated: bool = False,
        existing: Ticket | None = None,
    ) -> Ticket:
        """Write a weighment -- a new ticket, or the second half of one.

        ``existing`` is the PENDING ticket being completed. FR-702 keeps that
        as **one row** moving PENDING to COMPLETED, rather than the
        predecessor's second row sharing the first one's number -- which is
        why its reprint had to ask the operator which record they meant.
        """
        session.require(Capability.WEIGH)
        now = self.clock()

        vehicle = self.masters.resolve_vehicle(
            draft.vehicle_number, allow_create=self.policy.vehicles
        )
        party = self.masters.resolve_party(draft.party, allow_create=self.policy.parties)
        product = self.masters.resolve_product(draft.product, allow_create=self.policy.products)
        material = self.masters.resolve_material(draft.material, allow_create=self.policy.materials)
        container = self.masters.resolve_container(
            draft.container_no, allow_create=self.policy.containers
        )
        load_location = self.masters.resolve_location(
            draft.load_location, kind="LOADING", allow_create=self.policy.locations
        )
        unload_location = self.masters.resolve_location(
            draft.unload_location, kind="UNLOADING", allow_create=self.policy.locations
        )

        first_kg = _as_kg(draft.first_weight)
        second_kg = _as_kg(draft.second_weight)
        net_kg = _net(first_kg, second_kg)

        if existing is not None:
            ticket = self._complete(
                existing,
                second_kg=second_kg,
                second_weight_at=second_weight_at or now,
                net_kg=net_kg,
                status=status,
                now=now,
            )
        else:
            ticket = Ticket(
                ticket_number=self.tickets.allocate_number(
                    self.number_format, on=now.date(), now=now
                ),
                ticket_type=draft.ticket_type.value,
                status=status.value,
                vehicle_id=vehicle.id,
                party_id=party.id if party else None,
                product_id=product.id if product else None,
                material_id=material.id if material else None,
                container_id=container.id if container else None,
                load_location_id=load_location.id if load_location else None,
                unload_location_id=unload_location.id if unload_location else None,
                movement=draft.movement.value if draft.movement else None,
                load_unload=draft.load_unload.value if draft.load_unload else None,
                transporter=draft.transporter or None,
                driver_name=draft.driver_name or None,
                driver_licence=draft.driver_licence or None,
                first_weight_kg=first_kg,
                first_weight_at=first_weight_at or now,
                second_weight_kg=second_kg,
                second_weight_at=second_weight_at if second_kg is not None else None,
                stored_tare_used=stored_tare_kg is not None,
                stored_tare_kg=stored_tare_kg,
                stored_tare_captured_at=stored_tare_captured_at,
                net_weight_kg=net_kg,
                rate_per_tonne=_as_money(draft.rate_per_tonne),
                weighment_charge=weighment_charge,
                gst_amount=gst_amount,
                total_payable=total_payable,
                payment_mode=(draft.payment_mode or PaymentMode.CASH).value,
                operator_id=_require_user(session),
                manual_weight=manual_weight,
                manual_weight_reason=manual_weight_reason,
                unstable_capture=unstable_capture,
                simulated=simulated,
                remarks=draft.remarks or None,
                created_at=now,
                updated_at=now,
            )
            self.tickets.add(ticket)

        self.audit.record(
            session,
            AuditEvent.TICKET_COMPLETED
            if status is TicketStatus.COMPLETED
            else AuditEvent.TICKET_CREATED,
            f"Ticket {ticket.ticket_number} {status.value.lower()} for {vehicle.number}",
            entity_type="ticket",
            entity_id=ticket.ticket_number,
            new_value={
                "status": status.value,
                "net_weight_kg": net_kg,
                "total_payable": total_payable,
            },
        )

        # FR-515: an override is only attributable if it is recorded as one,
        # separately from the ticket it applied to.
        if manual_weight:
            self.audit.record(
                session,
                AuditEvent.MANUAL_WEIGHT,
                f"Weight entered by hand on ticket {ticket.ticket_number}",
                entity_type="ticket",
                entity_id=ticket.ticket_number,
                reason=manual_weight_reason,
            )
        if unstable_capture:
            self.audit.record(
                session,
                AuditEvent.UNSTABLE_CAPTURE,
                f"Weight captured while unstable on ticket {ticket.ticket_number}",
                entity_type="ticket",
                entity_id=ticket.ticket_number,
                reason="Operator overrode the stability gate",
            )
        return ticket

    def _complete(
        self,
        ticket: Ticket,
        *,
        second_kg: int | None,
        second_weight_at: datetime,
        net_kg: int | None,
        status: TicketStatus,
        now: datetime,
    ) -> Ticket:
        """The second visit, written onto the row the first visit created."""
        if ticket.status != TicketStatus.PENDING.value:
            raise SaveRefused(
                f"Ticket {ticket.ticket_number} is {ticket.status.lower()}, not open. "
                "Only an open ticket can take a second weight."
            )
        ticket.second_weight_kg = second_kg
        ticket.second_weight_at = second_weight_at
        ticket.net_weight_kg = net_kg
        ticket.status = status.value
        ticket.updated_at = now
        return ticket

    # ---------------------------------------------------------- cancelling

    def cancel(self, session: Session, ticket: Ticket, *, reason: str) -> Ticket:
        """Cancel a COMPLETED ticket -- FR-1200 to FR-1204.

        Never a delete. The number is not reused, the ticket stays visible
        and clearly marked, and it drops out of every total. The predecessor
        offered "delete bill by number" from a menu nobody's role was checked
        against.
        """
        session.require(Capability.CANCEL_TICKET)
        if not reason.strip():
            raise SaveRefused("A cancellation reason is required (FR-1201)")
        if ticket.status == TicketStatus.CANCELLED.value:
            raise SaveRefused(f"Ticket {ticket.ticket_number} is already cancelled")
        if ticket.status != TicketStatus.COMPLETED.value:
            raise SaveRefused(
                f"Ticket {ticket.ticket_number} is {ticket.status.lower()}. "
                "An open ticket is voided, not cancelled."
            )

        now = self.clock()
        ticket.status = TicketStatus.CANCELLED.value
        ticket.cancellation_reason = reason.strip()
        ticket.cancelled_at = now
        ticket.cancelled_by_id = _require_user(session)
        ticket.updated_at = now

        self.audit.record(
            session,
            AuditEvent.TICKET_CANCELLED,
            f"Cancelled ticket {ticket.ticket_number}",
            entity_type="ticket",
            entity_id=ticket.ticket_number,
            old_value={"status": TicketStatus.COMPLETED.value},
            new_value={"status": TicketStatus.CANCELLED.value},
            reason=reason,
        )
        return ticket

    def void(self, session: Session, ticket: Ticket, *, reason: str) -> Ticket:
        """Void a PENDING ticket whose vehicle never came back -- FR-1208."""
        session.require(Capability.VOID_PENDING_TICKET)
        if not reason.strip():
            raise SaveRefused("A reason is required to void an open ticket (FR-1208)")
        if ticket.status != TicketStatus.PENDING.value:
            raise SaveRefused(
                f"Ticket {ticket.ticket_number} is {ticket.status.lower()}, not open."
            )

        now = self.clock()
        ticket.status = TicketStatus.VOIDED.value
        ticket.cancellation_reason = reason.strip()
        ticket.cancelled_at = now
        ticket.cancelled_by_id = _require_user(session)
        ticket.updated_at = now

        self.audit.record(
            session,
            AuditEvent.TICKET_VOIDED,
            f"Voided open ticket {ticket.ticket_number}",
            entity_type="ticket",
            entity_id=ticket.ticket_number,
            old_value={"status": TicketStatus.PENDING.value},
            new_value={"status": TicketStatus.VOIDED.value},
            reason=reason,
        )
        return ticket

    # ----------------------------------------------------------- reprint

    def record_reprint(self, session: Session, ticket: Ticket) -> int:
        """FR-811: every reprint is counted and audited.

        The predecessor reprinted silently and without limit, so a slip could
        be produced any number of times with nothing to distinguish the
        copies from the original.
        """
        session.require(Capability.REPRINT_TICKET)
        count = self.tickets.record_reprint(ticket, now=self.clock())
        self.audit.record(
            session,
            AuditEvent.TICKET_REPRINTED,
            f"Reprinted ticket {ticket.ticket_number} (copy {count})",
            entity_type="ticket",
            entity_id=ticket.ticket_number,
        )
        return count

    # ----------------------------------------------------------- helpers

    def open_ticket_for(self, vehicle_number: str) -> Ticket | None:
        """BR-400: a vehicle with an open ticket completes it, not a new one."""
        vehicle = self.masters.find_vehicle(vehicle_number)
        return None if vehicle is None else self.tickets.open_for_vehicle(vehicle.id)

    def open_tickets_for(self, vehicle_number: str) -> list[PendingTicket]:
        """Every open ticket for this vehicle, as the chooser shows them.

        BR-410 requires ticket number, party, material, first weight, capture
        time and **age**. The predecessor's chooser omitted material and age,
        so an operator deciding between two tickets for the same truck had
        little to go on -- and picking the wrong one puts the second load's
        weight on the first load's ticket.
        """
        vehicle = self.masters.find_vehicle(vehicle_number)
        if vehicle is None:
            return []
        return [
            self.describe_pending(ticket)
            for ticket in self.tickets.all_open_for_vehicle(vehicle.id)
        ]

    def open_ticket_for_number(self, ticket_number: str) -> Ticket | None:
        """The stored row behind a chosen `PendingTicket`.

        The chooser works in view models so it never holds an ORM object
        across a dialog; the save needs the row itself, and looks it up by
        the one thing that is unique and immutable.
        """
        return self.tickets.find_by_number(ticket_number)

    def describe_pending(self, ticket: Ticket) -> PendingTicket:
        """A stored ticket as the form and the chooser need it -- FR-400.

        Every field the first visit captured, resolved back through the
        masters. The predecessor restored the first weight, the party and the
        bill number, silently discarding the material, product and container
        the operator had entered -- so a completed ticket could disagree with
        the pending slip the driver was already holding.
        """
        return PendingTicket(
            ticket_number=ticket.ticket_number,
            vehicle_number=ticket.vehicle.number if ticket.vehicle else "",
            first_weight_kg=ticket.first_weight_kg or 0,
            first_weight_at=ticket.first_weight_at or ticket.created_at,
            party_name=ticket.party.name if ticket.party else "",
            product=ticket.product.name if ticket.product else "",
            material=ticket.material.name if ticket.material else "",
            container_no=ticket.container.code if ticket.container else "",
            load_location=ticket.load_location.name if ticket.load_location else "",
            unload_location=ticket.unload_location.name if ticket.unload_location else "",
            transporter=ticket.transporter or "",
            driver_name=ticket.driver_name or "",
            movement=Movement(ticket.movement) if ticket.movement else None,
            load_unload=LoadUnload(ticket.load_unload) if ticket.load_unload else None,
            payment_mode=PaymentMode(ticket.payment_mode) if ticket.payment_mode else None,
            rate_per_tonne=ticket.rate_per_tonne,
            weighment_charge=ticket.weighment_charge,
            remarks=ticket.remarks or "",
        )

    def last_number(self, *, on: date | None = None) -> int:
        return self.tickets.last_allocated(self.number_format, on=on or self.clock().date())


def _require_user(session: Session) -> int:
    """Every ticket records its operator -- FR-1405.

    A session with no persisted user cannot save: the alternative is a ticket
    attributed to nobody, which is the predecessor's shared-login problem by
    another route.
    """
    if session.user_id is None:
        raise SaveRefused("Your session is not linked to a user account; sign in again.")
    return session.user_id


def _as_kg(value: object) -> int | None:
    """Operator input to whole kilograms, or None."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return int(Decimal(str(value).strip()))


def _as_money(value: object) -> Decimal | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return Decimal(str(value).strip())


def _net(first: int | None, second: int | None) -> int | None:
    """BR-412: the absolute difference, so order of arrival cannot matter."""
    if first is None or second is None:
        return None
    return net_from_two_weights(first, second)
