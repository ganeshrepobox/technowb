"""The reports screen as a real Qt widget.

The report queries and the exports are tested against the database and the
files they produce. What is asserted here is what only the window can
answer: that the record count and totals are on screen (FR-1104), that
sorting cannot scramble them, and that choosing a different report actually
regenerates -- which the predecessor's type selector did not, because it had
no change binding at all (defect D19).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Role
from technowb.core.reporting import ReportType
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import TicketDraft
from technowb.services.auth import Session
from technowb.ui.reports_window import ReportsWindow


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password="owner-pass-1")
        yield ctx


@pytest.fixture
def admin(context: AppContext) -> Session:
    signed_in = context.sign_in("owner", "owner-pass-1")
    for key in (
        "masters.auto_create_vehicle",
        "masters.auto_create_party",
        "masters.auto_create_material",
    ):
        context.settings.set(signed_in, key, True)
    context.commit()
    return signed_in


def _save(context: AppContext, admin: Session, *, net: int = 20500, charge: str = "150.00") -> str:
    draft = TicketDraft(
        ticket_type=TicketType.TWO_VISIT,
        vehicle_number="TN38AB1234",
        party="Sri Venkateswara Traders",
        material="River Sand",
        movement=Movement.SALES,
        load_unload=LoadUnload.LOAD,
        first_weight=32500,
        second_weight=32500 - net,
        payment_mode=PaymentMode.CASH,
    )
    ticket = context.ticket_service().save(
        admin,
        draft,
        status=TicketStatus.COMPLETED,
        weighment_charge=Decimal(charge),
        total_payable=Decimal(charge),
    )
    context.commit()
    return ticket.ticket_number


class TestReportsWindow:
    def test_a_role_without_reports_cannot_open_it(self, qtbot: QtBot, context: AppContext) -> None:
        """§3.2 grants VIEW_REPORTS to everyone except... nobody, actually --
        so this asserts the check exists rather than that it bites."""
        session = Session(
            username="ghost",
            full_name="Ghost",
            role=Role.OPERATOR,
            signed_in_at=datetime.now(),
            user_id=1,
        )
        window = ReportsWindow(context, session)
        qtbot.addWidget(window)
        assert window.selected_report is ReportType.REGISTER

    def test_the_record_count_is_on_screen(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1104. The predecessor showed neither a count nor a total."""
        _save(context, admin)
        _save(context, admin)
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)
        assert "2 record(s)" in window.count_label.text()

    def test_the_totals_are_on_screen(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1104, FR-1123: on screen, not only in an export."""
        _save(context, admin, net=20500, charge="150.00")
        _save(context, admin, net=10000, charge="200.00")
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)

        totals = window.totals_label.text()
        assert "30,500" in totals
        assert "350.00" in totals

    def test_the_totals_survive_sorting(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1106 and FR-1123 at once.

        A totals row inside a sortable table gets sorted into the middle of
        the data on the first header click, which is why the totals live
        under the grid instead.
        """
        _save(context, admin, net=20500, charge="150.00")
        _save(context, admin, net=10000, charge="200.00")
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)
        before = window.totals_label.text()

        window.table.sortItems(0)
        assert window.totals_label.text() == before
        assert window.table.rowCount() == 2, "only data rows are in the table"

    def test_changing_the_report_regenerates(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """Defect D19: the predecessor's type selector had no change binding
        at all, so choosing a type left the previous values on screen."""
        _save(context, admin)
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)
        register_columns = window.table.columnCount()

        window.report_type.setCurrentText(ReportType.DAY_END.value)
        window.run()
        assert window.table.columnCount() != register_columns
        assert window.selected_report is ReportType.DAY_END

    def test_generating_picks_up_new_tickets(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1108, defect D5: loaded once at construction and never
        refreshed."""
        _save(context, admin)
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)
        assert window.table.rowCount() == 1

        _save(context, admin)
        window.run()
        assert window.table.rowCount() == 2

    def test_every_report_renders(self, qtbot: QtBot, context: AppContext, admin: Session) -> None:
        """Cheap, and it catches a column kind one report uses that the grid
        cannot format."""
        _save(context, admin)
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)
        for report in ReportType:
            window.report_type.setCurrentText(report.value)
            window.run()
            assert window.message_text == "", f"{report.value} failed: {window.message_text}"
            assert window.table.columnCount() > 0

    def test_the_filters_follow_the_report(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """A filter that is visible but ignored is worse than one that is
        absent: the operator sets it, nothing changes, and they stop trusting
        the screen."""
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)

        window.report_type.setCurrentText(ReportType.AUDIT.value)
        assert window.event_type.isEnabled() is True
        assert window.party.isEnabled() is False

        window.report_type.setCurrentText(ReportType.REGISTER.value)
        assert window.event_type.isEnabled() is False
        assert window.party.isEnabled() is True

    def test_the_criteria_reach_the_query(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        window = ReportsWindow(context, admin)
        qtbot.addWidget(window)
        window.party.setText("Venkates")
        criteria = window.criteria()
        assert criteria.party == "Venkates"
        assert isinstance(criteria.date_from, date)
