"""Managing master data -- FR-901 to FR-909.

One tab per master, each the same shape: a list, a rename, an active switch,
a delete that refuses while tickets reference the record, and -- on the
vehicle tab -- the stored tare that makes mode B possible.

The stored tare is the part that matters. It decides what the customer is
charged, so it is Supervisor authority, it is audited with its old and new
values, and it carries an expiry date that the weighment screen honours by
refusing to offer a stale one (FR-905).
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from technowb.adapters.db.models import Container, Location, Material, Party, Product, Vehicle
from technowb.app_context import AppContext
from technowb.core.permissions import Capability
from technowb.services.auth import Session
from technowb.services.masters_service import MasterInUseError, MastersService
from technowb.ui.master_add_dialog import NewMasterDialog

__all__ = ["MastersDialog"]

log = logging.getLogger(__name__)


#: A row on any of the tabs. A union of the concrete models rather than a
#: Protocol: SQLAlchemy declares its columns as `Mapped[int]`, which does not
#: satisfy a Protocol asking for `int`, so a Protocol here narrows to Never
#: and every `isinstance` below becomes unreachable. The union is what makes
#: `record.id` and the Vehicle narrowing genuinely checked.
_MasterRow = Vehicle | Party | Product | Material | Container | Location

_ERROR_STYLE = "color: #A3161B; font-weight: 600;"
_OK_STYLE = "color: #1B6B2F; font-weight: 600;"


@dataclass(frozen=True, slots=True)
class _Tab:
    """One master's tab: what it is called and which columns it shows."""

    title: str
    model: type
    columns: tuple[str, ...]
    rated: bool = False
    tare: bool = False


_TABS: tuple[_Tab, ...] = (
    _Tab(
        "Vehicles", Vehicle, ("Number", "Type", "Stored tare", "Tare valid to", "Status"), tare=True
    ),
    _Tab("Parties", Party, ("Name", "Code", "GSTIN", "Terms", "Status")),
    _Tab("Products", Product, ("Name", "Code", "Default rate", "Status"), rated=True),
    _Tab("Materials", Material, ("Name", "Code", "Default rate", "Status"), rated=True),
    _Tab("Containers", Container, ("Code", "Status")),
    _Tab("Locations", Location, ("Name", "Code", "Kind", "Status")),
)


