"""The Settings dialog -- FR-1300 to FR-1305.

Built from ``core.settings_registry`` rather than hand-laid out. Two things
follow from that, both of them requirements:

- FR-1305's missing fields cannot drift back out of the UI. The predecessor's
  dialog omitted the ticket number, every password and the camera preview
  size, so a site that needed them had to edit a JSON file by hand -- or ring
  support, who edited it for them.
- Every bound is enforced once, in the registry, instead of being retyped per
  field and disagreeing with the service that validates the save.

**Decimal settings use a text field, not a spin box.** ``QDoubleSpinBox`` is
backed by a C++ double, and several of these settings are money
(``charges.*``). FR-1603 keeps money in Decimal from end to end; routing it
through a float at the one point a human types it would defeat the rest.
"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from technowb.app_context import AppContext
from technowb.core.permissions import Capability
from technowb.core.settings_registry import (
    SettingError,
    SettingGroup,
    SettingKind,
    SettingSpec,
    group_specs,
)
from technowb.ports.secrets import SecretProtectionUnavailable
from technowb.services.auth import Session
from technowb.services.settings_service import REDACTED

__all__ = ["SettingsDialog"]

log = logging.getLogger(__name__)

_NOTE_STYLE = "color: #4A4A4A; font-size: 11px;"
_ERROR_STYLE = "color: #A3161B; font-weight: 600;"

# A sign, digits, and an optional fractional part. Permissive on purpose --
# the registry's bounds are the real check, and a validator that fights the
# typist mid-number is worse than one that lets them finish.
_DECIMAL_PATTERN = QRegularExpression(r"-?\d{0,9}(\.\d{0,4})?")


class _Editor:
    """One setting's widget, and how to read and write it."""

    def __init__(self, spec: SettingSpec, widget: QWidget) -> None:
        self.spec = spec
        self.widget = widget

    # -- reading ---------------------------------------------------------

    def value(self) -> object:
        widget = self.widget
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        if isinstance(widget, QSpinBox):
            return widget.value()
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText()
        assert isinstance(widget, QLineEdit)
        text = widget.text().strip()
        if self.spec.kind is SettingKind.DECIMAL:
            try:
                return Decimal(text or self.spec.default)
            except InvalidOperation:
                raise SettingError(f"{self.spec.label}: {text!r} is not a number") from None
        return text

    # -- writing ---------------------------------------------------------

    def set_value(self, value: object) -> None:
        widget = self.widget
        if isinstance(widget, QCheckBox):
            widget.setChecked(bool(value))
        elif isinstance(widget, QSpinBox):
            if not isinstance(value, int):
                raise SettingError(f"{self.spec.label}: expected a whole number, got {value!r}")
            widget.setValue(value)
        elif isinstance(widget, QComboBox):
            widget.setCurrentText(str(value))
        elif isinstance(widget, QPlainTextEdit):
            widget.setPlainText(str(value))
        else:
            assert isinstance(widget, QLineEdit)
            widget.setText(str(value))


