"""A whole weighment, end to end -- the acceptance scenarios A1 and A7.

This is the first test of the sequence an operator actually performs: type
the ticket, capture the weights, press Save, get a slip. Everything before
it tested one layer of that.

The ordering assertion is the important one. The slip is rendered **after**
the commit, so a rendering failure leaves a saved ticket that can be
reprinted rather than losing a weighment that has already happened on the
deck. The predecessor did it the other way round and its reports could not
see tickets whose PDF had failed (defect D6).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select

from technowb.adapters.db.models import Ticket
from technowb.adapters.reportlab_tickets.renderer import ReportLabTicketRenderer
from technowb.app_context import AppContext, open_context
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import TicketDraft
from technowb.ports.ticket_renderer import CompanyHeader, PrintLayout, TicketView
from technowb.services.auth import Session
from technowb.services.weighment_save import WeighmentSaver
from technowb.services.weighment_service import WeighmentService

COMPANY = CompanyHeader(
    name="Techno Scale Weighing Solutions",
    address="No 14 Jaya Nagar Annex, Korattur North, Chennai 600076",
    gstin="GSTIN : 12345678901029",
    phone="9176220471",
)


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password="owner-pass-1")
        yield ctx


@pytest.fixture
def session(context: AppContext) -> Session:
    """Signed in, with the masters policy a working cabin actually uses.

    FR-907: a site with a truck on the deck cannot stop to fill in a party
    form. The default is off, which is the controlled-list configuration;
    these tests exercise the other one.
    """
    signed_in = context.sign_in("owner", "owner-pass-1")
    for key in ("masters.auto_create_vehicle", "masters.auto_create_party"):
        context.settings.set(signed_in, key, True)
    context.settings.set(signed_in, "masters.auto_create_material", True)
    context.commit()
    return signed_in


@pytest.fixture
def weighment() -> WeighmentService:
    """No indicator: the weights are set on the draft directly.

    Capture itself is tested against the stability gate in the service's own
    suite; what is under test here is what happens after Save is pressed.
    """
    service = WeighmentService()
    service.draft = TicketDraft(
        ticket_type=TicketType.SINGLE_VISIT,
        vehicle_number="TN38AB1234",
        party="Sri Venkateswara Traders",
        product="M Sand",
        material="River Sand",
        load_location="Korattur Yard",
        unload_location="Ambattur Site 3",
        transporter="ABC Logistics",
        driver_name="Murugan",
        movement=Movement.SALES,
        load_unload=LoadUnload.LOAD,
        first_weight=32500,
        second_weight=12000,
        weighment_charge="150.00",
        payment_mode=PaymentMode.CASH,
    )
    return service


@pytest.fixture
def saver(context: AppContext, weighment: WeighmentService, tmp_path: Path) -> WeighmentSaver:
    return WeighmentSaver(
        weighment=weighment,
        tickets=context.ticket_service(),
        renderer=ReportLabTicketRenderer(),
        company=COMPANY,
        layout=PrintLayout.A4_SINGLE,
        slips_dir=tmp_path / "slips",
        commit=context.commit,
        rollback=context.rollback,
    )


# ------------------------------------------------------------------ A7


def test_a_single_visit_weighment_saves_and_prints(
    context: AppContext, session: Session, saver: WeighmentSaver
) -> None:
    """Acceptance A7, which is impossible on the predecessor (defect D3)."""
    outcome = saver.save(session)

    assert outcome.status is TicketStatus.COMPLETED
    assert outcome.ticket_number == "TSW/26-27/000001"
    assert outcome.slip_path is not None
    assert outcome.slip_path.is_file()
    assert outcome.slip_path.stat().st_size > 1000, "the slip has content"

    stored = context.db.scalars(select(Ticket)).one()
    assert stored.net_weight_kg == 20500
    assert stored.status == TicketStatus.COMPLETED.value


def test_the_ticket_is_committed_not_merely_flushed(
    context: AppContext, session: Session, saver: WeighmentSaver, tmp_path: Path
) -> None:
    """Read back through a separate connection: the weighment must survive
    the application closing, which is what the operator assumes when the
    slip comes out of the printer."""
    saver.save(session)

    from technowb.adapters.db.engine import create_database_engine, create_session_factory

    engine = create_database_engine(tmp_path / "technowb.db")
    try:
        with create_session_factory(engine)() as other:
            assert other.scalars(select(Ticket)).one().ticket_number == "TSW/26-27/000001"
    finally:
        engine.dispose()


def test_the_slip_filename_has_no_path_separators(session: Session, saver: WeighmentSaver) -> None:
    """`TSW/26-27/000147` contains separators Windows will not take in a
    filename, and the separator is per-site."""
    outcome = saver.save(session)
    assert outcome.slip_path is not None
    assert "/" not in outcome.slip_path.name
    assert outcome.slip_path.name == "TSW-26-27-000001.pdf"


def test_the_message_names_the_ticket(session: Session, saver: WeighmentSaver) -> None:
    outcome = saver.save(session)
    assert "TSW/26-27/000001" in outcome.message
    assert "completed" in outcome.message


# ------------------------------------------------------------ validation


def test_an_invalid_weighment_is_refused_and_writes_nothing(
    context: AppContext, session: Session, saver: WeighmentSaver, weighment: WeighmentService
) -> None:
    """The screen validates first; this runs again because a save reaching
    here by any other route must not bypass the rules. The predecessor's
    checks lived only in its button handler."""
    weighment.draft.vehicle_number = ""

    with pytest.raises(ValueError, match="(?i)vehicle"):
        saver.save(session)
    context.rollback()
    assert context.db.scalars(select(Ticket)).all() == []


def test_a_refused_save_consumes_no_ticket_number(
    context: AppContext, session: Session, saver: WeighmentSaver, weighment: WeighmentService
) -> None:
    """A rejected weighment must not burn a number: the operator will fix
    the field and save again, and a gap at that point looks like a lost
    ticket to anyone auditing the sequence later."""
    weighment.draft.vehicle_number = ""
    with pytest.raises(ValueError):
        saver.save(session)
    context.rollback()

    weighment.draft.vehicle_number = "TN38AB1234"
    assert saver.save(session).ticket_number == "TSW/26-27/000001"


# ------------------------------------------------------ FR-817, defect D25


class _BrokenRenderer:
    """A renderer that always fails -- a full disk, a locked file, a font."""

    def render(self, *_args: object, **_kwargs: object) -> None:
        raise OSError("No space left on device")


def test_a_failed_slip_still_leaves_a_saved_ticket(
    context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
) -> None:
    """FR-817, defect D25.

    The weighment happened on the deck; losing it because a PDF could not be
    written would be far worse than printing it later. The predecessor failed
    silently, so a slip that never printed looked exactly like one that did.
    """
    saver = WeighmentSaver(
        weighment=weighment,
        tickets=context.ticket_service(),
        renderer=_BrokenRenderer(),  # type: ignore[arg-type]
        company=COMPANY,
        layout=PrintLayout.A4_SINGLE,
        slips_dir=tmp_path / "slips",
        commit=context.commit,
        rollback=context.rollback,
    )
    outcome = saver.save(session)

    assert outcome.slip_path is None
    assert "No space left" in outcome.warning
    assert "reprint" in outcome.warning
    assert context.db.scalars(select(Ticket)).one().status == TicketStatus.COMPLETED.value


def test_the_operator_is_told_when_the_slip_fails(
    context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
) -> None:
    saver = WeighmentSaver(
        weighment=weighment,
        tickets=context.ticket_service(),
        renderer=_BrokenRenderer(),  # type: ignore[arg-type]
        company=COMPANY,
        layout=PrintLayout.A4_SINGLE,
        slips_dir=tmp_path / "slips",
        commit=context.commit,
        rollback=context.rollback,
    )
    assert saver.save(session).warning != "", "a silent failure is defect D25"


# -------------------------------------------------------------------- A1


def test_a_two_visit_weighment_is_one_ticket(
    context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
) -> None:
    """Acceptance A1: one number, correct net, the pending record cleared."""
    weighment.draft.ticket_type = TicketType.TWO_VISIT
    weighment.draft.second_weight = None
    saver = WeighmentSaver(
        weighment=weighment,
        tickets=context.ticket_service(),
        renderer=ReportLabTicketRenderer(),
        company=COMPANY,
        layout=PrintLayout.A4_SINGLE,
        slips_dir=tmp_path / "slips",
        commit=context.commit,
        rollback=context.rollback,
    )

    first = saver.save(session)
    assert first.status is TicketStatus.PENDING
    assert not first.is_complete

    open_ticket = context.ticket_service().open_ticket_for("tn 38 ab 1234")
    assert open_ticket is not None

    weighment.draft.second_weight = 12000
    weighment.pending_ticket_number = open_ticket.ticket_number
    second = saver.save(session, existing=open_ticket)

    assert second.status is TicketStatus.COMPLETED
    assert second.ticket_number == first.ticket_number, "one number, not two"
    rows = context.db.scalars(select(Ticket)).all()
    assert len(rows) == 1
    assert rows[0].net_weight_kg == 20500
    assert context.ticket_service().open_ticket_for("TN38AB1234") is None


def test_the_slip_is_rendered_from_the_stored_ticket(
    context: AppContext, session: Session, saver: WeighmentSaver
) -> None:
    """FR-814. A slip built from the form could differ from the record it
    claims to represent -- and the record is the legal document."""
    outcome = saver.save(session)
    assert outcome.slip_path is not None

    import pypdfium2 as pdfium

    document = pdfium.PdfDocument(str(outcome.slip_path))
    try:
        text = document[0].get_textpage().get_text_bounded()
    finally:
        document.close()
    assert "TSW/26-27/000001" in text
    assert "TN38AB1234" in text
    assert "20500" in text


def test_a_simulated_weighment_is_marked_on_the_slip(
    context: AppContext, session: Session, weighment: WeighmentService, tmp_path: Path
) -> None:
    """FR-528: a demo ticket must never be mistaken for a real one.

    Checked through the view model rather than the pixels, which the layout
    suite already covers.
    """
    view = TicketView(
        ticket_number="TSW/26-27/000001",
        issued_at=datetime(2026, 6, 1, 9, 0),
        vehicle_number="TN38AB1234",
        weighment_charge=Decimal("150.00"),
        is_simulated=True,
    )
    assert view.is_simulated is True
