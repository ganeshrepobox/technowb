"""Sign-in, first run, and changing a password -- FR-1403 to FR-1405.

These dialogs hold no policy. They collect what the operator types, hand it
to ``AppContext``, and render whatever came back -- which is why the lockout
rules, the audit entries and the password policy are all tested without Qt.

NFR-303 applies here as much as on the weighment screen: a cabin operator
works by keyboard. Enter submits, focus starts in the first empty field, and
nothing needs the mouse.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from technowb.app_context import AppContext
from technowb.core.permissions import Capability
from technowb.services.auth import AuthenticationError, Session
from technowb.services.user_service import UserAdminError

__all__ = [
    "ChangePasswordDialog",
    "FirstRunDialog",
    "LoginDialog",
    "authorise",
    "sign_in",
]

log = logging.getLogger(__name__)

_ERROR_STYLE = "color: #A3161B; font-weight: 600;"
_HINT_STYLE = "color: #4A4A4A;"


class _CredentialDialog(QDialog):
    """Shared chrome: a message line, a form, and OK/Cancel."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)

        self._message = QLabel("")
        self._message.setStyleSheet(_ERROR_STYLE)
        self._message.setWordWrap(True)
        self._message.hide()

        self.form = QFormLayout()
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignRight)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self._submit)
        self.buttons.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        self._layout = layout
        self.setLayout(layout)

    def _assemble(self, hint: str = "") -> None:
        """Called by subclasses once their fields are built."""
        if hint:
            label = QLabel(hint)
            label.setStyleSheet(_HINT_STYLE)
            label.setWordWrap(True)
            self._layout.addWidget(label)
        self._layout.addLayout(self.form)
        self._layout.addWidget(self._message)
        self._layout.addWidget(self.buttons)

    def _password_field(self) -> QLineEdit:
        field = QLineEdit()
        field.setEchoMode(QLineEdit.EchoMode.Password)
        # Enter anywhere in the form submits, rather than only on the button.
        field.returnPressed.connect(self._submit)
        return field

    def show_error(self, text: str) -> None:
        self._message.setText(text)
        self._message.setStyleSheet(_ERROR_STYLE)
        self._message.show()

    @property
    def message_text(self) -> str:
        """For tests, and for the window to repeat on the status bar."""
        return self._message.text()

    def _submit(self) -> None:  # pragma: no cover - overridden
        raise NotImplementedError


class LoginDialog(_CredentialDialog):
    """Sign in -- FR-1405.

    Every ticket records its operator and every override records its
    approver, which is only true if the person at the keyboard is known. The
    predecessor had one shared ``CUSTOMER`` login, so its records named
    nobody (AS-IS §A7.2).
    """

    def __init__(
        self,
        context: AppContext,
        parent: QWidget | None = None,
        *,
        title: str = "Sign in -- technowb",
        hint: str = "",
    ) -> None:
        super().__init__(title, parent)
        self._context = context
        self.session: Session | None = None

        self.username = QLineEdit()
        self.username.returnPressed.connect(self._submit)
        self.password = self._password_field()

        self.form.addRow("&User name", self.username)
        self.form.addRow("&Password", self.password)
        self._assemble(hint)
        self.username.setFocus()

    def _submit(self) -> None:
        username = self.username.text().strip()
        if not username:
            self.show_error("Enter your user name")
            self.username.setFocus()
            return
        if not self.password.text():
            self.show_error("Enter your password")
            self.password.setFocus()
            return

        try:
            self.session = self._context.sign_in(username, self.password.text())
        except AuthenticationError as exc:
            # The message is whatever the service decided: deliberately the
            # same for an unknown user as for a wrong password, and specific
            # for a lockout, which the operator can act on.
            self.show_error(str(exc))
            self.password.clear()
            self.password.setFocus()
            return
        self.accept()