class SettingsDialog(QDialog):
    """Read and change every setting the product has."""

    def __init__(
        self,
        context: AppContext,
        session: Session,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        # FR-302: checked here, at the point of action, not only by hiding the
        # menu item. The predecessor checked permission in its Settings dialog
        # and nowhere else, so any other route to a setting was unchecked.
        session.require(Capability.CHANGE_SETTINGS)

        self.setWindowTitle("Settings -- technowb")
        self.setModal(True)
        self.resize(760, 620)
        self._context = context
        self._session = session
        self._editors: dict[str, _Editor] = {}
        self._secret_fields: dict[str, QLineEdit] = {}

        self._message = QLabel("")
        self._message.setStyleSheet(_ERROR_STYLE)
        self._message.setWordWrap(True)
        self._message.hide()

        self.tabs = QTabWidget()
        for group in SettingGroup:
            self.tabs.addTab(self._build_tab(group), group.value)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self._save)
        self.buttons.rejected.connect(self.reject)

        self.reset_tab = QPushButton("Restore this tab's defaults")
        self.reset_tab.clicked.connect(self._reset_current_tab)

        footer = QHBoxLayout()
        footer.addWidget(self.reset_tab)
        footer.addStretch(1)
        footer.addWidget(self.buttons)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.tabs, 1)
        layout.addWidget(self._message)
        layout.addLayout(footer)
        self.setLayout(layout)

        self._load()
        self._warn_about_unreadable_secrets()

    # -------------------------------------------------------- building

    def _build_tab(self, group: SettingGroup) -> QWidget:
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        for spec in group_specs(group):
            editor = _Editor(spec, self._widget_for(spec))
            self._editors[spec.key] = editor
            label = QLabel(spec.label)
            if spec.requires_restart:
                label.setText(f"{spec.label} *")
                label.setToolTip("Takes effect after the application is restarted")
            form.addRow(label, editor.widget)
            if spec.note:
                note = QLabel(spec.note)
                note.setStyleSheet(_NOTE_STYLE)
                note.setWordWrap(True)
                form.addRow("", note)

        page = QWidget()
        page.setLayout(form)
        page.setProperty("settings_group", group.value)
        return page

    def _widget_for(self, spec: SettingSpec) -> QWidget:
        match spec.kind:
            case SettingKind.BOOLEAN:
                return QCheckBox()
            case SettingKind.CHOICE:
                combo = QComboBox()
                combo.addItems(spec.choices)
                return combo
            case SettingKind.INTEGER:
                spin = QSpinBox()
                spin.setRange(
                    int(spec.minimum) if spec.minimum is not None else -1_000_000,
                    int(spec.maximum) if spec.maximum is not None else 1_000_000,
                )
                spin.setGroupSeparatorShown(True)
                return spin
            case SettingKind.MULTILINE:
                box = QPlainTextEdit()
                box.setFixedHeight(72)
                return box
            case SettingKind.DECIMAL:
                field = QLineEdit()
                field.setValidator(QRegularExpressionValidator(_DECIMAL_PATTERN, field))
                field.setMaximumWidth(160)
                return field
            case _:
                field = QLineEdit()
                if spec.secret:
                    field.setEchoMode(QLineEdit.EchoMode.Password)
                    self._secret_fields[spec.key] = field
                return field

    # --------------------------------------------------------- loading

    def _load(self) -> None:
        for key, editor in self._editors.items():
            if editor.spec.secret:
                # Never decrypt to populate the dialog. The placeholder says
                # whether a value exists; leaving the field empty on save
                # leaves the stored secret alone.
                field = self._secret_fields[key]
                field.clear()
                field.setPlaceholderText(
                    REDACTED + "  (set -- type to replace)"
                    if self._context.settings.has_secret(key)
                    else "not set"
                )
                continue
            editor.set_value(self._context.settings.get(key))

    def _warn_about_unreadable_secrets(self) -> None:
        """A settings table restored from another PC decrypts nothing.

        Told here rather than discovered when the day-end email fails to send.
        """
        unreadable = self._context.settings.check_secrets()
        if unreadable:
            self._show_message(
                "These stored passwords cannot be read on this PC and must be "
                f"re-entered: {', '.join(unreadable)}"
            )

    # ---------------------------------------------------------- saving

    def _save(self) -> None:
        changes: list[tuple[str, object]] = []
        for key, editor in self._editors.items():
            if editor.spec.secret:
                typed = self._secret_fields[key].text()
                if typed:
                    changes.append((key, typed))
                continue
            try:
                value = editor.value()
            except SettingError as exc:
                self._fail(key, str(exc))
                return
            if value != self._context.settings.get(key):
                changes.append((key, value))

        if not changes:
            self.accept()
            return

        try:
            for key, value in changes:
                self._context.settings.set(self._session, key, value)
        except (SettingError, ValueError) as exc:
            # Nothing is committed, so the whole dialog's worth of changes is
            # rolled back together rather than leaving half of them applied.
            self._context.rollback()
            self._context.settings.reload()
            self._fail(key, str(exc))
            return
        except SecretProtectionUnavailable as exc:
            self._context.rollback()
            self._context.settings.reload()
            self._show_message(f"The password could not be encrypted, so it was not saved: {exc}")
            return

        self._context.commit()
        self._context.refresh_policy()
        if any(self._editors[key].spec.requires_restart for key, _ in changes):
            QMessageBox.information(
                self,
                "Restart needed",
                "Some of these settings -- the serial port and its parameters -- "
                "take effect only after technowb is restarted.",
                QMessageBox.StandardButton.Ok,
            )
        self.accept()

    def _reset_current_tab(self) -> None:
        """FR-1302: back to the documented defaults, by deleting the rows."""
        page = self.tabs.currentWidget()
        group_name = page.property("settings_group")
        group = next(item for item in SettingGroup if item.value == group_name)
        keys = [spec.key for spec in group_specs(group)]

        confirm = QMessageBox.question(
            self,
            "Restore defaults",
            f"Restore the {len(keys)} settings on the {group_name} tab to their "
            "defaults? Stored passwords on this tab will be cleared and must be "
            "re-entered.",
        )
        if confirm != QMessageBox.StandardButton.Yes:
            return

        for key in keys:
            self._context.settings.reset(self._session, key)
        self._context.commit()
        self._load()
        self._show_message(f"The {group_name} tab was restored to its defaults.")

    # --------------------------------------------------------- feedback

    def _fail(self, key: str, message: str) -> None:
        self._show_message(message)
        editor = self._editors.get(key)
        if editor is not None:
            # Move to the offending field rather than leaving the operator to
            # find it across fourteen tabs.
            for index in range(self.tabs.count()):
                if self.tabs.widget(index).property("settings_group") == editor.spec.group.value:
                    self.tabs.setCurrentIndex(index)
                    break
            editor.widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def _show_message(self, text: str) -> None:
        self._message.setText(text)
        self._message.show()

    @property
    def message_text(self) -> str:
        return self._message.text()
