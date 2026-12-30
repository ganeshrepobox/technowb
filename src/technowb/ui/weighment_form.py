"""The bill entry form.

Cabin ergonomics are requirements here, not polish:

- **NFR-302: Enter advances to the next field.** Cabin staff work almost
  entirely by keyboard with a queue of trucks waiting. Kept from the
  predecessor (K9), which got this right.
- **NFR-301: weight fields at ~26 pt bold**, readable at a glance (K10).
- **FR-607/K11: everything is forced UPPERCASE** on the text fields, which
  stops master entries differing only by case.
- **FR-608: Movement, Load/Unload and Payment mode start with no selection**
  on every ticket. A remembered Sales/Purchase flag silently mislabels the
  next transaction, so the predecessor's deliberate policy is kept.

The form holds no business rules. It reads and writes ``TicketDraft`` and
asks the service what is permitted.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from enum import StrEnum

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from technowb.core.calculations import CalculationError, round_kg
from technowb.core.types import LoadUnload, Movement, PaymentMode
from technowb.services.weighment_service import WeighmentService

__all__ = ["WeighmentForm"]

_WEIGHT_STYLE = "font-size: 26pt; font-weight: 700; padding: 2px 6px;"
_READONLY_STYLE = "font-size: 26pt; font-weight: 700; padding: 2px 6px; background: #EFEFEF;"
# NFR-303 / K10: a fixed label column so the two field columns line up.
_LABEL_WIDTH = 130


class _UpperLineEdit(QLineEdit):
    """A text field that forces uppercase and advances on Enter.

    Uppercase is applied on a text change rather than by an input mask, so a
    paste is normalised too -- the predecessor used write-traces for the same
    reason (K11).
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.textChanged.connect(self._force_upper)

    def _force_upper(self, text: str) -> None:
        upper = text.upper()
        if upper != text:
            position = self.cursorPosition()
            self.blockSignals(True)
            self.setText(upper)
            self.blockSignals(False)
            self.setCursorPosition(position)

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802 -- Qt's name
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.focusNextChild()
            return
        super().keyPressEvent(event)


