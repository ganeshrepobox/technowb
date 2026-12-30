"""Asking why -- FR-1201.

A cancellation reason is mandatory, chosen from a list with room for a note.
A free-text box alone gets "x" typed into it by an operator in a hurry; a
list alone cannot describe the case nobody anticipated. Both, with the list
first, is what makes the audit report readable a year later.

The suggested reasons are FR-1201's own.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

__all__ = ["MANUAL_WEIGHT_REASONS", "CancelReasonDialog"]

#: FR-1201's suggested defaults. "Other" is last and requires the note.
REASONS: tuple[str, ...] = (
    "Wrong party",
    "Wrong vehicle",
    "Wrong material",
    "Weight error",
    "Duplicate ticket",
    "Customer cancelled",
    "Test ticket",
    "Other",
)

#: FR-515's own list, for a weight typed instead of weighed. Different
#: reasons entirely from a cancellation: these are about why the indicator
#: could not be used, which is what a disputed ticket turns on a year later.
MANUAL_WEIGHT_REASONS: tuple[str, ...] = (
    "Indicator not responding",
    "Indicator reading implausible",
    "Platform obstructed",
    "Weighed on another weighbridge",
    "Correcting a mis-keyed weight",
    "Other",
)

_OTHER = "Other"
_ERROR_STYLE = "color: #A3161B; font-weight: 600;"


class CancelReasonDialog(QDialog):
    """Collect a reason, and refuse to return without one."""

    def __init__(
        self,
        title: str,
        prompt: str,
        parent: QWidget | None = None,
        *,
        reasons: tuple[str, ...] = REASONS,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.resize(480, 300)

        heading = QLabel(prompt)
        heading.setWordWrap(True)

        self.reason = QComboBox()
        self.reason.addItems(reasons)

        self.note = QPlainTextEdit()
        self.note.setPlaceholderText("Add a note (required if the reason is 'Other')")
        self.note.setFixedHeight(90)

        self._message = QLabel("")
        self._message.setStyleSheet(_ERROR_STYLE)
        self._message.setWordWrap(True)
        self._message.hide()

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Confirm")
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)
        layout.addWidget(heading)
        layout.addWidget(QLabel("Reason"))
        layout.addWidget(self.reason)
        layout.addWidget(self.note)
        layout.addWidget(self._message)
        layout.addWidget(self.buttons)
        self.setLayout(layout)
        self.reason.setFocus()

    @property
    def text(self) -> str:
        """The reason as it will be stored and reported."""
        chosen = self.reason.currentText()
        note = self.note.toPlainText().strip()
        if chosen == _OTHER:
            return note
        return f"{chosen} -- {note}" if note else chosen

    @property
    def message_text(self) -> str:
        return self._message.text()

    def _submit(self) -> None:
        if self.reason.currentText() == _OTHER and not self.note.toPlainText().strip():
            # "Other" with no note is the blank reason FR-1201 forbids,
            # wearing a label.
            self._message.setText("Describe the reason -- 'Other' on its own says nothing.")
            self._message.show()
            self.note.setFocus()
            return
        self.accept()

    @classmethod
    def ask(
        cls,
        parent: QWidget | None,
        *,
        title: str,
        prompt: str,
        reasons: tuple[str, ...] = REASONS,
    ) -> str | None:
        """Run the dialog. Returns the reason, or None if it was cancelled."""
        dialog = cls(title, prompt, parent, reasons=reasons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.text