class FirstRunDialog(_CredentialDialog):
    """Create the owner's Admin account on a fresh install.

    The product ships with no account at all. This is the alternative to a
    default password printed in the manual, which would be a working
    credential at every site that never changed it.
    """

    def __init__(self, context: AppContext, parent: QWidget | None = None) -> None:
        super().__init__("Welcome to technowb -- create the Admin account", parent)
        self._context = context

        self.username = QLineEdit("admin")
        self.full_name = QLineEdit()
        self.password = self._password_field()
        self.confirm = self._password_field()

        self.form.addRow("&User name", self.username)
        self.form.addRow("&Full name", self.full_name)
        self.form.addRow("&Password", self.password)
        self.form.addRow("&Confirm password", self.confirm)
        minimum = context.password_policy().minimum_length
        self._assemble(
            "This installation has no accounts yet. Create the Admin account "
            "for the owner or manager -- it can add the operators afterwards.\n"
            f"The password must be at least {minimum} characters, and it cannot "
            "be recovered if it is lost: there is no reset on an offline "
            "installation."
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Quit")
        self.full_name.setFocus()

    def _submit(self) -> None:
        full_name = self.full_name.text().strip()
        if not self.username.text().strip():
            self.show_error("Enter a user name to sign in with")
            self.username.setFocus()
            return
        if not full_name:
            self.show_error("Enter the person's full name -- it is what the audit log shows")
            self.full_name.setFocus()
            return
        if self.password.text() != self.confirm.text():
            self.show_error("The two passwords do not match")
            self.confirm.clear()
            self.confirm.setFocus()
            return

        try:
            self._context.create_first_admin(
                username=self.username.text(),
                full_name=full_name,
                password=self.password.text(),
            )
        except (ValueError, RuntimeError) as exc:
            self.show_error(str(exc))
            self.password.setFocus()
            return
        self.accept()


class ChangePasswordDialog(_CredentialDialog):
    """Change your own password -- FR-1403.

    Shown on demand, and forced when ``must_change_password`` is set: until
    the user has chosen their own password, the Admin knows it too, so the
    account identifies an office rather than a person.
    """

    def __init__(
        self,
        context: AppContext,
        session: Session,
        *,
        forced: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__("Change password", parent)
        self._context = context
        self._session = session

        self.current = self._password_field()
        self.password = self._password_field()
        self.confirm = self._password_field()

        self.form.addRow("C&urrent password", self.current)
        self.form.addRow("&New password", self.password)
        self.form.addRow("&Confirm new password", self.confirm)

        minimum = context.password_policy().minimum_length
        hint = f"At least {minimum} characters."
        if forced:
            hint = (
                "Your password was set by an Admin, who therefore knows it. "
                "Choose your own before continuing -- every ticket you save "
                f"records your name.\n{hint}"
            )
        self._assemble(hint)

        if forced:
            # Nothing else can happen until this is done, so there is no
            # Cancel to offer -- only Quit, handled by the caller.
            self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("Sign out")
        self.current.setFocus()

    def _submit(self) -> None:
        if self.password.text() != self.confirm.text():
            self.show_error("The two new passwords do not match")
            self.confirm.clear()
            self.confirm.setFocus()
            return

        try:
            self._context.user_service.change_own_password(
                self._session,
                current_password=self.current.text(),
                new_password=self.password.text(),
            )
        except (UserAdminError, ValueError) as exc:
            self.show_error(str(exc))
            return
        self._context.commit()
        self.accept()


def sign_in(context: AppContext, parent: QWidget | None = None) -> Session | None:
    """Run the whole start-up identity flow.

    First run if there is no Admin, then sign-in, then a forced password
    change if the account still has the Admin's password. Returns ``None`` if
    the user gave up at any point, which the caller treats as "do not start".
    """
    if (
        context.needs_first_run()
        and FirstRunDialog(context, parent).exec() != QDialog.DialogCode.Accepted
    ):
        return None

    login = LoginDialog(context, parent)
    if login.exec() != QDialog.DialogCode.Accepted or login.session is None:
        return None
    session = login.session

    record = context.users.find(session.username)
    if record is not None and record.must_change_password:
        change = ChangePasswordDialog(context, session, forced=True, parent=parent)
        if change.exec() != QDialog.DialogCode.Accepted:
            context.sign_out(session)
            return None
    return session


def authorise(
    context: AppContext,
    parent: QWidget | None,
    *,
    action: str,
    capability: Capability,
) -> Session | None:
    """A Supervisor authorising one action at the operator's keyboard -- FR-303.

    Returns the *approver's* session, which the caller folds into its own
    with :meth:`Session.with_approval` so the audit entry names both people.
    None means they gave up, or the person who signed in cannot authorise
    this -- either way the action does not proceed.

    This is a full sign-in, not a shared override password. The predecessor
    accepted one password printed in its manual, which meant its records
    named nobody and anybody who had read the manual was a Supervisor
    (AS-IS A7.2, defect D24).
    """
    dialog = LoginDialog(
        context,
        parent,
        title=f"Supervisor authorisation -- {action}",
        hint=(
            f"{action} needs Supervisor authority. Ask a Supervisor to sign "
            "in here; the record will name them as the authoriser."
        ),
    )
    if dialog.exec() != QDialog.DialogCode.Accepted or dialog.session is None:
        return None

    approver = dialog.session
    if not approver.can(capability):
        QMessageBox.warning(
            # The dialog rather than `parent`, which may be None -- and is
            # still alive here, so the message appears over the right window.
            parent if parent is not None else dialog,
            "Not authorised",
            f"{approver.full_name} ({approver.role.value}) cannot authorise {action.lower()}.",
            QMessageBox.StandardButton.Ok,
        )
        return None
    return approver
