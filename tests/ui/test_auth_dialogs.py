"""Sign-in driven as real Qt widgets.

The rules live in ``AppContext`` and ``services.auth`` and are tested there.
What is tested here is only what Qt actually does: that Enter submits, that
the refusal reaches the person at the keyboard, that the password field is
cleared after a failure, and that a dialog which refused did not quietly
accept anyway.

That last one matters more than it sounds. A dialog whose validation shows a
message but still calls ``accept()`` lets the caller through with bad input,
and nothing but a test of the dialog itself would notice.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QLabel
from pytestqt.qtbot import QtBot

from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Role
from technowb.services.auth import Session
from technowb.ui.auth_dialogs import ChangePasswordDialog, FirstRunDialog, LoginDialog

OWNER_PASSWORD = "owner-pass-1"


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        yield ctx


@pytest.fixture
def signed_up(context: AppContext) -> AppContext:
    context.create_first_admin(username="owner", full_name="Site Owner", password=OWNER_PASSWORD)
    return context


def _owner_session(context: AppContext) -> Session:
    record = context.users.find("owner")
    assert record is not None
    return Session(
        username=record.username,
        full_name=record.full_name,
        role=Role.ADMIN,
        signed_in_at=datetime.now(),
        user_id=record.id,
    )


# ------------------------------------------------------------- sign in


class TestLoginDialog:
    def test_the_right_password_signs_in(self, qtbot: QtBot, signed_up: AppContext) -> None:
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.password.setText(OWNER_PASSWORD)

        with qtbot.waitSignal(dialog.accepted, timeout=2000):
            dialog.buttons.accepted.emit()

        assert dialog.session is not None
        assert dialog.session.username == "owner"
        assert dialog.session.role is Role.ADMIN

    def test_enter_submits_from_the_password_field(
        self, qtbot: QtBot, signed_up: AppContext
    ) -> None:
        """NFR-303. The predecessor's Save was mouse-only."""
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.password.setText(OWNER_PASSWORD)

        with qtbot.waitSignal(dialog.accepted, timeout=2000):
            qtbot.keyClick(dialog.password, Qt.Key.Key_Return)

        assert dialog.session is not None

    def test_enter_submits_from_the_username_field(
        self, qtbot: QtBot, signed_up: AppContext
    ) -> None:
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.password.setText(OWNER_PASSWORD)

        with qtbot.waitSignal(dialog.accepted, timeout=2000):
            qtbot.keyClick(dialog.username, Qt.Key.Key_Return)

        assert dialog.session is not None

    def test_a_wrong_password_is_reported_and_not_accepted(
        self, qtbot: QtBot, signed_up: AppContext
    ) -> None:
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.password.setText("guessing")
        dialog.buttons.accepted.emit()

        assert dialog.session is None
        assert dialog.result() != QDialog.DialogCode.Accepted
        assert "Invalid" in dialog.message_text

    def test_the_password_field_is_cleared_after_a_failure(
        self, qtbot: QtBot, signed_up: AppContext
    ) -> None:
        """So the next attempt starts clean, and a wrong password is not left
        on screen for the queue behind the operator to read."""
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.password.setText("guessing")
        dialog.buttons.accepted.emit()

        assert dialog.password.text() == ""
        assert (
            dialog.username.text() == "owner"
        ), "the user name is kept, so only one field is retyped"

    def test_the_message_does_not_say_which_half_was_wrong(
        self, qtbot: QtBot, signed_up: AppContext
    ) -> None:
        """Anything else enumerates usernames from the login screen."""
        unknown = LoginDialog(signed_up)
        qtbot.addWidget(unknown)
        unknown.username.setText("nobody")
        unknown.password.setText(OWNER_PASSWORD)
        unknown.buttons.accepted.emit()

        wrong = LoginDialog(signed_up)
        qtbot.addWidget(wrong)
        wrong.username.setText("owner")
        wrong.password.setText("guessing")
        wrong.buttons.accepted.emit()

        assert unknown.message_text == wrong.message_text

    def test_a_lockout_is_explained(self, qtbot: QtBot, signed_up: AppContext) -> None:
        """FR-1404. "Invalid password" repeated six times tells the operator
        to keep trying; the lockout message tells them to wait or fetch the
        Admin."""
        for _ in range(5):
            dialog = LoginDialog(signed_up)
            qtbot.addWidget(dialog)
            dialog.username.setText("owner")
            dialog.password.setText("guessing")
            dialog.buttons.accepted.emit()

        locked = LoginDialog(signed_up)
        qtbot.addWidget(locked)
        locked.username.setText("owner")
        locked.password.setText(OWNER_PASSWORD)
        locked.buttons.accepted.emit()

        assert locked.session is None
        assert "locked" in locked.message_text.lower()
        assert "minute" in locked.message_text

    def test_an_empty_username_is_prompted_for(self, qtbot: QtBot, signed_up: AppContext) -> None:
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        dialog.password.setText(OWNER_PASSWORD)
        dialog.buttons.accepted.emit()

        assert dialog.session is None
        assert "user name" in dialog.message_text

    def test_an_empty_password_is_prompted_for(self, qtbot: QtBot, signed_up: AppContext) -> None:
        """Without this, an empty password would count as a failed attempt
        and five stray Enters would lock the operator out."""
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.buttons.accepted.emit()

        assert dialog.session is None
        assert "password" in dialog.message_text
        record = signed_up.users.find("owner")
        assert record is not None
        assert record.failed_attempts == 0

    def test_the_password_is_never_displayed(self, qtbot: QtBot, signed_up: AppContext) -> None:
        dialog = LoginDialog(signed_up)
        qtbot.addWidget(dialog)
        assert dialog.password.echoMode() == dialog.password.EchoMode.Password


