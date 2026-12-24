"""The five v1.0 reports and their three export formats -- §11.

The assertions that matter are the ones that encode defects:

- **D7** — totals written to hard-coded column indices, so the charges total
  appeared under Net Weight. Every total here is looked up by its column.
- **D8** — the Time column was permanently blank because the writer never
  emitted one.
- **FR-1105** — a cancelled ticket stays visible and is counted in nothing.
  Those two pull in opposite directions, which is why both are asserted on
  the same report.
"""

from __future__ import annotations

import csv
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from technowb.adapters.report_exports import (
    export_csv,
    export_excel,
    export_pdf,
    suggested_filename,
)
from technowb.app_context import AppContext, open_context
from technowb.core.reporting import ReportFilter, ReportResult, ReportType
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import TicketDraft
from technowb.ports.ticket_renderer import CompanyHeader
from technowb.services.auth import Session
from technowb.services.report_service import ReportService

NOW = datetime(2026, 6, 1, 14, 30)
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


@pytest.fixture
def reports(context: AppContext) -> ReportService:
    return ReportService(db=context.db, clock=lambda: NOW)


def _save(
    context: AppContext,
    admin: Session,
    *,
    party: str = "Sri Venkateswara Traders",
    vehicle: str = "TN38AB1234",
    net: int = 20500,
    charge: str = "150.00",
    status: TicketStatus = TicketStatus.COMPLETED,
) -> str:
    draft = TicketDraft(
        ticket_type=TicketType.TWO_VISIT,
        vehicle_number=vehicle,
        party=party,
        material="River Sand",
        movement=Movement.SALES,
        load_unload=LoadUnload.LOAD,
        first_weight=32500,
        second_weight=32500 - net if status is TicketStatus.COMPLETED else None,
        payment_mode=PaymentMode.CASH,
    )
    ticket = context.ticket_service().save(
        admin,
        draft,
        status=status,
        weighment_charge=Decimal(charge),
        total_payable=Decimal(charge),
    )
    context.commit()
    return ticket.ticket_number


def _row_for(result: ReportResult, number: str) -> dict[str, object] | None:
    for row in result.rows:
        if row.get("ticket_number") == number:
            return row
    return None


def _measure(result: ReportResult, name: str) -> object:
    for row in result.rows:
        if row.get("measure") == name:
            return row.get("value")
    raise AssertionError(f"no measure named {name!r}")


# ------------------------------------------------------------ register


