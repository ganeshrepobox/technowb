"""Master data and the ticket register, driven as real Qt widgets.

The business rules live in the services and are tested there. What is asserted
here is what only the dialog can answer: that a refusal reaches the operator
as words rather than a dead button, that the actions follow both the role and
the ticket's state, and that the stored tare -- which decides what a customer
is charged -- cannot be moved by somebody without the authority.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QInputDialog, QMessageBox
from pytestqt.qtbot import QtBot
from sqlalchemy import select

from technowb.adapters.db.models import Vehicle
from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Role
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import TicketDraft
from technowb.services.auth import Session
from technowb.services.masters_service import MastersService
from technowb.ui.cancel_dialog import CancelReasonDialog
from technowb.ui.masters_dialog import MastersDialog
from technowb.ui.tickets_dialog import TicketsDialog

OWNER_PASSWORD = "owner-pass-1"


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password=OWNER_PASSWORD)
        yield ctx


@pytest.fixture
def admin(context: AppContext) -> Session:
    signed_in = context.sign_in("owner", OWNER_PASSWORD)
    for key in (
        "masters.auto_create_vehicle",
        "masters.auto_create_party",
        "masters.auto_create_material",
    ):
        context.settings.set(signed_in, key, True)
    context.commit()
    return signed_in


def _role(context: AppContext, username: str, role: Role) -> Session:
    from technowb.adapters.db.models import User
    from technowb.services.auth import hash_password

    user = User(
        username=username,
        full_name=username.title(),
        role=role.value,
        password_hash=hash_password("a-password-1"),
        active=True,
        must_change_password=False,
        failed_attempts=0,
        created_at=datetime.now(),
    )
    context.db.add(user)
    context.db.flush()
    context.commit()
    return Session(
        username=user.username,
        full_name=user.full_name,
        role=role,
        signed_in_at=datetime.now(),
        user_id=user.id,
    )


def _ticket(
    context: AppContext, admin: Session, *, status: TicketStatus, second: int | None = 12000
) -> str:
    draft = TicketDraft(
        ticket_type=TicketType.TWO_VISIT,
        vehicle_number="TN38AB1234",
        party="Sri Venkateswara Traders",
        material="River Sand",
        movement=Movement.SALES,
        load_unload=LoadUnload.LOAD,
        first_weight=32500,
        second_weight=second,
        payment_mode=PaymentMode.CASH,
    )
    ticket = context.ticket_service().save(
        admin,
        draft,
        status=status,
        weighment_charge=Decimal("150.00"),
        total_payable=Decimal("150.00"),
    )
    context.commit()
    return ticket.ticket_number


# ------------------------------------------------------------- masters


class TestMastersDialog:
    def test_an_operator_cannot_open_it(self, qtbot: QtBot, context: AppContext) -> None:
        """FR-302, refused at construction rather than by hiding the menu."""
        operator = _role(context, "ravi", Role.OPERATOR)
        with pytest.raises(PermissionError):
            MastersDialog(context, operator)

    def test_it_lists_the_masters(self, qtbot: QtBot, context: AppContext, admin: Session) -> None:
        _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = MastersDialog(context, admin)
        qtbot.addWidget(dialog)
        names = {dialog.table.item(row, 0).text() for row in range(dialog.table.rowCount())}
        assert "TN38AB1234" in names

    def test_a_master_in_use_cannot_be_deleted(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """FR-901. A hard delete orphans historical tickets, which is what
        the predecessor did. The refusal says what to do instead."""
        _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = MastersDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        dialog.delete.click()

        assert "cannot be deleted" in dialog.message_text
        assert "Deactivate" in dialog.message_text
        assert context.db.scalars(select(Vehicle)).first() is not None

    def test_an_unused_master_can_be_deleted(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A typo made five seconds ago should not live forever as a
        deactivated row."""
        from technowb.adapters.db.masters_repository import MastersRepository

        MastersRepository(context.db).resolve_vehicle("TN01XX0001", allow_create=True)
        context.commit()

        dialog = MastersDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        dialog.delete.click()
        assert "Deleted" in dialog.message_text

    def test_deactivating_keeps_the_record(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-901: a party deactivated this year must still appear on last
        year's tickets and in last year's totals."""
        _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = MastersDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        dialog.toggle_active.click()

        vehicle = context.db.scalars(select(Vehicle)).first()
        assert vehicle is not None, "the row is still there"
        assert vehicle.active is False, "switched off, not removed"


class TestStoredTare:
    def test_a_supervisor_can_set_one(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """FR-904. It decides what the customer is charged, so it is
        recorded with a name and a date."""
        _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = MastersDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        monkeypatch.setattr(QInputDialog, "getInt", lambda *a, **k: (12000, True))
        dialog.set_tare.click()

        assert "12000 kg" in dialog.message_text
        vehicle = context.db.scalars(select(Vehicle)).first()
        assert vehicle is not None
        assert vehicle.stored_tare_kg == 12000
        assert vehicle.tare_captured_at is not None, "BR-403: the provenance travels with it"
        assert vehicle.tare_valid_until is not None

    def test_an_operator_cannot_move_the_tare(self, context: AppContext) -> None:
        """Checked in the service, not merely by a disabled button."""
        operator = _role(context, "ravi", Role.OPERATOR)
        service = MastersService(db=context.db, audit=context.audit, clock=datetime.now)
        vehicle = Vehicle(number="TN38AB1234", active=True)
        context.db.add(vehicle)
        context.db.flush()

        with pytest.raises(PermissionError):
            service.set_stored_tare(operator, vehicle, kilograms=12000)

    def test_an_expired_tare_is_not_offered(self, context: AppContext, admin: Session) -> None:
        """FR-905. Offering it with a warning leaves the decision to whoever
        is in a hurry, and the point of a validity date is that a tare goes
        stale without anybody noticing."""
        service = MastersService(db=context.db, audit=context.audit, clock=datetime.now)
        vehicle = Vehicle(number="TN38AB1234", active=True)
        context.db.add(vehicle)
        context.db.flush()
        service.set_stored_tare(admin, vehicle, kilograms=12000, validity_days=30)

        assert service.offer_stored_tare(vehicle, on=date.today()) is not None
        later = date.today() + timedelta(days=31)
        assert service.offer_stored_tare(vehicle, on=later) is None
        assert service.stored_tare(vehicle) is not None, "it is still recorded, just not offered"

    def test_a_tare_must_be_positive(self, context: AppContext, admin: Session) -> None:
        service = MastersService(db=context.db, audit=context.audit, clock=datetime.now)
        vehicle = Vehicle(number="TN38AB1234", active=True)
        context.db.add(vehicle)
        context.db.flush()
        with pytest.raises(ValueError, match="greater than zero"):
            service.set_stored_tare(admin, vehicle, kilograms=0)


# ------------------------------------------------------------- tickets


class TestTicketsDialog:
    def test_it_lists_recent_tickets(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        number = _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = TicketsDialog(context, admin)
        qtbot.addWidget(dialog)
        assert dialog.table.item(0, 0).text() == number

    def test_cancel_is_offered_only_for_a_completed_ticket(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        _ticket(context, admin, status=TicketStatus.PENDING, second=None)
        dialog = TicketsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        assert dialog.cancel_ticket.isEnabled() is False, "an open ticket is voided"
        assert dialog.void_ticket.isEnabled() is True

    def test_void_is_offered_only_for_an_open_ticket(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = TicketsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        assert dialog.void_ticket.isEnabled() is False
        assert dialog.cancel_ticket.isEnabled() is True

    def test_an_operator_cannot_cancel(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """§3.2. The predecessor let anyone delete a bill by number."""
        _ticket(context, admin, status=TicketStatus.COMPLETED)
        operator = _role(context, "ravi", Role.OPERATOR)
        dialog = TicketsDialog(context, operator)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        assert dialog.cancel_ticket.isEnabled() is False

    def test_cancelling_keeps_the_ticket_and_the_number(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """BR-1200, FR-1202, FR-1204: never deleted, stays visible, keeps
        its number."""
        number = _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = TicketsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        monkeypatch.setattr(CancelReasonDialog, "ask", classmethod(lambda *a, **k: "Weight error"))
        dialog.cancel_ticket.click()

        assert "cancelled" in dialog.message_text
        stored = context.ticket_service().open_ticket_for_number(number)
        assert stored is not None
        assert stored.status == TicketStatus.CANCELLED.value
        assert stored.cancellation_reason == "Weight error"

    def test_cancelling_can_be_abandoned(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        number = _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = TicketsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        monkeypatch.setattr(CancelReasonDialog, "ask", classmethod(lambda *a, **k: None))
        dialog.cancel_ticket.click()

        stored = context.ticket_service().open_ticket_for_number(number)
        assert stored is not None
        assert stored.status == TicketStatus.COMPLETED.value

    def test_a_cancelled_ticket_is_still_listed(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """FR-1202. The point is that it has NOT gone away."""
        number = _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = TicketsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        monkeypatch.setattr(CancelReasonDialog, "ask", classmethod(lambda *a, **k: "Duplicate"))
        dialog.cancel_ticket.click()

        listed = {dialog.table.item(row, 0).text() for row in range(dialog.table.rowCount())}
        assert number in listed

    def test_reprinting_is_counted(self, qtbot: QtBot, context: AppContext, admin: Session) -> None:
        """FR-810. The predecessor reprinted silently and without limit."""
        number = _ticket(context, admin, status=TicketStatus.COMPLETED)
        dialog = TicketsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        dialog.reprint.click()

        stored = context.ticket_service().open_ticket_for_number(number)
        assert stored is not None
        assert stored.reprint_count == 1


class TestCancelReason:
    def test_a_listed_reason_is_enough(self, qtbot: QtBot) -> None:
        dialog = CancelReasonDialog("Cancel", "why?")
        qtbot.addWidget(dialog)
        dialog.reason.setCurrentText("Weight error")
        assert dialog.text == "Weight error"

    def test_a_note_is_appended(self, qtbot: QtBot) -> None:
        dialog = CancelReasonDialog("Cancel", "why?")
        qtbot.addWidget(dialog)
        dialog.reason.setCurrentText("Weight error")
        dialog.note.setPlainText("indicator drifted")
        assert dialog.text == "Weight error -- indicator drifted"

    def test_other_without_a_note_is_refused(self, qtbot: QtBot) -> None:
        """FR-1201. 'Other' on its own is the blank reason the requirement
        forbids, wearing a label."""
        dialog = CancelReasonDialog("Cancel", "why?")
        qtbot.addWidget(dialog)
        dialog.reason.setCurrentText("Other")
        dialog.buttons.accepted.emit()

        assert "says nothing" in dialog.message_text
        assert dialog.result() != dialog.DialogCode.Accepted

    def test_other_with_a_note_is_the_note(self, qtbot: QtBot) -> None:
        dialog = CancelReasonDialog("Cancel", "why?")
        qtbot.addWidget(dialog)
        dialog.reason.setCurrentText("Other")
        dialog.note.setPlainText("Customer disputed the tare")
        assert dialog.text == "Customer disputed the tare"