# ----------------------------------------------------------- first run


class TestFirstRunDialog:
    def test_it_creates_the_admin_account(self, qtbot: QtBot, context: AppContext) -> None:
        dialog = FirstRunDialog(context)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.full_name.setText("Site Owner")
        dialog.password.setText(OWNER_PASSWORD)
        dialog.confirm.setText(OWNER_PASSWORD)

        with qtbot.waitSignal(dialog.accepted, timeout=5000):
            dialog.buttons.accepted.emit()

        assert context.needs_first_run() is False
        record = context.users.find("owner")
        assert record is not None
        assert record.role is Role.ADMIN

    def test_mismatched_passwords_are_refused(self, qtbot: QtBot, context: AppContext) -> None:
        dialog = FirstRunDialog(context)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.full_name.setText("Site Owner")
        dialog.password.setText(OWNER_PASSWORD)
        dialog.confirm.setText("something-else")
        dialog.buttons.accepted.emit()

        assert "do not match" in dialog.message_text
        assert dialog.confirm.text() == ""
        assert context.needs_first_run() is True, "nothing may be created on a refused submit"

    def test_a_short_password_reports_the_policy(self, qtbot: QtBot, context: AppContext) -> None:
        dialog = FirstRunDialog(context)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.full_name.setText("Site Owner")
        dialog.password.setText("short")
        dialog.confirm.setText("short")
        dialog.buttons.accepted.emit()

        assert "at least 8" in dialog.message_text
        assert context.needs_first_run() is True

    def test_a_missing_full_name_is_refused(self, qtbot: QtBot, context: AppContext) -> None:
        """The audit log shows the full name, not the login."""
        dialog = FirstRunDialog(context)
        qtbot.addWidget(dialog)
        dialog.username.setText("owner")
        dialog.password.setText(OWNER_PASSWORD)
        dialog.confirm.setText(OWNER_PASSWORD)
        dialog.buttons.accepted.emit()

        assert "full name" in dialog.message_text
        assert context.needs_first_run() is True

    def test_the_warning_about_no_recovery_is_shown(
        self, qtbot: QtBot, context: AppContext
    ) -> None:
        """There is no reset on an offline installation, so the owner has to
        be told before they choose, not after they forget."""
        dialog = FirstRunDialog(context)
        qtbot.addWidget(dialog)
        text = " ".join(label.text() for label in dialog.findChildren(QLabel))
        assert "cannot" in text
        assert "recovered" in text


# ----------------------------------------------------- change password


class TestChangePasswordDialog:
    def test_it_changes_the_password(self, qtbot: QtBot, signed_up: AppContext) -> None:
        session = _owner_session(signed_up)
        dialog = ChangePasswordDialog(signed_up, session)
        qtbot.addWidget(dialog)
        dialog.current.setText(OWNER_PASSWORD)
        dialog.password.setText("a-new-password")
        dialog.confirm.setText("a-new-password")

        with qtbot.waitSignal(dialog.accepted, timeout=5000):
            dialog.buttons.accepted.emit()

        assert signed_up.sign_in("owner", "a-new-password").username == "owner"

    def test_the_wrong_current_password_is_refused(
        self, qtbot: QtBot, signed_up: AppContext
    ) -> None:
        session = _owner_session(signed_up)
        dialog = ChangePasswordDialog(signed_up, session)
        qtbot.addWidget(dialog)
        dialog.current.setText("guessing")
        dialog.password.setText("a-new-password")
        dialog.confirm.setText("a-new-password")
        dialog.buttons.accepted.emit()

        assert "current password" in dialog.message_text
        assert signed_up.sign_in("owner", OWNER_PASSWORD).username == "owner"

    def test_mismatched_new_passwords_are_refused(
        self, qtbot: QtBot, signed_up: AppContext
    ) -> None:
        session = _owner_session(signed_up)
        dialog = ChangePasswordDialog(signed_up, session)
        qtbot.addWidget(dialog)
        dialog.current.setText(OWNER_PASSWORD)
        dialog.password.setText("a-new-password")
        dialog.confirm.setText("a-different-password")
        dialog.buttons.accepted.emit()

        assert "do not match" in dialog.message_text
        assert dialog.result() != QDialog.DialogCode.Accepted

    def test_the_forced_variant_explains_why(self, qtbot: QtBot, signed_up: AppContext) -> None:
        """A prompt with no reason reads as an obstacle; this one has to read
        as a reason, or the operator will ask the Admin to turn it off."""
        session = _owner_session(signed_up)
        dialog = ChangePasswordDialog(signed_up, session, forced=True)
        qtbot.addWidget(dialog)
        cancel = dialog.buttons.button(dialog.buttons.StandardButton.Cancel)
        assert cancel.text() == "Sign out"
