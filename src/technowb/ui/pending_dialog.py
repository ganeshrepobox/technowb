"""Choosing between a vehicle's open tickets -- BR-409, BR-410.

More than one open ticket for one vehicle is permitted and happens: a tipper
brings a second load before returning to weigh out the first. When it does,
the operator has to say which one they are completing, and picking wrong puts
the second load's weight on the first load's ticket.

**The columns are the requirement.** BR-410 names them: ticket number, party,
material, first weight, captured time and age. The predecessor's chooser
omitted material and age, which are the two that actually distinguish two
tickets for the same truck on the same day -- one is "sand", the other is
"aggregate", and one has been open since yesterday.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from technowb.services.weighment_service import PendingTicket

__all__ = ["PendingTicketDialog", "describe_age"]

_COLUMNS = ("Ticket", "Party", "Material", "First weight", "Captured", "Age")

#: Beyond this an open ticket is flagged in the chooser as well as in the
#: Open Tickets view -- FR-406. The default matches `pending.stale_after_hours`.
_STALE_AFTER = timedelta(hours=24)

_STALE_STYLE = "#A3161B"


def describe_age(age: timedelta | None) -> str:
    """Age as an operator reads it, not as a timedelta prints it.

    `1 day, 3:24:17.482` is a duration; `1d 3h` is an answer to "how long has
    that truck been here".
    """
    if age is None:
        return "unknown"
    seconds = int(age.total_seconds())
    if seconds < 0:
        # A ticket stamped in the future: a clock change, or a restored
        # database. Say so rather than printing a negative age.
        return "just now"
    days, remainder = divmod(seconds, 86_400)
    hours, remainder = divmod(remainder, 3_600)
    minutes = remainder // 60
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


class PendingTicketDialog(QDialog):
    """Pick which open ticket this second weighing completes."""

    def __init__(
        self,
        pending: list[PendingTicket],
        *,
        now: datetime,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Open tickets for this vehicle")
        self.setModal(True)
        self.resize(760, 320)
        self._pending = pending

        heading = QLabel(
            f"{len(pending)} open tickets for this vehicle. "
            "Choose the one this weighing completes."
        )
        heading.setWordWrap(True)

        self.table = QTableWidget(len(pending), len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        # Double-click is how an operator in a hurry will use this.
        self.table.doubleClicked.connect(self.accept)

        for row, ticket in enumerate(pending):
            age = ticket.age(now)
            captured = (
                ticket.first_weight_at.strftime("%d-%m-%Y %H:%M")
                if ticket.first_weight_at
                else "unknown"
            )
            values = (
                ticket.ticket_number,
                ticket.party_name,
                ticket.material,
                f"{ticket.first_weight_kg} kg",
                captured,
                describe_age(age),
            )
            stale = age is not None and age > _STALE_AFTER
            for column, text in enumerate(values):
                item = QTableWidgetItem(text)
                if stale:
                    # FR-406: a truck that has been on site since yesterday is
                    # usually the one that was forgotten, and is the likelier
                    # mistake if the operator picks without looking.
                    item.setForeground(Qt.GlobalColor.darkRed)
                self.table.setItem(row, column, item)

        self.table.resizeColumnsToContents()
        self.table.selectRow(0)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Complete this one")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(heading)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.buttons)
        self.setLayout(layout)
        self.table.setFocus()

    @property
    def selected(self) -> PendingTicket | None:
        """The chosen ticket, or None if nothing is selected."""
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._pending[rows[0].row()]