class MastersDialog(QDialog):
    """Vehicles, parties, products, materials, containers and locations."""

    def __init__(
        self, context: AppContext, session: Session, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        # FR-302, at the point of action rather than by hiding the menu item.
        session.require(Capability.EDIT_MASTERS)

        self.setWindowTitle("Master data -- technowb")
        self.setModal(True)
        self.resize(900, 520)
        self._context = context
        self._session = session
        self._service = MastersService(
            db=context.db,
            audit=context.audit,
            clock=datetime.now,
            tare_validity_days=context.settings.integer("masters.stored_tare_validity_days"),
        )
        self.tables: dict[str, QTableWidget] = {}
        self._rows: dict[str, list[_MasterRow]] = {}

        self._message = QLabel("")
        self._message.setWordWrap(True)
        self._message.hide()

        self.tabs = QTabWidget()
        for tab in _TABS:
            self.tabs.addTab(self._build_tab(tab), tab.title)
        self.tabs.currentChanged.connect(lambda _index: self._refresh_current())

        self.add = QPushButton("&Add...")
        self.rename = QPushButton("&Rename")
        self.toggle_active = QPushButton("&Deactivate")
        self.delete = QPushButton("De&lete")
        self.set_rate = QPushButton("Default ra&te...")
        self.set_tare = QPushButton("Set stored &tare...")
        self.clear_tare = QPushButton("&Clear tare")

        self.add.clicked.connect(self._add)
        self.rename.clicked.connect(self._rename)
        self.toggle_active.clicked.connect(self._toggle_active)
        self.delete.clicked.connect(self._delete)
        self.set_rate.clicked.connect(self._set_rate)
        self.set_tare.clicked.connect(self._set_tare)
        self.clear_tare.clicked.connect(self._clear_tare)

        actions = QHBoxLayout()
        for button in (
            self.add,
            self.rename,
            self.toggle_active,
            self.delete,
            self.set_rate,
            self.set_tare,
            self.clear_tare,
        ):
            button.setMinimumHeight(32)
            actions.addWidget(button)
        actions.addStretch(1)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(actions)
        layout.addWidget(self._message)
        layout.addWidget(close)
        self.setLayout(layout)

        self._refresh_current()

    # -------------------------------------------------------- building

    def _build_tab(self, tab: _Tab) -> QWidget:
        table = QTableWidget(0, len(tab.columns))
        table.setHorizontalHeaderLabels(tab.columns)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.verticalHeader().setVisible(False)
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        table.itemSelectionChanged.connect(self._update_buttons)
        self.tables[tab.title] = table

        page = QWidget()
        page_layout = QVBoxLayout()
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.addWidget(table)
        page.setLayout(page_layout)
        return page

    @property
    def _tab(self) -> _Tab:
        return _TABS[self.tabs.currentIndex()]

    @property
    def table(self) -> QTableWidget:
        """The table of the tab currently showing.

        Public because every action and every test works against "the list
        in front of the operator", which is whichever tab that is.
        """
        return self.tables[self._tab.title]

    # --------------------------------------------------------- listing

    def _refresh_current(self) -> None:
        tab = self._tab
        rows = self._load(tab)
        self._rows[tab.title] = list(rows)

        table = self.table
        table.setRowCount(len(rows))
        for index, record in enumerate(rows):
            for column, text in enumerate(self._cells(tab, record)):
                item = QTableWidgetItem(text)
                if not getattr(record, "active", True):
                    item.setForeground(Qt.GlobalColor.gray)
                table.setItem(index, column, item)
        table.resizeColumnsToContents()
        table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._update_buttons()

    def _load(self, tab: _Tab) -> list[_MasterRow]:
        service = self._service
        loaders: dict[str, Callable[[], list[Any]]] = {
            "Vehicles": service.vehicles,
            "Parties": service.parties,
            "Products": service.products,
            "Materials": service.materials,
            "Containers": service.containers,
            "Locations": service.locations,
        }
        return list(loaders[tab.title]())

    def _cells(self, tab: _Tab, record: _MasterRow) -> tuple[str, ...]:
        status = "Active" if getattr(record, "active", True) else "Inactive"
        if tab.tare:
            tare = self._service.stored_tare(record) if isinstance(record, Vehicle) else None
            expired = tare is not None and not tare.is_valid_on(date.today())
            return (
                str(getattr(record, "number", "")),
                str(getattr(record, "vehicle_type", "") or ""),
                f"{tare.kilograms} kg" if tare else "—",
                (f"{tare.valid_until:%d-%m-%Y}" + (" (expired)" if expired else ""))
                if tare
                else "—",
                status,
            )
        if tab.rated:
            rate = getattr(record, "default_rate_per_tonne", None)
            return (
                str(getattr(record, "name", "")),
                str(getattr(record, "code", "")),
                f"{rate:.2f}" if rate is not None else "—",
                status,
            )
        if tab.model is Party:
            return (
                str(getattr(record, "name", "")),
                str(getattr(record, "code", "")),
                str(getattr(record, "gstin", "") or "—"),
                str(getattr(record, "payment_terms", "")),
                status,
            )
        if tab.model is Location:
            return (
                str(getattr(record, "name", "")),
                str(getattr(record, "code", "")),
                str(getattr(record, "kind", "")),
                status,
            )
        return (str(getattr(record, "code", "")), status)

    def _selected(self) -> _MasterRow | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._rows[self._tab.title][rows[0].row()]

    def _update_buttons(self) -> None:
        tab = self._tab
        record = self._selected()
        has = record is not None
        self.rename.setEnabled(has)
        self.toggle_active.setEnabled(has)
        self.delete.setEnabled(has)
        self.set_rate.setEnabled(has and tab.rated)
        self.set_rate.setVisible(tab.rated)
        self.set_tare.setVisible(tab.tare)
        self.clear_tare.setVisible(tab.tare)
        # FR-904: the tare is Supervisor authority, so an Admin-less
        # Operator who somehow reached this dialog still cannot move it.
        may_tare = self._session.can(Capability.SET_STORED_TARE)
        self.set_tare.setEnabled(has and tab.tare and may_tare)
        self.clear_tare.setEnabled(
            has
            and tab.tare
            and may_tare
            and isinstance(record, Vehicle)
            and self._service.stored_tare(record) is not None
        )
        if record is not None:
            self.toggle_active.setText(
                "&Deactivate" if getattr(record, "active", True) else "Reac&tivate"
            )

    # --------------------------------------------------------- actions

    def _add(self) -> None:
        """FR-901. The way a new customer, product or material gets in.

        Auto-creation on the weighment screen (FR-902) is off by default for
        parties, products and materials so that a mistyped name cannot become
        a permanent row -- which left no way in at all until this existed
        (defect D32).
        """
        dialog = NewMasterDialog(self._tab.model, self)
        if dialog.exec() != QDialog.DialogCode.Accepted or dialog.value is None:
            return
        new = dialog.value
        self._attempt(
            lambda: self._service.create(self._session, self._tab.model, new),
            success=f"Added {new.name.strip()}.",
        )

    def _rename(self) -> None:
        record = self._selected()
        if record is None:
            return
        current = str(getattr(record, "number", None) or getattr(record, "name", "") or "")
        new_name, ok = QInputDialog.getText(
            self, "Rename", f"New name for {current}:", text=current
        )
        if not ok:
            return
        self._attempt(
            lambda: self._service.rename(
                self._session,
                self._tab.model,
                record.id,
                new_name,
            ),
            success=f"Renamed to {new_name.strip()}.",
        )

    def _toggle_active(self) -> None:
        record = self._selected()
        if record is None:
            return
        active = not getattr(record, "active", True)
        self._attempt(
            lambda: self._service.set_active(
                self._session,
                self._tab.model,
                record.id,
                active=active,
            ),
            success=f"{'Reactivated' if active else 'Deactivated'}.",
        )

    def _delete(self) -> None:
        record = self._selected()
        if record is None:
            return
        confirm = QMessageBox.question(
            self,
            "Delete master",
            "Delete this record permanently?\n\nOnly possible while no ticket "
            "references it. Otherwise deactivate it instead.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self._attempt(
            lambda: self._service.delete(self._session, self._tab.model, record.id),
            success="Deleted.",
        )

    def _set_rate(self) -> None:
        record = self._selected()
        if record is None:
            return
        text, ok = QInputDialog.getText(self, "Default rate", "Rate per tonne (blank to clear):")
        if not ok:
            return
        try:
            rate = Decimal(text.strip()) if text.strip() else None
        except InvalidOperation:
            self._show(f"{text!r} is not a number.", ok=False)
            return
        self._attempt(
            lambda: self._service.set_default_rate(
                self._session,
                self._tab.model,
                record.id,
                rate,
            ),
            success="Default rate updated.",
        )

    def _selected_vehicle(self) -> Vehicle | None:
        """The selected row, when it is genuinely a vehicle.

        The tare buttons are only visible on the Vehicles tab, but that is
        presentation; this is what makes it true for the type checker and
        for any later tab that reuses them.
        """
        record = self._selected()
        return record if isinstance(record, Vehicle) else None

    def _set_tare(self) -> None:
        """FR-904. Supervisor authority, audited, with its provenance."""
        record = self._selected_vehicle()
        if record is None:
            return
        kilograms, ok = QInputDialog.getInt(
            self,
            "Stored tare",
            f"Empty weight for {getattr(record, 'number', '')} in kg.\n\n"
            "This decides what the customer is charged on every stored-tare "
            "weighment, so it is recorded with your name and the date.",
            value=getattr(record, "stored_tare_kg", 0) or 0,
            minValue=1,
            maxValue=200_000,
        )
        if not ok:
            return
        self._attempt(
            lambda: self._service.set_stored_tare(self._session, record, kilograms=kilograms),
            success=f"Stored tare set to {kilograms} kg.",
        )

    def _clear_tare(self) -> None:
        record = self._selected_vehicle()
        if record is None:
            return
        self._attempt(
            lambda: self._service.clear_stored_tare(self._session, record),
            success="Stored tare cleared. This vehicle now needs a two-visit weighment.",
        )

    # -------------------------------------------------------- plumbing

    def _attempt(self, action: object, *, success: str) -> None:
        """Run one action, commit it, and report whichever way it went."""
        try:
            action()  # type: ignore[operator]
        except (MasterInUseError, PermissionError, ValueError, LookupError) as exc:
            self._context.rollback()
            self._show(str(exc), ok=False)
            self._refresh_current()
            return
        self._context.commit()
        self._show(success, ok=True)
        self._refresh_current()

    def _show(self, text: str, *, ok: bool) -> None:
        self._message.setText(text)
        self._message.setStyleSheet(_OK_STYLE if ok else _ERROR_STYLE)
        self._message.show()

    @property
    def message_text(self) -> str:
        return self._message.text()
