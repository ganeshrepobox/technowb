"""The reports screen -- §11.

A report type, the filters that apply to it, a grid, and the totals. The
predecessor had a single flat grid with eight single-field equality filters
that did not combine, no grouping, no subtotals, no on-screen totals, no
record count and no status filter.

**The totals live under the grid, not in it.** FR-1106 wants column sorting,
and a totals row inside a sortable table gets sorted into the middle of the
data the first time somebody clicks a header. Keeping it outside is what
lets both requirements be true at once.
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from technowb import paths
from technowb.adapters.report_exports import (
    export_csv,
    export_excel,
    export_pdf,
    format_value,
    suggested_filename,
)
from technowb.app_context import AppContext
from technowb.core.permissions import Capability
from technowb.core.reporting import (
    DEFAULT_STATUSES,
    Align,
    ReportFilter,
    ReportResult,
    ReportType,
)
from technowb.core.types import TicketStatus
from technowb.ports.ticket_renderer import CompanyHeader
from technowb.services.auth import Session
from technowb.services.report_service import ReportService

__all__ = ["ReportsWindow"]

log = logging.getLogger(__name__)

_ERROR_STYLE = "color: #A3161B; font-weight: 600;"
_TOTAL_STYLE = "font-weight: 600; padding: 4px;"

_STATUS_CHOICES: tuple[tuple[str, frozenset[str]], ...] = (
    ("Open and completed (default)", DEFAULT_STATUSES),
    ("Completed only", frozenset({TicketStatus.COMPLETED.value})),
    ("Open only", frozenset({TicketStatus.PENDING.value})),
    ("All, including cancelled and voided", frozenset()),
)


def _as_date(value: QDate) -> date:
    """Qt's date as Python's. `toPython()` is typed as returning object."""
    return date(value.year(), value.month(), value.day())


class ReportsWindow(QDialog):
    """Generate, read and export the five v1.0 reports."""

    def __init__(
        self, context: AppContext, session: Session, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        session.require(Capability.VIEW_REPORTS)

        self.setWindowTitle("Reports -- technowb")
        self.setModal(True)
        self.resize(1180, 680)
        self._context = context
        self._session = session
        self._service = ReportService(
            db=context.db,
            clock=datetime.now,
            stale_after_hours=context.settings.integer("pending.stale_after_hours"),
        )
        self._result: ReportResult | None = None

        self._message = QLabel("")
        self._message.setStyleSheet(_ERROR_STYLE)
        self._message.setWordWrap(True)
        self._message.hide()

        self.report_type = QComboBox()
        for report in ReportType:
            self.report_type.addItem(report.value, report.value)
        # FR-1108, defect D19: the predecessor's type selector had no change
        # binding at all, so choosing a type left the previous values on
        # screen.
        self.report_type.currentIndexChanged.connect(self._on_type_changed)

        today = date.today()
        self.date_from = QDateEdit()
        self.date_to = QDateEdit()
        for picker, value in ((self.date_from, today.replace(day=1)), (self.date_to, today)):
            picker.setCalendarPopup(True)
            picker.setDate(QDate(value.year, value.month, value.day))

        self.party = QLineEdit()
        self.vehicle = QLineEdit()
        self.material = QLineEdit()
        self.operator = QLineEdit()
        self.event_type = QLineEdit()
        for field in (self.party, self.vehicle, self.material, self.operator):
            # FR-1102: these are contains matches, and saying so stops an
            # operator typing the full name because they think they must.
            field.setPlaceholderText("contains...")
        self.event_type.setPlaceholderText("e.g. CANCELLED, MANUAL, LOGIN")

        self.status = QComboBox()
        for label, _statuses in _STATUS_CHOICES:
            self.status.addItem(label)

        self.generate = QPushButton("&Generate")
        self.generate.setMinimumHeight(34)
        self.generate.clicked.connect(self.run)

        self.table = QTableWidget(0, 0)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        # FR-1106.
        self.table.setSortingEnabled(True)

        self.count_label = QLabel("")
        self.totals_label = QLabel("")
        self.totals_label.setStyleSheet(_TOTAL_STYLE)
        self.totals_label.setWordWrap(True)

        self.export_csv = QPushButton("Export &CSV")
        self.export_excel = QPushButton("Export &Excel")
        self.export_pdf = QPushButton("Export &PDF")
        self.print_report = QPushButton("P&rint")
        self.export_csv.clicked.connect(lambda: self._export("csv"))
        self.export_excel.clicked.connect(lambda: self._export("xlsx"))
        self.export_pdf.clicked.connect(lambda: self._export("pdf"))
        self.print_report.clicked.connect(self._print)

        self.setLayout(self._build())
        self._on_type_changed()
        self.run()

    # -------------------------------------------------------- building

    def _build(self) -> QVBoxLayout:
        filters = QFormLayout()
        filters.addRow("Report", self.report_type)
        dates = QHBoxLayout()
        dates.addWidget(self.date_from)
        dates.addWidget(QLabel("to"))
        dates.addWidget(self.date_to)
        filters.addRow("Dates", dates)
        filters.addRow("Party", self.party)
        filters.addRow("Vehicle", self.vehicle)
        filters.addRow("Material", self.material)
        filters.addRow("Operator", self.operator)
        filters.addRow("Event", self.event_type)
        filters.addRow("Status", self.status)
        filters.addRow(self.generate)

        box = QGroupBox("Filters")
        box.setLayout(filters)
        box.setFixedWidth(330)

        exports = QHBoxLayout()
        for button in (
            self.export_csv,
            self.export_excel,
            self.export_pdf,
            self.print_report,
        ):
            button.setMinimumHeight(32)
            exports.addWidget(button)
        exports.addStretch(1)

        right = QVBoxLayout()
        right.addWidget(self.table, 1)
        right.addWidget(self.count_label)
        right.addWidget(self.totals_label)
        right.addLayout(exports)
        right.addWidget(self._message)

        body = QHBoxLayout()
        body.addWidget(box)
        right_pane = QWidget()
        right_pane.setLayout(right)
        body.addWidget(right_pane, 1)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addLayout(body, 1)
        layout.addWidget(close)
        return layout

    @property
    def selected_report(self) -> ReportType:
        return ReportType(self.report_type.currentData())

    def _on_type_changed(self) -> None:
        """Show only the filters this report actually uses.

        A filter that is visible but ignored is worse than one that is
        absent: the operator sets it, the numbers do not change, and they
        stop trusting the screen.
        """
        report = self.selected_report
        is_audit = report is ReportType.AUDIT
        is_open = report is ReportType.OPEN_TICKETS
        for widget, shown in (
            (self.party, not is_audit),
            (self.material, not is_audit and not is_open),
            (self.operator, True),
            (self.event_type, is_audit),
            (self.status, report is ReportType.REGISTER),
        ):
            widget.setEnabled(shown)

    # --------------------------------------------------------- running

    def criteria(self) -> ReportFilter:
        return ReportFilter(
            date_from=_as_date(self.date_from.date()),
            date_to=_as_date(self.date_to.date()),
            party=self.party.text(),
            vehicle=self.vehicle.text(),
            material=self.material.text(),
            operator=self.operator.text(),
            event_type=self.event_type.text(),
            statuses=_STATUS_CHOICES[self.status.currentIndex()][1],
        )

    def run(self) -> None:
        """FR-1108: rebuilt from the store on every generate."""
        try:
            self._result = self._service.build(self.selected_report, self.criteria())
        except Exception as exc:
            log.exception("report failed")
            self._fail(f"The report could not be produced: {exc}")
            return
        self._message.hide()
        self._render(self._result)

    def _render(self, result: ReportResult) -> None:
        self.table.setSortingEnabled(False)
        self.table.setColumnCount(len(result.columns))
        self.table.setHorizontalHeaderLabels([column.title for column in result.columns])
        self.table.setRowCount(len(result.rows))

        for row_index, row in enumerate(result.rows):
            excluded = str(row.get("status", "")) in {
                TicketStatus.CANCELLED.value,
                TicketStatus.VOIDED.value,
            }
            for column_index, column in enumerate(result.columns):
                item = QTableWidgetItem(format_value(column, row.get(column.key)))
                if column.align is Align.RIGHT:
                    item.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                if excluded:
                    # FR-1202 and FR-1105 at once: visible, marked, and in
                    # none of the totals below.
                    item.setForeground(Qt.GlobalColor.gray)
                self.table.setItem(row_index, column_index, item)

        self.table.resizeColumnsToContents()
        self.table.setSortingEnabled(True)

        # FR-1104: on screen, not only in an export.
        self.count_label.setText(f"{result.record_count} record(s)")
        totals = [
            f"{column.title}: {format_value(column, result.total_for(column))}"
            for column in result.columns
            if result.total_for(column) is not None
        ]
        self.totals_label.setText(
            "   ".join(totals) if totals else "This report has no column totals."
        )

    # --------------------------------------------------------- exports

    def _export(self, extension: str) -> None:
        """FR-1120, FR-1124: the same name in every format, into a folder
        the operator picked."""
        if self._result is None:
            return
        suggested = Path(self._export_folder()) / suggested_filename(self._result, extension)
        chosen, _filter = QFileDialog.getSaveFileName(
            self, f"Export {extension.upper()}", str(suggested)
        )
        if not chosen:
            return

        target = Path(chosen)
        try:
            if extension == "csv":
                export_csv(self._result, target)
            elif extension == "xlsx":
                export_excel(self._result, target)
            else:
                export_pdf(self._result, target, company=self._company())
        except Exception as exc:
            log.exception("export failed")
            self._fail(f"The export failed: {exc}")
            return

        self._remember_folder(target.parent)
        QMessageBox.information(
            self, "Exported", f"Saved to {target}", QMessageBox.StandardButton.Ok
        )

    def _print(self) -> None:
        """FR-1121. The predecessor had no Print button at all: printing a
        report meant exporting a PDF and printing it from a viewer."""
        if self._result is None:
            return
        from technowb.adapters.win32_printing import Win32Printer
        from technowb.ports.printer import PrinterError

        target = paths.data_root() / "reports" / suggested_filename(self._result, "pdf")
        try:
            export_pdf(self._result, target, company=self._company())
            Win32Printer().print_pdf(
                target,
                self._context.print_target("A4_SINGLE"),
                title=f"technowb {self._result.title}",
            )
        except (PrinterError, OSError) as exc:
            self._fail(f"The report did not print ({exc}). It is saved at {target}.")
            return
        QMessageBox.information(
            self,
            "Printed",
            f"Sent to the printer.\n\nAlso saved at {target}",
            QMessageBox.StandardButton.Ok,
        )

    def _company(self) -> CompanyHeader:
        settings = self._context.settings
        return CompanyHeader(
            name=settings.text("company.name"),
            address=settings.text("company.address"),
            gstin=settings.text("company.gstin"),
            phone=settings.text("company.phone"),
        )

    def _export_folder(self) -> Path:
        """FR-1124's remembered folder.

        Falls back to the data root's exports directory, which exists and is
        writable -- unlike the install directory, which is where the
        predecessor put things (defect D13).
        """
        remembered = self._context.settings.text("reports.export_folder").strip()
        if remembered and Path(remembered).is_dir():
            return Path(remembered)
        folder = paths.data_root() / "exports"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _remember_folder(self, folder: Path) -> None:
        try:
            self._context.settings.set(self._session, "reports.export_folder", str(folder))
            self._context.commit()
        except PermissionError:
            # A Viewer may export without being able to change settings.
            # Losing the remembered folder is a smaller loss than refusing
            # the export they just completed.
            self._context.rollback()

    # -------------------------------------------------------- feedback

    def _fail(self, text: str) -> None:
        self._message.setText(text)
        self._message.show()

    @property
    def message_text(self) -> str:
        return self._message.text()