class TestRegister:
    def test_it_lists_the_tickets(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        number = _save(context, admin)
        result = reports.build(ReportType.REGISTER, ReportFilter())
        assert result.record_count == 1
        assert _row_for(result, number) is not None

    def test_the_date_column_carries_a_real_time(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """Defect D8. The predecessor's Time column was permanently blank in
        the grid, the Excel export and the PDF, because its writer never
        emitted one."""
        number = _save(context, admin)
        row = _row_for(reports.build(ReportType.REGISTER, ReportFilter()), number)
        assert row is not None
        assert isinstance(row["date"], datetime)

        from technowb.adapters.report_exports import format_value
        from technowb.services.report_service import REGISTER_COLUMNS

        date_column = next(c for c in REGISTER_COLUMNS if c.key == "date")
        rendered = format_value(date_column, row["date"])
        assert ":" in rendered, "a time, not just a date"

    def test_totals_are_keyed_by_column_not_position(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """Defect D7, directly.

        The predecessor wrote totals to hard-coded column indices, so the
        charges total landed in the Net Weight column. Here each total is
        asked for by the column it belongs to.
        """
        _save(context, admin, net=20500, charge="150.00")
        _save(context, admin, net=10000, charge="200.00")
        result = reports.build(ReportType.REGISTER, ReportFilter())

        net = next(c for c in result.columns if c.key == "net_weight_kg")
        charge = next(c for c in result.columns if c.key == "weighment_charge")
        assert result.total_for(net) == 30500
        assert result.total_for(charge) == Decimal("350.00")

    def test_a_non_totalling_column_has_no_total(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        _save(context, admin)
        result = reports.build(ReportType.REGISTER, ReportFilter())
        vehicle = next(c for c in result.columns if c.key == "vehicle")
        assert result.total_for(vehicle) is None

    def test_filters_combine(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1101. The predecessor's eight filters did not combine, so
        'this party, last week' was two searches and a manual intersection."""
        _save(context, admin, party="Alpha Traders", vehicle="TN01AA1111")
        _save(context, admin, party="Beta Traders", vehicle="TN02BB2222")

        both = reports.build(ReportType.REGISTER, ReportFilter(party="Alpha", vehicle="TN01"))
        assert both.record_count == 1

        contradictory = reports.build(
            ReportType.REGISTER, ReportFilter(party="Alpha", vehicle="TN02")
        )
        assert contradictory.record_count == 0

    def test_text_filters_are_contains_not_equals(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1102. An operator who cannot recall the exact spelling must
        still find the tickets."""
        _save(context, admin, party="Sri Venkateswara Traders")
        result = reports.build(ReportType.REGISTER, ReportFilter(party="venkates"))
        assert result.record_count == 1

    def test_cancelled_tickets_are_hidden_by_default(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1103. The predecessor had no status filter at all, so a
        cancelled ticket sat in the register looking live."""
        number = _save(context, admin)
        ticket = context.ticket_service().open_ticket_for_number(number)
        assert ticket is not None
        context.ticket_service().cancel(admin, ticket, reason="Weight error")
        context.commit()

        assert reports.build(ReportType.REGISTER, ReportFilter()).record_count == 0

    def test_cancelled_tickets_are_shown_but_not_counted(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1202 and FR-1105 pull in opposite directions, so both are
        asserted on the same report: visible, and in no total."""
        live = _save(context, admin, net=20500, charge="150.00")
        doomed = _save(context, admin, net=99999, charge="999.00")
        ticket = context.ticket_service().open_ticket_for_number(doomed)
        assert ticket is not None
        context.ticket_service().cancel(admin, ticket, reason="Duplicate ticket")
        context.commit()

        result = reports.build(ReportType.REGISTER, ReportFilter(statuses=frozenset()))
        assert _row_for(result, doomed) is not None, "FR-1202: it stays visible"
        assert _row_for(result, live) is not None

        net = next(c for c in result.columns if c.key == "net_weight_kg")
        charge = next(c for c in result.columns if c.key == "weighment_charge")
        assert result.total_for(net) == 20500, "FR-1105: the cancelled load is not counted"
        assert result.total_for(charge) == Decimal("150.00")

    def test_the_data_set_is_rebuilt_each_time(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1108, defect D5. The predecessor loaded once at construction
        and never refreshed."""
        _save(context, admin)
        assert reports.build(ReportType.REGISTER, ReportFilter()).record_count == 1
        _save(context, admin)
        assert reports.build(ReportType.REGISTER, ReportFilter()).record_count == 2


# ------------------------------------------------------------- day-end


class TestDayEnd:
    def test_it_reports_the_measures_an_owner_reconciles(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1112."""
        _save(context, admin, net=20500, charge="150.00")
        _save(context, admin, net=10000, charge="200.00")
        result = reports.build(ReportType.DAY_END, ReportFilter())

        assert _measure(result, "Vehicle count") == 2
        assert _measure(result, "Total net tonnage (kg)") == 30500
        assert _measure(result, "Total weighment charges") == Decimal("350.00")
        assert _measure(result, "  of which Cash") == Decimal("350.00")

    def test_it_counts_the_exceptions(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """Cancelled and voided are counted HERE precisely because they are
        excluded everywhere else -- if nothing reported them, nobody would
        know they had happened."""
        number = _save(context, admin)
        ticket = context.ticket_service().open_ticket_for_number(number)
        assert ticket is not None
        context.ticket_service().cancel(admin, ticket, reason="Weight error")
        context.commit()

        result = reports.build(ReportType.DAY_END, ReportFilter(statuses=frozenset()))
        assert _measure(result, "Cancelled tickets") == 1
        assert _measure(result, "Vehicle count") == 0, "and excluded from the count"

    def test_it_reports_the_ticket_number_range(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1112: the owner checks no number is missing from the register."""
        first = _save(context, admin)
        last = _save(context, admin)
        result = reports.build(ReportType.DAY_END, ReportFilter())
        assert _measure(result, "Opening ticket number") == first
        assert _measure(result, "Closing ticket number") == last

    def test_it_breaks_down_by_operator(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1112, and what a shift handover is read from."""
        _save(context, admin)
        result = reports.build(ReportType.DAY_END, ReportFilter())
        assert _measure(result, "  Site Owner") == 1


# -------------------------------------------------------- open tickets


class TestOpenTickets:
    def test_it_buckets_by_age(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1116's buckets, and FR-406's stale flag."""
        number = _save(context, admin, status=TicketStatus.PENDING)
        ticket = context.ticket_service().open_ticket_for_number(number)
        assert ticket is not None
        ticket.first_weight_at = NOW - timedelta(hours=30)
        context.commit()

        result = reports.build(ReportType.OPEN_TICKETS, ReportFilter())
        row = _row_for(result, number)
        assert row is not None
        assert row["bucket"] == "over 24 h"
        assert row["stale"] == "STALE"
        assert row["age_hours"] == 30

    def test_a_fresh_ticket_is_not_stale(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        number = _save(context, admin, status=TicketStatus.PENDING)
        ticket = context.ticket_service().open_ticket_for_number(number)
        assert ticket is not None
        ticket.first_weight_at = NOW - timedelta(hours=2)
        context.commit()

        row = _row_for(reports.build(ReportType.OPEN_TICKETS, ReportFilter()), number)
        assert row is not None
        assert row["bucket"] == "under 4 h"
        assert row["stale"] == ""

    def test_completed_tickets_are_not_listed(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        _save(context, admin, status=TicketStatus.COMPLETED)
        assert reports.build(ReportType.OPEN_TICKETS, ReportFilter()).record_count == 0


# ------------------------------------------------------- party summary


class TestPartySummary:
    def test_it_groups_and_totals_per_party(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1113, aggregated in SQL."""
        _save(context, admin, party="Alpha Traders", net=20000, charge="100.00")
        _save(context, admin, party="Alpha Traders", net=10000, charge="150.00")
        _save(context, admin, party="Beta Traders", net=5000, charge="50.00")

        result = reports.build(ReportType.PARTY_SUMMARY, ReportFilter())
        by_party = {str(row["party"]): row for row in result.rows}
        assert by_party["Alpha Traders"]["tickets"] == 2
        assert by_party["Alpha Traders"]["net_weight_kg"] == 30000
        assert by_party["Alpha Traders"]["weighment_charge"] == Decimal("250.00")
        assert by_party["Beta Traders"]["tickets"] == 1

    def test_the_grand_total_covers_every_party(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        _save(context, admin, party="Alpha Traders", net=20000, charge="100.00")
        _save(context, admin, party="Beta Traders", net=5000, charge="50.00")
        result = reports.build(ReportType.PARTY_SUMMARY, ReportFilter())

        tickets = next(c for c in result.columns if c.key == "tickets")
        net = next(c for c in result.columns if c.key == "net_weight_kg")
        assert result.total_for(tickets) == 2
        assert result.total_for(net) == 25000

    def test_a_cancelled_ticket_is_not_in_the_summary(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1105. A summary row is already an aggregate, so there is no
        individual row left to show-but-not-count."""
        _save(context, admin, party="Alpha Traders", net=20000, charge="100.00")
        doomed = _save(context, admin, party="Alpha Traders", net=99999, charge="999.00")
        ticket = context.ticket_service().open_ticket_for_number(doomed)
        assert ticket is not None
        context.ticket_service().cancel(admin, ticket, reason="Duplicate ticket")
        context.commit()

        result = reports.build(ReportType.PARTY_SUMMARY, ReportFilter())
        alpha = next(row for row in result.rows if row["party"] == "Alpha Traders")
        assert alpha["tickets"] == 1
        assert alpha["net_weight_kg"] == 20000


# --------------------------------------------------------------- audit


class TestAudit:
    def test_it_shows_who_did_what(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        """FR-1117. The predecessor's log recorded what happened and never
        who did it."""
        number = _save(context, admin)
        ticket = context.ticket_service().open_ticket_for_number(number)
        assert ticket is not None
        context.ticket_service().cancel(admin, ticket, reason="Weight error")
        context.commit()

        result = reports.build(ReportType.AUDIT, ReportFilter(event_type="TICKET_CANCELLED"))
        assert result.record_count == 1
        row = result.rows[0]
        assert row["user_name"] == "Site Owner"
        assert row["reason"] == "Weight error"
        assert "→" in str(row["change"]), "old to new, FR-1210"

    def test_it_filters_by_event(
        self, context: AppContext, admin: Session, reports: ReportService
    ) -> None:
        _save(context, admin)
        logins = reports.build(ReportType.AUDIT, ReportFilter(event_type="LOGIN"))
        assert logins.record_count >= 1
        assert all("LOGIN" in str(row["event_type"]) for row in logins.rows)


# ------------------------------------------------------------- exports


class TestExports:
    @pytest.fixture
    def result(self, context: AppContext, admin: Session, reports: ReportService) -> ReportResult:
        _save(context, admin, net=20500, charge="150.00")
        _save(context, admin, net=10000, charge="200.00")
        return reports.build(ReportType.REGISTER, ReportFilter(date_from=date(2026, 1, 1)))

    def test_csv_carries_the_totals(self, result: ReportResult, tmp_path: Path) -> None:
        """FR-1123. CSV did not exist in the predecessor at all."""
        path = export_csv(result, tmp_path / "register.csv")
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))

        assert rows[0][0] == "Ticket"
        totals = rows[-1]
        net_index = [c.key for c in result.columns].index("net_weight_kg")
        charge_index = [c.key for c in result.columns].index("weighment_charge")
        assert totals[net_index] == "30,500"
        assert totals[charge_index] == "350.00"

    def test_csv_puts_each_total_under_its_own_column(
        self, result: ReportResult, tmp_path: Path
    ) -> None:
        """Defect D7 in the export: the charges total must not land under
        Net Weight."""
        path = export_csv(result, tmp_path / "register.csv")
        with path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.reader(handle))
        header, totals = rows[0], rows[-1]

        assert header[[c.key for c in result.columns].index("net_weight_kg")] == "Net"
        assert totals[[c.key for c in result.columns].index("net_weight_kg")] == "30,500"
        vehicle_index = [c.key for c in result.columns].index("vehicle")
        assert totals[vehicle_index] == "", "a text column has no total"

    def test_csv_is_readable_by_excel(self, result: ReportResult, tmp_path: Path) -> None:
        """The BOM is the difference between a file that opens correctly on
        a double-click and one that mangles every accented name."""
        path = export_csv(result, tmp_path / "register.csv")
        assert path.read_bytes().startswith(b"\xef\xbb\xbf")

    def test_excel_keeps_numbers_as_numbers(self, result: ReportResult, tmp_path: Path) -> None:
        """A money column written as text cannot be summed by whoever opens
        the file, which is the first thing an owner does with it."""
        from openpyxl import load_workbook

        path = export_excel(result, tmp_path / "register.xlsx")
        sheet = load_workbook(path).active
        assert sheet is not None

        header_row = next(
            row
            for row in range(1, sheet.max_row + 1)
            if sheet.cell(row=row, column=1).value == "Ticket"
        )
        charge_index = [c.key for c in result.columns].index("weighment_charge") + 1
        first_value = sheet.cell(row=header_row + 1, column=charge_index).value
        assert isinstance(first_value, int | float)

    def test_excel_carries_the_criteria_and_count(
        self, result: ReportResult, tmp_path: Path
    ) -> None:
        from openpyxl import load_workbook

        path = export_excel(result, tmp_path / "register.xlsx")
        sheet = load_workbook(path).active
        assert sheet is not None
        text = " ".join(str(sheet.cell(row=row, column=1).value or "") for row in range(1, 12))
        assert "Ticket register" in text
        assert "record(s)" in text
        assert "Dates:" in text

    def test_pdf_is_produced_with_its_header(self, result: ReportResult, tmp_path: Path) -> None:
        """FR-1122: the predecessor's PDF carried only a title and a date
        range -- no company, no GSTIN, no criteria, no page number."""
        import pypdfium2 as pdfium

        path = export_pdf(result, tmp_path / "register.pdf", company=COMPANY)
        document = pdfium.PdfDocument(str(path))
        try:
            text = document[0].get_textpage().get_text_bounded()
        finally:
            document.close()

        assert "Techno Scale Weighing Solutions" in text
        assert "GSTIN" in text
        assert "Ticket register" in text
        assert "Printed" in text
        assert "Page 1" in text
        assert "Dates:" in text

    def test_pdf_carries_the_totals(self, result: ReportResult, tmp_path: Path) -> None:
        """FR-1123: totals in EVERY output. The predecessor had them in
        Excel only."""
        import pypdfium2 as pdfium

        path = export_pdf(result, tmp_path / "register.pdf", company=COMPANY)
        document = pdfium.PdfDocument(str(path))
        try:
            text = document[0].get_textpage().get_text_bounded()
        finally:
            document.close()
        assert "30,500" in text
        assert "350.00" in text

    def test_filenames_follow_one_convention(self, result: ReportResult) -> None:
        """FR-1124. The predecessor suggested a name for Excel and none at
        all for PDF."""
        names = {
            extension: suggested_filename(result, extension) for extension in ("csv", "xlsx", "pdf")
        }
        stems = {name.rsplit(".", 1)[0] for name in names.values()}
        assert len(stems) == 1, "the same stem in every format"
        assert all(name.startswith("technowb-ticket-register-") for name in names.values())


class TestEveryReportExports:
    """Each of the five, through each of the three formats.

    Cheap to run and it catches the case a single-report test cannot: a
    column kind that one writer handles and another does not.
    """

    @pytest.mark.parametrize("report_type", list(ReportType))
    def test_all_three_formats(
        self,
        context: AppContext,
        admin: Session,
        reports: ReportService,
        report_type: ReportType,
        tmp_path: Path,
    ) -> None:
        _save(context, admin)
        _save(context, admin, status=TicketStatus.PENDING)
        result = reports.build(report_type, ReportFilter())

        csv_path = export_csv(result, tmp_path / f"{report_type.name}.csv")
        xlsx_path = export_excel(result, tmp_path / f"{report_type.name}.xlsx")
        pdf_path = export_pdf(result, tmp_path / f"{report_type.name}.pdf", company=COMPANY)

        assert csv_path.stat().st_size > 0
        assert xlsx_path.stat().st_size > 0
        assert pdf_path.stat().st_size > 1000
