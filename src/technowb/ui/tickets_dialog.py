"""Recent tickets: cancel, void and reprint -- §12, FR-810 to FR-814.

A wrong ticket happens on day one, so this is not optional for a pilot. The
rule it enforces is BR-1200: a saved ticket is **never edited and never
deleted**. A completed ticket that is wrong is cancelled with a reason; an
open ticket whose vehicle never came back is voided with a reason. Both keep
their number, stay visible, and drop out of every total.

The predecessor offered "delete bill by number" from a menu with no
permission check at all.
"""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from technowb.adapters.db.models import Ticket
from technowb.app_context import AppContext
from technowb.core.permissions import Capability
from technowb.core.types import TicketStatus
from technowb.services.auth import Session
from technowb.services.ticket_service import SaveRefused
from technowb.ui.cancel_dialog import CancelReasonDialog
from technowb.ui.pending_dialog import describe_age

__all__ = ["TicketsDialog"]

log = logging.getLogger(__name__)

_ERROR_STYLE = "color: #A3161B; font-weight: 600;"
_OK_STYLE = "color: #1B6B2F; font-weight: 600;"

_COLUMNS = ("Ticket", "Date", "Vehicle", "Party", "Material", "Net", "Status", "Age")

_FILTERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("All", ()),
    ("Open only", (TicketStatus.PENDING.value,)),
    ("Completed only", (TicketStatus.COMPLETED.value,)),
    ("Cancelled and voided", (TicketStatus.CANCELLED.value, TicketStatus.VOIDED.value)),
)


