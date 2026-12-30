"""Adding a master -- FR-901's create path.

One dialog for all six masters, showing only the fields that master has. A
form per master would be six forms to keep in step; a single free-text box
would not do, because a party on credit terms needs a limit (FR-1009) and a
product needs its empty-movement flag (FR-909).

What this dialog checks is only what it can see: that a required box is
filled and that a number is a number. Whether the record already exists, and
whether the combination is legal, is the service's to decide -- it is the
only layer that can, and a check duplicated here would eventually disagree
with it.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QVBoxLayout,
    QWidget,
)

from technowb.adapters.db.models import Container, Location, Material, Party, Product, Vehicle
from technowb.services.masters_service import NewMaster

__all__ = ["NewMasterDialog"]

_ERROR_STYLE = "color: #A3161B; font-weight: 600;"
_HINT_STYLE = "color: #4A4A4A;"

#: What the primary box is called, and what it is called in an error.
_PRIMARY: dict[type, tuple[str, str]] = {
    Vehicle: ("Vehicle &number", "A vehicle number is required"),
    Party: ("Party &name", "A party name is required"),
    Product: ("Product &name", "A product name is required"),
    Material: ("Material &name", "A material name is required"),
    Container: ("Container &code", "A container code is required"),
    Location: ("Location &name", "A location name is required"),
}

_CODE_HINT = "Leave the code blank to have one derived from the name."


class NewMasterDialog(QDialog):
    """Collect one new master. ``value`` is None until it is accepted."""

    def __init__(self, model: type, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if model not in _PRIMARY:
            raise ValueError(f"{model.__name__} is not a master this dialog can add")
        self._model = model
        self.value: NewMaster | None = None

        label, self._primary_error = _PRIMARY[model]
        self.setWindowTitle(f"Add {model.__name__.lower()} -- technowb")
        self.setModal(True)

        self.primary = QLineEdit()
        self.code = QLineEdit()
        self.vehicle_type = QLineEdit()
        self.gstin = QLineEdit()
        self.payment_terms = QComboBox()
        self.payment_terms.addItems(("CASH", "CREDIT"))
        self.credit_limit = QLineEdit()
        self.default_rate = QLineEdit()
        self.is_empty_movement = QCheckBox("Counts as an empty movement")
        self.kind = QComboBox()
        self.kind.addItems(("LOADING", "UNLOADING"))

        self._message = QLabel("")
        self._message.setStyleSheet(_ERROR_STYLE)
        self._message.setWordWrap(True)
        self._message.hide()

        form = QFormLayout()
        form.addRow(label, self.primary)
        self._rows(form)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add")
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)
        self.primary.returnPressed.connect(self._submit)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)
        layout.addLayout(form)
        if model in (Party, Product, Material, Location):
            hint = QLabel(_CODE_HINT)
            hint.setStyleSheet(_HINT_STYLE)
            hint.setWordWrap(True)
            layout.addWidget(hint)
        layout.addWidget(self._message)
        layout.addWidget(self.buttons)
        self.setLayout(layout)
        self.primary.setFocus()

    # --------------------------------------------------------- building

    def _rows(self, form: QFormLayout) -> None:
        """The fields this master actually has, and nothing else."""
        model = self._model
        if model is Vehicle:
            form.addRow("Vehicle &type", self.vehicle_type)
            self.vehicle_type.setPlaceholderText("Tipper, trailer, tanker...  (optional)")
            return
        if model is Container:
            return
        if model is Location:
            form.addRow("&Kind", self.kind)
            form.addRow("C&ode", self.code)
            return

        form.addRow("C&ode", self.code)
        if model is Party:
            form.addRow("&GSTIN", self.gstin)
            form.addRow("Payment &terms", self.payment_terms)
            form.addRow("Credit &limit", self.credit_limit)
            self.gstin.setPlaceholderText("optional")
            # FR-1009: a limit is meaningless on cash terms and required on
            # credit, so the box follows the choice rather than sitting there
            # inviting a value that would be discarded.
            self.payment_terms.currentTextChanged.connect(self._follow_terms)
            self._follow_terms(self.payment_terms.currentText())
            return

        form.addRow("Default &rate per tonne", self.default_rate)
        self.default_rate.setPlaceholderText("optional")
        if model is Product:
            # FR-909: the flag that replaces the predecessor's string match
            # on the literal product name "EMPTY" (defect D2).
            form.addRow("", self.is_empty_movement)

    def _follow_terms(self, terms: str) -> None:
        credit = terms.strip().upper() == "CREDIT"
        self.credit_limit.setEnabled(credit)
        self.credit_limit.setPlaceholderText("required on credit terms" if credit else "cash terms")
        if not credit:
            self.credit_limit.clear()

    # ----------------------------------------------------------- submit

    def _submit(self) -> None:
        name = self.primary.text().strip()
        if not name:
            self.show_error(self._primary_error)
            self.primary.setFocus()
            return

        try:
            credit_limit = self._money(self.credit_limit, "credit limit")
            default_rate = self._money(self.default_rate, "default rate")
        except ValueError as exc:
            self.show_error(str(exc))
            return

        self.value = NewMaster(
            name=name,
            code=self.code.text().strip(),
            vehicle_type=self.vehicle_type.text().strip(),
            gstin=self.gstin.text().strip(),
            payment_terms=self.payment_terms.currentText(),
            credit_limit=credit_limit,
            default_rate_per_tonne=default_rate,
            is_empty_movement=self.is_empty_movement.isChecked(),
            kind=self.kind.currentText(),
        )
        self.accept()

    def _money(self, field: QLineEdit, what: str) -> Decimal | None:
        text = field.text().strip()
        if not text:
            return None
        try:
            value = Decimal(text)
        except InvalidOperation:
            raise ValueError(f"The {what} must be a number, not {text!r}") from None
        if value < 0:
            raise ValueError(f"The {what} cannot be negative")
        return value

    def show_error(self, text: str) -> None:
        self._message.setText(text)
        self._message.show()

    @property
    def message_text(self) -> str:
        """For tests, and to repeat on the parent's status line."""
        return self._message.text()
