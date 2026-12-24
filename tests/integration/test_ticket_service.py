"""Saving, completing, cancelling and voiding a weighment -- FR-1605.

This is the first test of the product doing the thing it exists to do: take
a weighment and produce a ticket. Everything before it tested a layer.

The assertion that matters most is the transactional one. The predecessor
saved a ticket by writing an Excel file, then a PDF, then a JSON index entry,
with no transaction over any of it -- so a failure part-way left a ticket
that existed in one place and not the others, and its reports could not see
tickets whose PDF had failed (D6).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.masters_repository import MasterNotFoundError, MastersRepository
from technowb.adapters.db.models import AuditLog, Party, Ticket, User, Vehicle
from technowb.adapters.db.repositories import SqlAuditSink
from technowb.adapters.db.ticket_repository import TicketRepository
from technowb.core.numbering import TicketNumberFormat
from technowb.core.permissions import Role
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import TicketDraft
from technowb.services.audit import AuditTrail
from technowb.services.auth import Session, hash_password
from technowb.services.ticket_service import MasterPolicy, SaveRefused, TicketService

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
NOW = datetime(2026, 6, 1, 9, 0)
FORMAT = TicketNumberFormat(site_prefix="TSW")


@pytest.fixture
def db(tmp_path: Path) -> Iterator[DbSession]:
    database_path = tmp_path / "service.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path}")
    command.upgrade(config, "head")
    engine = create_database_engine(database_path)
    session = create_session_factory(engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _user(db: DbSession, username: str, role: Role) -> Session:
    user = User(
        username=username,
        full_name=username.title(),
        role=role.value,
        password_hash=hash_password("a-password-1"),
        active=True,
        must_change_password=False,
        failed_attempts=0,
        created_at=NOW,
    )
    db.add(user)
    db.flush()
    return Session(
        username=user.username,
        full_name=user.full_name,
        role=role,
        signed_in_at=NOW,
        user_id=user.id,
    )


@pytest.fixture
def operator(db: DbSession) -> Session:
    return _user(db, "ravi", Role.OPERATOR)


@pytest.fixture
def supervisor(db: DbSession) -> Session:
    return _user(db, "meena", Role.SUPERVISOR)


@pytest.fixture
def service(db: DbSession) -> TicketService:
    return TicketService(
        tickets=TicketRepository(db),
        masters=MastersRepository(db),
        audit=AuditTrail(sink=SqlAuditSink(db), clock=lambda: NOW),
        clock=lambda: NOW,
        number_format=FORMAT,
        # Everything on, so the tests exercise the save rather than the
        # policy; the policy has its own tests below.
        policy=MasterPolicy(
            vehicles=True, parties=True, materials=True, products=True, containers=True
        ),
    )


def _draft(**overrides: object) -> TicketDraft:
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
        payment_mode=PaymentMode.CASH,
    )
    for key, value in overrides.items():
        setattr(draft, key, value)
    return draft


# --------------------------------------------------------- the first save


class TestSavingAFirstWeight:
    def test_a_pending_ticket_is_written(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        ticket = service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()

        stored = db.scalars(select(Ticket)).one()
        assert stored.ticket_number == "TSW/26-27/000001"
        assert stored.status == TicketStatus.PENDING.value
        assert stored.first_weight_kg == 32500
        assert stored.second_weight_kg is None
        assert stored.net_weight_kg is None
        assert ticket.id == stored.id

    def test_every_descriptive_field_is_stored(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """D2: the predecessor saved, printed and reported on seven fields it
        had no input control for. All of them are captured now, so all of
        them have to survive the save."""
        service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()

        stored = db.scalars(select(Ticket)).one()
        assert stored.movement == Movement.SALES.value
        assert stored.load_unload == LoadUnload.LOAD.value
        assert stored.transporter == "ABC Logistics"
        assert stored.driver_name == "Murugan"
        assert stored.container_id is not None
        assert stored.load_location_id is not None
        assert stored.unload_location_id is not None
        assert stored.load_location_id != stored.unload_location_id

    def test_the_operator_is_recorded(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """FR-1405. The predecessor's shared CUSTOMER login meant every
        ticket was attributed to the same nobody."""
        service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        stored = db.scalars(select(Ticket)).one()
        assert stored.operator_id == operator.user_id

    def test_a_session_without_a_user_cannot_save(
        self, db: DbSession, service: TicketService
    ) -> None:
        """Otherwise the ticket is attributed to nobody, which is the shared
        login problem arriving by another route."""
        anonymous = Session(
            username="ghost", full_name="Ghost", role=Role.OPERATOR, signed_in_at=NOW
        )
        with pytest.raises(SaveRefused, match="not linked to a user"):
            service.save(
                anonymous,
                _draft(),
                status=TicketStatus.PENDING,
                weighment_charge=Decimal("150.00"),
                total_payable=Decimal("150.00"),
            )

    def test_a_viewer_cannot_weigh(self, db: DbSession, service: TicketService) -> None:
        """§3.2: a Viewer is the accountant, not a junior Operator."""
        viewer = _user(db, "accounts", Role.VIEWER)
        with pytest.raises(PermissionError):
            service.save(
                viewer,
                _draft(),
                status=TicketStatus.PENDING,
                weighment_charge=Decimal("150.00"),
                total_payable=Decimal("150.00"),
            )

    def test_the_masters_are_created_and_linked(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """FR-900: a first-class party is what makes a party summary possible.
        The predecessor kept a bare string on the ticket."""
        service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        stored = db.scalars(select(Ticket)).one()
        party = db.get(Party, stored.party_id)
        assert party is not None
        assert party.name == "Sri Venkateswara Traders"

    def test_saving_is_audited(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        entry = db.scalar(select(AuditLog).where(AuditLog.event_type == "TICKET_CREATED"))
        assert entry is not None
        assert entry.entity_id == "TSW/26-27/000001"
        assert entry.user_name == "Ravi"


# ----------------------------------------------------- FR-1605, one unit


class TestTheSaveIsOneTransaction:
    def test_a_rollback_leaves_no_ticket_and_no_audit_entry(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """D6: the predecessor's ticket could exist in one store and not the
        others, because nothing spanned them."""
        service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.rollback()
        assert db.scalars(select(Ticket)).all() == []
        assert (
            db.scalars(select(AuditLog).where(AuditLog.event_type == "TICKET_CREATED")).all() == []
        )

    def test_a_refused_master_leaves_nothing_behind(self, db: DbSession, operator: Session) -> None:
        """A save that fails on policy must not leave the vehicle it had
        already created, or the next attempt starts from a half-built state."""
        strict = TicketService(
            tickets=TicketRepository(db),
            masters=MastersRepository(db),
            audit=AuditTrail(sink=SqlAuditSink(db), clock=lambda: NOW),
            clock=lambda: NOW,
            number_format=FORMAT,
            policy=MasterPolicy(vehicles=True, parties=False),
        )
        with pytest.raises(MasterNotFoundError):
            strict.save(
                operator,
                _draft(),
                status=TicketStatus.PENDING,
                weighment_charge=Decimal("150.00"),
                total_payable=Decimal("150.00"),
            )
        db.rollback()
        assert db.scalars(select(Vehicle)).all() == []
        assert db.scalars(select(Ticket)).all() == []


# ----------------------------------------------------- the second visit


class TestCompletingATicket:
    def test_the_second_weight_completes_the_same_row(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """FR-702: one row per physical ticket.

        The predecessor wrote a row per save, so a completed two-visit
        weighment produced two rows sharing a bill number -- which is why its
        reprint needed a popup asking which one the operator meant.
        """
        first = service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()

        service.save(
            operator,
            _draft(first_weight=32500, second_weight=12000),
            status=TicketStatus.COMPLETED,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
            existing=first,
        )
        db.commit()

        rows = db.scalars(select(Ticket)).all()
        assert len(rows) == 1, "a completed two-visit weighment is ONE ticket"
        assert rows[0].status == TicketStatus.COMPLETED.value
        assert rows[0].net_weight_kg == 20500
        assert rows[0].ticket_number == "TSW/26-27/000001"

    def test_the_net_is_an_absolute_difference(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """BR-412: whichever visit was heavier, the net is positive. A truck
        that arrives empty and leaves loaded is the normal case at a quarry."""
        first = service.save(
            operator,
            _draft(first_weight=12000),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        service.save(
            operator,
            _draft(first_weight=12000, second_weight=32500),
            status=TicketStatus.COMPLETED,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
            existing=first,
        )
        db.commit()
        assert db.scalars(select(Ticket)).one().net_weight_kg == 20500

    def test_an_already_completed_ticket_is_refused(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        done = service.save(
            operator,
            _draft(second_weight=12000),
            status=TicketStatus.COMPLETED,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        with pytest.raises(SaveRefused, match="not open"):
            service.save(
                operator,
                _draft(second_weight=11000),
                status=TicketStatus.COMPLETED,
                weighment_charge=Decimal("150.00"),
                total_payable=Decimal("150.00"),
                existing=done,
            )

    def test_the_open_ticket_is_found_by_vehicle(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """BR-400, and the reason the vehicle lookup must normalise: the
        operator will not type the number the same way twice."""
        service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        found = service.open_ticket_for("tn 38 ab 1234")
        assert found is not None
        assert found.ticket_number == "TSW/26-27/000001"


# ------------------------------------------------- cancelling and voiding


class TestCancellation:
    def _completed(self, service: TicketService, operator: Session) -> Ticket:
        return service.save(
            operator,
            _draft(second_weight=12000),
            status=TicketStatus.COMPLETED,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )

    def test_an_operator_cannot_cancel(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """FR-1200. The predecessor let anyone delete a bill by number."""
        ticket = self._completed(service, operator)
        db.commit()
        with pytest.raises(PermissionError):
            service.cancel(operator, ticket, reason="wrong party")

    def test_a_supervisor_cancels_with_a_reason(
        self, db: DbSession, service: TicketService, operator: Session, supervisor: Session
    ) -> None:
        ticket = self._completed(service, operator)
        db.commit()
        service.cancel(supervisor, ticket, reason="Wrong party selected")
        db.commit()

        stored = db.scalars(select(Ticket)).one()
        assert stored.status == TicketStatus.CANCELLED.value
        assert stored.cancellation_reason == "Wrong party selected"
        assert stored.cancelled_by_id == supervisor.user_id
        assert stored.cancelled_at == NOW

    def test_the_ticket_is_kept_not_deleted(
        self, db: DbSession, service: TicketService, operator: Session, supervisor: Session
    ) -> None:
        """BR-1200, FR-1202, FR-1204: it stays visible, keeps its number, and
        the number is never reused."""
        ticket = self._completed(service, operator)
        db.commit()
        number = ticket.ticket_number
        service.cancel(supervisor, ticket, reason="Duplicate ticket")
        db.commit()

        assert db.scalars(select(Ticket)).one().ticket_number == number
        assert service.last_number() == 1, "the number stays consumed"

    def test_a_blank_reason_is_refused(
        self, db: DbSession, service: TicketService, operator: Session, supervisor: Session
    ) -> None:
        """FR-1201. "Cancelled -- reason: (blank)" is not a reason."""
        ticket = self._completed(service, operator)
        db.commit()
        with pytest.raises(SaveRefused, match="reason is required"):
            service.cancel(supervisor, ticket, reason="   ")
        assert db.scalars(select(Ticket)).one().status == TicketStatus.COMPLETED.value

    def test_cancelling_twice_is_refused(
        self, db: DbSession, service: TicketService, operator: Session, supervisor: Session
    ) -> None:
        ticket = self._completed(service, operator)
        db.commit()
        service.cancel(supervisor, ticket, reason="Wrong party")
        db.commit()
        with pytest.raises(SaveRefused, match="already cancelled"):
            service.cancel(supervisor, ticket, reason="Wrong party again")

    def test_an_open_ticket_is_voided_not_cancelled(
        self, db: DbSession, service: TicketService, operator: Session, supervisor: Session
    ) -> None:
        pending = service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        with pytest.raises(SaveRefused, match="voided, not cancelled"):
            service.cancel(supervisor, pending, reason="Never came back")

    def test_voiding_an_open_ticket(
        self, db: DbSession, service: TicketService, operator: Session, supervisor: Session
    ) -> None:
        """FR-1208: the truck never came back."""
        pending = service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        service.void(supervisor, pending, reason="Vehicle left the site")
        db.commit()

        stored = db.scalars(select(Ticket)).one()
        assert stored.status == TicketStatus.VOIDED.value
        assert stored.cancellation_reason == "Vehicle left the site"

    def test_cancellation_is_audited_with_the_reason(
        self, db: DbSession, service: TicketService, operator: Session, supervisor: Session
    ) -> None:
        ticket = self._completed(service, operator)
        db.commit()
        service.cancel(supervisor, ticket, reason="Weight error")
        db.commit()

        entry = db.scalar(select(AuditLog).where(AuditLog.event_type == "TICKET_CANCELLED"))
        assert entry is not None
        assert entry.reason == "Weight error"
        assert entry.user_name == "Meena"
        assert entry.user_role == "SUPERVISOR"


# ------------------------------------------------------------- overrides


class TestOverridesAreAudited:
    def test_a_manual_weight_is_recorded_separately(
        self, db: DbSession, service: TicketService, supervisor: Session
    ) -> None:
        """FR-515: an override is only attributable if it is recorded as one,
        separately from the ticket it applied to."""
        service.save(
            supervisor,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
            manual_weight=True,
            manual_weight_reason="Indicator cable replaced mid-shift",
        )
        db.commit()

        stored = db.scalars(select(Ticket)).one()
        assert stored.manual_weight is True
        entry = db.scalar(select(AuditLog).where(AuditLog.event_type == "MANUAL_WEIGHT"))
        assert entry is not None
        assert entry.reason == "Indicator cable replaced mid-shift"

    def test_an_unstable_capture_is_recorded(
        self, db: DbSession, service: TicketService, supervisor: Session
    ) -> None:
        service.save(
            supervisor,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
            unstable_capture=True,
        )
        db.commit()
        assert (
            db.scalar(select(AuditLog).where(AuditLog.event_type == "UNSTABLE_CAPTURE")) is not None
        )

    def test_a_simulated_weighment_is_flagged_on_the_ticket(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """FR-528: a demo ticket must never be mistaken for a real one."""
        service.save(
            operator,
            _draft(),
            status=TicketStatus.PENDING,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
            simulated=True,
        )
        db.commit()
        assert db.scalars(select(Ticket)).one().simulated is True


class TestReprints:
    def test_reprints_are_counted_and_audited(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        """FR-811: the predecessor reprinted silently and without limit."""
        ticket = service.save(
            operator,
            _draft(second_weight=12000),
            status=TicketStatus.COMPLETED,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        assert service.record_reprint(operator, ticket) == 1
        assert service.record_reprint(operator, ticket) == 2
        db.commit()

        entries = db.scalars(
            select(AuditLog).where(AuditLog.event_type == "TICKET_REPRINTED")
        ).all()
        assert len(entries) == 2

    def test_a_viewer_cannot_reprint(
        self, db: DbSession, service: TicketService, operator: Session
    ) -> None:
        ticket = service.save(
            operator,
            _draft(second_weight=12000),
            status=TicketStatus.COMPLETED,
            weighment_charge=Decimal("150.00"),
            total_payable=Decimal("150.00"),
        )
        db.commit()
        viewer = _user(db, "accounts", Role.VIEWER)
        with pytest.raises(PermissionError):
            service.record_reprint(viewer, ticket)