class WeighmentForm(QWidget):
    """Captures everything a ticket records -- docs/REQUIREMENTS.md §6.1."""

    changed = Signal()

    def __init__(self, service: WeighmentService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._service = service
        self._enum_classes: dict[QComboBox, type[StrEnum]] = {}
        self._build()
        self._wire()
        self.reset()

    # ----------------------------------------------------------- building

    def _build(self) -> None:
        self.ticket_number = QLineEdit()
        self.ticket_number.setReadOnly(True)  # FR-703: never editable
        self.vehicle_number = _UpperLineEdit()
        self.party = _UpperLineEdit()
        self.product = _UpperLineEdit()
        self.material = _UpperLineEdit()
        self.container_no = _UpperLineEdit()
        self.load_location = _UpperLineEdit()
        self.unload_location = _UpperLineEdit()
        self.transporter = _UpperLineEdit()
        self.driver_name = _UpperLineEdit()

        # The seven fields the predecessor saved, printed and reported on while
        # having no input control for any of them (defect D2).
        self.movement = self._enum_combo(Movement)
        self.load_unload = self._enum_combo(LoadUnload)
        self.payment_mode = self._enum_combo(PaymentMode)
        self.rate_per_tonne = QLineEdit()

        self.first_weight = QLineEdit()
        self.second_weight = QLineEdit()
        self.net_weight = QLineEdit()
        for field in (self.first_weight, self.second_weight, self.net_weight):
            field.setStyleSheet(_WEIGHT_STYLE)
            field.setAlignment(Qt.AlignmentFlag.AlignRight)
        # FR-411: derived and read-only. Never directly editable.
        self.net_weight.setReadOnly(True)
        self.net_weight.setStyleSheet(_READONLY_STYLE)
        # FR-514: manual entry needs Supervisor authority, so the weight
        # fields start read-only and are unlocked only by that flow.
        self.first_weight.setReadOnly(True)
        self.second_weight.setReadOnly(True)

        self.weighment_charge = QLineEdit()
        self.weighment_charge.setStyleSheet(_WEIGHT_STYLE)
        self.weighment_charge.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.total_payable = QLineEdit()
        self.total_payable.setReadOnly(True)
        self.total_payable.setStyleSheet(_READONLY_STYLE)
        self.total_payable.setAlignment(Qt.AlignmentFlag.AlignRight)

        layout = QVBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self._details_box())
        layout.addWidget(self._weights_box())
        layout.addWidget(self._charges_box())
        layout.addStretch(1)
        self.setLayout(layout)

    def _enum_combo(self, enum: type[StrEnum]) -> QComboBox:
        """A combo starting on no selection -- FR-608.

        The enum CLASS is remembered on the widget and the member is looked up
        on read, rather than stashing the member in ``userData``. Qt silently
        converts a StrEnum member to a plain ``str`` on the way in, so
        ``currentData() is PaymentMode.CASH`` is False while ``==`` is True --
        a trap that would surface as a mysterious mismatch somewhere far from
        here.
        """
        combo = QComboBox()
        combo.addItem("", userData=None)
        for member in enum:
            combo.addItem(member.value, userData=member.value)
        combo.setProperty("enumClass", enum.__name__)
        self._enum_classes[combo] = enum
        return combo

    def selected(self, combo: QComboBox) -> StrEnum | None:
        """The enum member a combo is on, or None for no selection."""
        value = combo.currentData()
        if value is None:
            return None
        enum = self._enum_classes[combo]
        return enum(value)

    def selected_payment_mode(self) -> PaymentMode | None:
        """Typed accessor, so callers get PaymentMode rather than StrEnum."""
        value = self.payment_mode.currentData()
        return None if value is None else PaymentMode(value)

    def selected_movement(self) -> Movement | None:
        value = self.movement.currentData()
        return None if value is None else Movement(value)

    def selected_load_unload(self) -> LoadUnload | None:
        value = self.load_unload.currentData()
        return None if value is None else LoadUnload(value)

    def _labelled(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setFixedWidth(_LABEL_WIDTH)
        label.setStyleSheet("font-weight: 600;")
        return label

    def _details_box(self) -> QGroupBox:
        box = QGroupBox("Bill Details")
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(6)

        rows = [
            ("Ticket No", self.ticket_number, "Vehicle No", self.vehicle_number),
            ("Customer", self.party, "Transporter", self.transporter),
            ("Product", self.product, "Material", self.material),
            ("Container No", self.container_no, "Driver", self.driver_name),
            ("Load Location", self.load_location, "Unload Location", self.unload_location),
            ("Movement", self.movement, "Load / Unload", self.load_unload),
            ("Payment Mode", self.payment_mode, "Rate / tonne", self.rate_per_tonne),
        ]
        for row, (left_label, left_widget, right_label, right_widget) in enumerate(rows):
            grid.addWidget(self._labelled(left_label), row, 0)
            grid.addWidget(left_widget, row, 1)
            grid.addWidget(self._labelled(right_label), row, 2)
            grid.addWidget(right_widget, row, 3)

        box.setLayout(grid)
        return box

    def _weights_box(self) -> QGroupBox:
        box = QGroupBox("Weights (kg)")
        form = QFormLayout()
        form.addRow(self._labelled("First Weight"), self.first_weight)
        form.addRow(self._labelled("Second Weight"), self.second_weight)
        form.addRow(self._labelled("Net Weight"), self.net_weight)
        box.setLayout(form)
        return box

    def _charges_box(self) -> QGroupBox:
        box = QGroupBox("Charges")
        form = QFormLayout()
        form.addRow(self._labelled("Weighment Charge"), self.weighment_charge)
        form.addRow(self._labelled("Total Payable"), self.total_payable)
        box.setLayout(form)
        return box

    # ------------------------------------------------------------- wiring

    def _wire(self) -> None:
        for widget in (
            self.vehicle_number,
            self.party,
            self.product,
            self.material,
            self.container_no,
            self.load_location,
            self.unload_location,
            self.transporter,
            self.driver_name,
            self.rate_per_tonne,
            self.weighment_charge,
            # Read-only until FR-514 authorisation unlocks them, and ignored
            # by `_push_to_draft` until then -- but connected from the start,
            # because a connection made later would miss the first keystroke.
            self.first_weight,
            self.second_weight,
        ):
            widget.textChanged.connect(self._push_to_draft)
        for combo in (self.movement, self.load_unload, self.payment_mode):
            combo.currentIndexChanged.connect(self._push_to_draft)

    def _push_to_draft(self) -> None:
        """Copy the form into the draft, then refresh the derived fields.

        One direction only. The draft is the single source of truth; nothing
        reads a value back out of a widget to decide anything.
        """
        draft = self._service.draft
        draft.vehicle_number = self.vehicle_number.text()
        draft.weighment_charge = self.weighment_charge.text() or None
        draft.rate_per_tonne = self.rate_per_tonne.text() or None
        draft.payment_mode = self.selected_payment_mode()

        # The descriptive fields. Previously these never left their widgets,
        # which meant the save had nothing to write and FR-600's mandatory
        # check -- which reads `mandatory_fields` -- could never fire for any
        # of them.
        draft.party = self.party.text()
        draft.product = self.product.text()
        draft.material = self.material.text()
        draft.container_no = self.container_no.text()
        draft.load_location = self.load_location.text()
        draft.unload_location = self.unload_location.text()
        draft.transporter = self.transporter.text()
        draft.driver_name = self.driver_name.text()
        draft.movement = self.selected_movement()
        draft.load_unload = self.selected_load_unload()
        # FR-514. Only while a Supervisor has authorised it: the rest of the
        # time these boxes are read-only and the draft's weights belong to
        # the indicator, and a push from here would let a stale widget
        # overwrite a captured reading.
        if self._service.manual_weight_authorised:
            draft.first_weight = _kilograms(self.first_weight.text())
            draft.second_weight = _kilograms(self.second_weight.text())
        self._service.refresh_mandatory_fields()

        self.refresh_derived()
        self.changed.emit()

    # ----------------------------------------------------------- refresh

    def refresh_derived(self) -> None:
        """Recompute net weight and the total -- FR-411."""
        net = self._service.net_weight()
        self.net_weight.setText("" if net is None else str(net))

        breakdown = self._service.charge_breakdown()
        if breakdown is None:
            self.total_payable.setText("")
        else:
            _taxable, _gst, total = breakdown
            self.total_payable.setText(f"{total:.2f}")

    def show_weights(self) -> None:
        """Mirror the captured weights from the draft onto the form.

        Signals are blocked for the write: these boxes now push back into the
        draft while manual entry is authorised, and echoing a captured
        reading straight back through that path is at best wasted work and at
        worst a loop.
        """
        draft = self._service.draft
        for widget, value in (
            (self.first_weight, draft.first_weight),
            (self.second_weight, draft.second_weight),
        ):
            widget.blockSignals(True)
            widget.setText("" if value is None else str(value))
            widget.blockSignals(False)
        self.refresh_derived()

    def apply_restored(self) -> None:
        """Repopulate from a resumed pending ticket -- FR-400."""
        pending = self._service.restored
        if pending is None:
            return
        self.ticket_number.setText(pending.ticket_number)
        self.vehicle_number.setText(pending.vehicle_number)
        self.party.setText(pending.party_name)
        self.product.setText(pending.product)
        self.material.setText(pending.material)
        self.container_no.setText(pending.container_no)
        self.load_location.setText(pending.load_location)
        self.unload_location.setText(pending.unload_location)
        self.transporter.setText(pending.transporter)

        # The rest of FR-400's "full ticket". These were omitted, so the
        # driver, the movement, the load/unload direction, the payment mode
        # and the money came back blank -- which is the predecessor's defect
        # with a shorter list.
        self.driver_name.setText(pending.driver_name)
        if pending.movement is not None:
            self.movement.setCurrentText(pending.movement.value)
        if pending.load_unload is not None:
            self.load_unload.setCurrentText(pending.load_unload.value)
        if pending.payment_mode is not None:
            self.payment_mode.setCurrentText(pending.payment_mode.value)
        if pending.rate_per_tonne is not None:
            self.rate_per_tonne.setText(f"{pending.rate_per_tonne:.2f}")
        if pending.weighment_charge is not None:
            self.weighment_charge.setText(f"{pending.weighment_charge:.2f}")

        self.show_weights()

    def set_manual_entry_allowed(self, allowed: bool) -> None:
        """Unlock the weight fields after Supervisor authorisation (FR-514).

        Net stays read-only regardless -- it is derived, never typed.
        """
        self.first_weight.setReadOnly(not allowed)
        self.second_weight.setReadOnly(not allowed)
        style = _WEIGHT_STYLE if allowed else _READONLY_STYLE
        self.first_weight.setStyleSheet(style)
        self.second_weight.setStyleSheet(style)

    def reset(self) -> None:
        """Clear for a new ticket -- FR-608."""
        for widget in (
            self.ticket_number,
            self.vehicle_number,
            self.party,
            self.product,
            self.material,
            self.container_no,
            self.load_location,
            self.unload_location,
            self.transporter,
            self.driver_name,
            self.rate_per_tonne,
            self.first_weight,
            self.second_weight,
            self.net_weight,
            self.weighment_charge,
            self.total_payable,
        ):
            widget.blockSignals(True)
            widget.clear()
            widget.blockSignals(False)
        for combo in (self.movement, self.load_unload, self.payment_mode):
            combo.blockSignals(True)
            combo.setCurrentIndex(0)
            combo.blockSignals(False)
        self.set_manual_entry_allowed(False)

    # ------------------------------------------------------- introspection

    def manual_weights(self) -> tuple[Decimal | None, Decimal | None]:
        """Whatever has been typed into the weight fields, for FR-518.

        A manually entered weight is validated the same way a captured one is;
        the predecessor's bypassed every range check (AS-IS §A4.6).
        """

        def parse(text: str) -> Decimal | None:
            text = text.strip()
            if not text:
                return None
            try:
                return Decimal(text)
            except InvalidOperation:
                return None

        return parse(self.first_weight.text()), parse(self.second_weight.text())


def _kilograms(text: str) -> int | None:
    """A typed weight as whole kilograms, or None while it is not a number.

    Rounded half-up exactly as a captured reading is (BR-415), so a weight
    that was typed and a weight that was read off the indicator are the same
    kind of value by the time anything downstream sees them -- which is what
    lets FR-518's range checks apply to both without knowing the difference.

    An unparseable box is None rather than an error: the operator is still
    typing, and a validation message on every keystroke is noise. The save
    refuses a missing weight through FR-600 like any other blank field.
    """
    text = text.strip()
    if not text:
        return None
    try:
        return round_kg(text)
    except CalculationError:
        return None
