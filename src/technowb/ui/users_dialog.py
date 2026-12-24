"""User administration -- FR-1400.

The screen the owner uses to add the operators, change a role, disable
somebody who has left, reset a forgotten password and clear a lockout.

Every action here goes through ``UserService``, which holds the policy -- the
last-Admin guard above all -- so this dialog never decides who may do what.
The refusals are shown verbatim, because the reason matters: "you cannot
disable the only Admin, create another first" is actionable in a way that a
greyed-out button is not.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from technowb.app_context import AppContext
from technowb.core.permissions import Capability, Role
from technowb.services.auth import Session, UserRecord
from technowb.services.user_service import UserAdminError

__all__ = ["NewUserDialog", "UsersDialog"]

log = logging.getLogger(__name__)

_ERROR_STYLE = "color: #A3161B; font-weight: 600;"
_OK_STYLE = "color: #1B6B2F; font-weight: 600;"

_COLUMNS = ("User name", "Full name", "Role", "Status")


class NewUserDialog(QDialog):
    """Collect the details for a new account."""

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add user")
        self.setModal(True)

        self.username = QLineEdit()
        self.full_name = QLineEdit()
        self.role = QComboBox()
        for role in Role:
            # The value is stored explicitly: Qt converts a StrEnum to a plain
            # str in userData, so `currentData() is Role.ADMIN` is False while
            # `==` is True -- a trap worth not leaving lying around.
            self.role.addItem(role.value, role.value)
        self.role.setCurrentText(Role.OPERATOR.value)
        self.password = QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)

        self._message = QLabel("")
        self._message.setStyleSheet(_ERROR_STYLE)
        self._message.setWordWrap(True)
        self._message.hide()

        form = QFormLayout()
        form.addRow("&User name", self.username)
        form.addRow("&Full name", self.full_name)
        form.addRow("&Role", self.role)
        form.addRow("&Password", self.password)
        form.addRow("&Confirm", self.confirm)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._submit)
        buttons.rejected.connect(self.reject)
        self.buttons = buttons

        hint = QLabel(
            "The new account must choose its own password at first sign-in, "
            f"so the one typed here is temporary. At least "
            f"{context.password_policy().minimum_length} characters."
        )
        hint.setStyleSheet("color: #4A4A4A;")
        hint.setWordWrap(True)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)
        layout.addWidget(hint)
        layout.addLayout(form)
        layout.addWidget(self._message)
        layout.addWidget(buttons)
        self.setLayout(layout)
        self.username.setFocus()

    @property
    def selected_role(self) -> Role:
        return Role(self.role.currentData())

    @property
    def message_text(self) -> str:
        return self._message.text()

    def _submit(self) -> None:
        if not self.username.text().strip():
            self._fail("Enter a user name")
            return
        if not self.full_name.text().strip():
            self._fail("Enter the full name -- it is what the audit log shows")
            return
        if self.password.text() != self.confirm.text():
            self._fail("The two passwords do not match")
            self.confirm.clear()
            return
        self.accept()

    def _fail(self, text: str) -> None:
        self._message.setText(text)
        self._message.show()


class UsersDialog(QDialog):
    """List and manage accounts -- FR-1400."""

    def __init__(
        self,
        context: AppContext,
        session: Session,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        # FR-302, at the point of action.
        session.require(Capability.MANAGE_USERS)

        self.setWindowTitle("Users -- technowb")
        self.setModal(True)
        self.resize(720, 440)
        self._context = context
        self._session = session
        self._records: list[UserRecord] = []

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)

        self._message = QLabel("")
        self._message.setWordWrap(True)
        self._message.hide()

        self.add = QPushButton("&Add user")
        self.rename = QPushButton("&Rename")
        self.change_role = QPushButton("Change r&ole")
        self.reset_password = QPushButton("Reset &password")
        self.unlock = QPushButton("&Unlock")
        self.toggle_active = QPushButton("&Disable")

        self.add.clicked.connect(self._add_user)
        self.rename.clicked.connect(self._rename)
        self.change_role.clicked.connect(self._change_role)
        self.reset_password.clicked.connect(self._reset_password)
        self.unlock.clicked.connect(self._unlock)
        self.toggle_active.clicked.connect(self._toggle_active)

        actions = QVBoxLayout()
        for button in (
            self.add,
            self.rename,
            self.change_role,
            self.reset_password,
            self.unlock,
            self.toggle_active,
        ):
            button.setMinimumHeight(32)
            actions.addWidget(button)
        actions.addStretch(1)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)

        body = QHBoxLayout()
        body.addWidget(self.table, 1)
        body.addLayout(actions)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addLayout(body, 1)
        layout.addWidget(self._message)
        layout.addWidget(close)
        self.setLayout(layout)

        self.refresh()

    # --------------------------------------------------------- listing

    def refresh(self) -> None:
        self._records = self._context.user_service.list_users(self._session)
        self.table.setRowCount(len(self._records))
        for row, record in enumerate(self._records):
            # Most-blocking first: an account that cannot sign in at all must
            # not be described by a lesser condition.
            if not record.active:
                status = "Disabled"
            elif record.locked_until is not None:
                status = "Locked"
            elif record.must_change_password:
                status = "Must change password"
            else:
                status = "Active"
            for column, text in enumerate(
                (record.username, record.full_name, record.role.value, status)
            ):
                item = QTableWidgetItem(text)
                if not record.active:
                    item.setForeground(Qt.GlobalColor.gray)
                self.table.setItem(row, column, item)
        self.table.resizeColumnsToContents()
        self._update_buttons()

    def _selected(self) -> UserRecord | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._records[rows[0].row()]

    def _update_buttons(self) -> None:
        record = self._selected()
        has_selection = record is not None
        for button in (self.rename, self.change_role, self.reset_password, self.toggle_active):
            button.setEnabled(has_selection)
        self.unlock.setEnabled(
            has_selection
            and record is not None
            and (record.locked_until is not None or record.failed_attempts > 0)
        )
        if record is not None:
            self.toggle_active.setText("&Enable" if not record.active else "&Disable")

    # --------------------------------------------------------- actions

    def _add_user(self) -> None:
        dialog = NewUserDialog(self._context, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self._attempt(
            lambda: self._context.user_service.create_user(
                self._session,
                username=dialog.username.text(),
                full_name=dialog.full_name.text(),
                role=dialog.selected_role,
                password=dialog.password.text(),
            ),
            success=f"Added {dialog.username.text().strip().lower()}.",
        )

    def _rename(self) -> None:
        record = self._selected()
        if record is None or record.id is None:
            return
        name, ok = QInputDialog.getText(
            self, "Rename", f"Full name for {record.username}:", text=record.full_name
        )
        if not ok:
            return
        user_id = record.id
        self._attempt(
            lambda: self._context.user_service.rename(self._session, user_id, name),
            success=f"Renamed {record.username}.",
        )

    def _change_role(self) -> None:
        record = self._selected()
        if record is None or record.id is None:
            return
        roles = [role.value for role in Role]
        choice, ok = QInputDialog.getItem(
            self,
            "Change role",
            f"Role for {record.username}:",
            roles,
            roles.index(record.role.value),
            False,
        )
        if not ok:
            return
        user_id = record.id
        self._attempt(
            lambda: self._context.user_service.change_role(self._session, user_id, Role(choice)),
            success=f"{record.username} is now {choice}.",
        )

    def _reset_password(self) -> None:
        """FR-1402. Deliberate, attributed and audited -- unlike D15."""
        record = self._selected()
        if record is None or record.id is None:
            return
        password, ok = QInputDialog.getText(
            self,
            "Reset password",
            f"Temporary password for {record.username}.\n"
            "They must change it at their next sign-in.",
            QLineEdit.EchoMode.Password,
        )
        if not ok:
            return
        user_id = record.id
        self._attempt(
            lambda: self._context.user_service.reset_password(self._session, user_id, password),
            success=f"Password reset for {record.username}. Tell them the temporary password "
            "in person, not in writing.",
        )

    def _unlock(self) -> None:
        record = self._selected()
        if record is None or record.id is None:
            return
        user_id = record.id
        self._attempt(
            lambda: self._context.user_service.unlock(self._session, user_id),
            success=f"{record.username} can sign in again.",
        )

    def _toggle_active(self) -> None:
        record = self._selected()
        if record is None or record.id is None:
            return
        activating = not record.active
        if not activating:
            confirm = QMessageBox.question(
                self,
                "Disable user",
                f"Disable {record.full_name} ({record.username})?\n\n"
                "The account is kept so the audit log still names them; they "
                "simply cannot sign in.",
            )
            if confirm != QMessageBox.StandardButton.Yes:
                return
        user_id = record.id
        self._attempt(
            lambda: self._context.user_service.set_active(
                self._session, user_id=user_id, active=activating
            ),
            success=f"{record.username} is now {'enabled' if activating else 'disabled'}.",
        )

    # -------------------------------------------------------- plumbing

    def _attempt(self, action: object, *, success: str) -> None:
        """Run one action, commit it, and report whichever way it went.

        A refusal rolls back, so a half-applied change cannot survive -- and
        the message is the service's own words, which say what to do next.
        """
        try:
            action()  # type: ignore[operator]
        except (UserAdminError, PermissionError, ValueError) as exc:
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