class TicketsDialog(QDialog):
    """The recent ticket register, with the actions §12 allows."""

    def __init__(
        self,
        context: AppContext,
        session: Session,
        parent: QWidget | None = None,
        *,
        limit: int = 200,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tickets -- technowb")
        self.setModal(True)
        self.resize(980, 560)
        self._context = context
        self._session = session
        self._limit = limit
        self._rows: list[Ticket] = []

        self._message = QLabel("")
        self._message.setWordWrap(True)
        self._message.hide()

        self.filter = QComboBox()
        for label, _statuses in _FILTERS:
            self.filter.addItem(label)
        self.filter.currentIndexChanged.connect(lambda _index: self.refresh())

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)

        self.reprint = QPushButton("Re&print")
        self.cancel_ticket = QPushButton("&Cancel ticket...")
        self.void_ticket = QPushButton("&Void open ticket...")
        self.reprint.clicked.connect(self._reprint)
        self.cancel_ticket.clicked.connect(self._cancel)
        self.void_ticket.clicked.connect(self._void)

        header = QHBoxLayout()
        header.addWidget(QLabel("Show:"))
        header.addWidget(self.filter)
        header.addStretch(1)

        actions = QHBoxLayout()
        for button in (self.reprint, self.cancel_ticket, self.void_ticket):
            button.setMinimumHeight(32)
            actions.addWidget(button)
        actions.addStretch(1)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addLayout(header)
        layout.addWidget(self.table, 1)
        layout.addLayout(actions)
        layout.addWidget(self._message)
        layout.addWidget(close)
        self.setLayout(layout)

        self.refresh()

    # --------------------------------------------------------- listing

    def refresh(self) -> None:
        from sqlalchemy import select

        statuses = _FILTERS[self.filter.currentIndex()][1]
        statement = select(Ticket).order_by(Ticket.created_at.desc()).limit(self._limit)
        if statuses:
            statement = statement.where(Ticket.status.in_(statuses))
        self._rows = list(self._context.db.scalars(statement))

        now = datetime.now()
        self.table.setRowCount(len(self._rows))
        for row, ticket in enumerate(self._rows):
            cancelled = ticket.status in (
                TicketStatus.CANCELLED.value,
                TicketStatus.VOIDED.value,
            )
            values = (
                ticket.ticket_number,
                f"{ticket.created_at:%d-%m-%Y %H:%M}",
                ticket.vehicle.number if ticket.vehicle else "",
                ticket.party.name if ticket.party else "",
                ticket.material.name if ticket.material else "",
                f"{ticket.net_weight_kg} kg" if ticket.net_weight_kg is not None else "—",
                ticket.status.title(),
                describe_age(now - ticket.created_at),
            )
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if cancelled:
                    # FR-1202: it stays visible and is clearly marked. The
                    # point is that it has NOT gone away.
                    item.setForeground(Qt.GlobalColor.gray)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self._update_buttons()

    def _selected(self) -> Ticket | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._rows[rows[0].row()]

    def _update_buttons(self) -> None:
        ticket = self._selected()
        self.reprint.setEnabled(ticket is not None and self._session.can(Capability.REPRINT_TICKET))
        # The buttons follow the ticket's state as well as the role: an open
        # ticket is voided, a completed one is cancelled, and neither applies
        # to one that is already closed.
        may_cancel = self._session.can(Capability.CANCEL_TICKET)
        may_void = self._session.can(Capability.VOID_PENDING_TICKET)
        self.cancel_ticket.setEnabled(
            ticket is not None and may_cancel and ticket.status == TicketStatus.COMPLETED.value
        )
        self.void_ticket.setEnabled(
            ticket is not None and may_void and ticket.status == TicketStatus.PENDING.value
        )

    # --------------------------------------------------------- actions

    def _cancel(self) -> None:
        """FR-1200 to FR-1204. Cancelled, not deleted, with a reason."""
        ticket = self._selected()
        if ticket is None:
            return
        reason = CancelReasonDialog.ask(
            self,
            title="Cancel ticket",
            prompt=(
                f"Cancel ticket {ticket.ticket_number}?\n\n"
                "It keeps its number, stays visible, and is excluded from every "
                "total. The reason is recorded with your name."
            ),
        )
        if reason is None:
            return
        self._attempt(
            lambda: self._context.ticket_service().cancel(self._session, ticket, reason=reason),
            success=f"Ticket {ticket.ticket_number} cancelled.",
        )

    def _void(self) -> None:
        """FR-1208: the vehicle never came back."""
        ticket = self._selected()
        if ticket is None:
            return
        reason = CancelReasonDialog.ask(
            self,
            title="Void open ticket",
            prompt=(
                f"Void open ticket {ticket.ticket_number}?\n\n"
                "Use this when the vehicle never returned for its second "
                "weighing. The ticket stays visible and is excluded from "
                "every total."
            ),
        )
        if reason is None:
            return
        self._attempt(
            lambda: self._context.ticket_service().void(self._session, ticket, reason=reason),
            success=f"Ticket {ticket.ticket_number} voided.",
        )

    def _reprint(self) -> None:
        """FR-810 to FR-814: counted, audited, marked, and regenerated.

        Rendered from the stored ticket, never from a file on disk. The
        predecessor could not reprint a ticket whose PDF had failed (D6), and
        moving the bills folder orphaned every historical one (D10).
        """
        ticket = self._selected()
        if ticket is None:
            return
        self._attempt(
            lambda: self._context.ticket_service().record_reprint(self._session, ticket),
            success=(
                f"Reprint recorded for {ticket.ticket_number}. "
                "The slip is marked REPRINT with its sequence number."
            ),
        )

    # -------------------------------------------------------- plumbing

    def _attempt(self, action: object, *, success: str) -> None:
        try:
            action()  # type: ignore[operator]
        except (SaveRefused, PermissionError, ValueError) as exc:
            self._context.rollback()
            self._show(str(exc), ok=False)
            self.refresh()
            return
        self._context.commit()
        self._show(success, ok=True)
        self.refresh()

    def _show(self, text: str, *, ok: bool) -> None:
        self._message.setText(text)
        self._message.setStyleSheet(_OK_STYLE if ok else _ERROR_STYLE)
        self._message.show()

    @property
    def message_text(self) -> str:
        return self._message.text()
