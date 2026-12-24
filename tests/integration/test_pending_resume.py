"""Resuming a pending ticket -- FR-400, BR-409, BR-410, acceptance A2 and A3.

FR-400 exists because of a specific predecessor defect: on the second visit
it restored the first weight, the party and the bill number, and silently
dropped the material, product, container and locations the operator had
entered on the first visit. The driver was already holding a pending slip
showing those values; the completed ticket disagreed with it.

So the test that matters is not "resume works" but **"every field comes
back"** -- asserted field by field, because a restore that drops one is
exactly the bug, and a round-trip assertion that checks three fields would
pass on the predecessor too.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from technowb.app_context import AppContext, open_context
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import TicketDraft
from technowb.services.auth import Session
from technowb.services.ticket_service import TicketService
from technowb.services.weighment_service import WeighmentService

NOW = datetime(2026, 6, 1, 9, 0)


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password="owner-pass-1")
        yield ctx


@pytest.fixture
def session(context: AppContext) -> Session:
    signed_in = context.sign_in("owner", "owner-pass-1")
    for key in (
        "masters.auto_create_vehicle",
        "masters.auto_create_party",
        "masters.auto_create_material",
    ):
        context.settings.set(signed_in, key, True)
    context.commit()
    return signed_in


@pytest.fixture
def service(context: AppContext, session: Session) -> TicketService:
    """Built after `session`, which sets the masters policy.

    `ticket_service()` reads the settings when it is constructed, so a
    service built first would carry the defaults -- and auto-create off
    means the first save fails on the party.
    """
    return context.ticket_service()


def _full_draft(**overrides: object) -> TicketDraft:
    """A first visit with every field an operator can fill."""
    draft = TicketDraft(
        ticket_type=TicketType.TWO_VISIT,
        vehicle_number="TN38AB1234",
        party="Sri Venkateswara Traders",
        product="M Sand",
        material="River Sand",
        container_no="CNT-7781",
        load_location="Korattur Yard",
        unload_location="Ambattur Site 3",
        transporter="ABC Logistics",
        driver_name="Murugan",
        movement=Movement.SALES,
        load_unload=LoadUnload.LOAD,
        first_weight=32500,
        rate_per_tonne="1234.50",
        weighment_charge="150.00",
        payment_mode=PaymentMode.CASH,
        remarks="Gate pass 4471",
    )
    for key, value in overrides.items():
        setattr(draft, key, value)
    return draft


def _save_first_visit(
    context: AppContext, service: TicketService, session: Session, **overrides: object
) -> str:
    ticket = service.save(
        session,
        _full_draft(**overrides),
        status=TicketStatus.PENDING,
        weighment_charge=Decimal("150.00"),
        total_payable=Decimal("150.00"),
    )
    context.commit()
    return ticket.ticket_number


# ------------------------------------------------------------------ A2


class TestEveryFieldComesBack:
    def test_the_full_ticket_is_restored(
        self, context: AppContext, service: TicketService, session: Session
    ) -> None:
        """Acceptance A2, field by field.

        The predecessor restored three of these. A test that checked three
        would have passed on the predecessor.
        """
        _save_first_visit(context, service, session)
        (pending,) = service.open_tickets_for("TN38AB1234")

        assert pending.vehicle_number == "TN38AB1234"
        assert pending.first_weight_kg == 32500
        assert pending.party_name == "Sri Venkateswara Traders"
        assert pending.product == "M Sand"
        assert pending.material == "River Sand"
        assert pending.container_no == "CNT-7781"
        assert pending.load_location == "Korattur Yard"
        assert pending.unload_location == "Ambattur Site 3"
        assert pending.transporter == "ABC Logistics"
        assert pending.driver_name == "Murugan"
        assert pending.movement is Movement.SALES
        assert pending.load_unload is LoadUnload.LOAD
        assert pending.payment_mode is PaymentMode.CASH
        assert pending.rate_per_tonne == Decimal("1234.50")
        assert pending.weighment_charge == Decimal("150.00")
        assert pending.remarks == "Gate pass 4471"

    def test_the_restored_ticket_reaches_the_draft(
        self, context: AppContext, service: TicketService, session: Session
    ) -> None:
        """What the form is populated from. A `PendingTicket` that carries
        the fields but a `load_pending` that drops them is the same bug one
        layer further down -- which is what it did."""
        _save_first_visit(context, service, session)
        (pending,) = service.open_tickets_for("TN38AB1234")

        weighment = WeighmentService()
        weighment.load_pending(pending)
        draft = weighment.draft

        assert draft.ticket_type is TicketType.TWO_VISIT
        assert draft.first_weight == 32500
        assert draft.second_weight is None
        assert draft.vehicle_number == "TN38AB1234"
        assert draft.party == "Sri Venkateswara Traders"
        assert draft.product == "M Sand"
        assert draft.material == "River Sand"
        assert draft.container_no == "CNT-7781"
        assert draft.load_location == "Korattur Yard"
        assert draft.unload_location == "Ambattur Site 3"
        assert draft.transporter == "ABC Logistics"
        assert draft.driver_name == "Murugan"
        assert draft.movement is Movement.SALES
        assert draft.load_unload is LoadUnload.LOAD
        assert draft.payment_mode is PaymentMode.CASH
        assert draft.remarks == "Gate pass 4471"

    def test_resuming_marks_the_service_as_completing(
        self, context: AppContext, service: TicketService, session: Session
    ) -> None:
        """Rule 6 keys off this: a first visit needs no second weight, the
        return visit does."""
        _save_first_visit(context, service, session)
        (pending,) = service.open_tickets_for("TN38AB1234")

        weighment = WeighmentService()
        assert weighment.validate().can_save is False, "a blank draft saves nothing"
        weighment.load_pending(pending)
        assert weighment.pending_ticket_number == pending.ticket_number
        assert weighment.validate().can_save is False, "the second weight is now due"

        weighment.draft.second_weight = 12000
        assert weighment.validate().can_save is True

    def test_a_vehicle_with_no_open_ticket_offers_nothing(self, service: TicketService) -> None:
        assert service.open_tickets_for("TN99ZZ9999") == []


# ------------------------------------------------------------------ A3


class TestMoreThanOneOpenTicket:
    def test_both_are_listed_oldest_first(
        self, context: AppContext, service: TicketService, session: Session
    ) -> None:
        """BR-409: a tipper that brings a second load before weighing out
        the first. Permitted, and the operator must be able to choose."""
        first = _save_first_visit(context, service, session, material="River Sand")
        second = _save_first_visit(context, service, session, material="Blue Metal")

        pending = service.open_tickets_for("TN38AB1234")
        assert [p.ticket_number for p in pending] == [first, second]
        assert [p.material for p in pending] == ["River Sand", "Blue Metal"]

    def test_each_carries_what_the_chooser_shows(
        self, context: AppContext, service: TicketService, session: Session
    ) -> None:
        """BR-410 names the columns: ticket number, party, material, first
        weight, captured time and age. The predecessor's chooser omitted
        material and age -- the two that actually tell two tickets for the
        same truck apart."""
        _save_first_visit(context, service, session)
        (pending,) = service.open_tickets_for("TN38AB1234")

        assert pending.ticket_number
        assert pending.party_name
        assert pending.material
        assert pending.first_weight_kg
        assert pending.first_weight_at is not None
        assert pending.age(datetime.now()) is not None

    def test_choosing_the_second_completes_the_second(
        self, context: AppContext, service: TicketService, session: Session
    ) -> None:
        """Picking wrong puts the second load's weight on the first load's
        ticket, so this asserts the right row changed and the other did not."""
        first = _save_first_visit(context, service, session, material="River Sand")
        second = _save_first_visit(context, service, session, material="Blue Metal")

        chosen = service.open_ticket_for_number(second)
        assert chosen is not None

        weighment = WeighmentService()
        weighment.load_pending(service.describe_pending(chosen))
        weighment.draft.second_weight = 12000
        service.save(
            session,
            weighment.draft,
            status=TicketStatus.COMPLETED,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
            existing=chosen,
        )
        context.commit()

        completed = service.open_ticket_for_number(second)
        untouched = service.open_ticket_for_number(first)
        assert completed is not None and untouched is not None
        assert completed.status == TicketStatus.COMPLETED.value
        assert completed.net_weight_kg == 20500
        assert untouched.status == TicketStatus.PENDING.value, "the other load is still open"
        assert untouched.second_weight_kg is None


# -------------------------------------------------------------- ageing


class TestAge:
    def test_age_is_measured_from_the_first_weight(self) -> None:
        from technowb.services.weighment_service import PendingTicket

        pending = PendingTicket(
            ticket_number="TSW/26-27/000001",
            vehicle_number="TN38AB1234",
            first_weight_kg=32500,
            first_weight_at=NOW,
        )
        assert pending.age(NOW + timedelta(hours=5)) == timedelta(hours=5)

    def test_age_is_unknown_without_a_capture_time(self) -> None:
        from technowb.services.weighment_service import PendingTicket

        pending = PendingTicket(
            ticket_number="TSW/26-27/000001",
            vehicle_number="TN38AB1234",
            first_weight_kg=32500,
        )
        assert pending.age(NOW) is None

    @pytest.mark.parametrize(
        ("age", "expected"),
        [
            (None, "unknown"),
            (timedelta(minutes=7), "7m"),
            (timedelta(hours=3, minutes=24), "3h 24m"),
            (timedelta(days=1, hours=3), "1d 3h"),
            (timedelta(days=9, hours=23, minutes=59), "9d 23h"),
            (timedelta(seconds=-30), "just now"),
        ],
    )
    def test_age_reads_like_an_answer_not_a_duration(
        self, age: timedelta | None, expected: str
    ) -> None:
        """`1 day, 3:24:17.482` is a duration. `1d 3h` answers "how long has
        that truck been here". The negative case is a clock change or a
        restored database, and saying "-1d" would read as a bug."""
        from technowb.ui.pending_dialog import describe_age

        assert describe_age(age) == expected
