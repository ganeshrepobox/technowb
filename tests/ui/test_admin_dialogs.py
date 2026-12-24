"""Settings and Users, driven as real Qt widgets.

The policy is tested elsewhere. What is tested here is what only Qt can
answer: that every registry key actually got an editor, that a refused save
changes nothing, that a secret is not decrypted to populate the dialog, and
that the Users dialog reports the service's refusal instead of silently
doing nothing.

The modal prompts (``QInputDialog``, ``QMessageBox``) are stubbed. They are
the parts a test cannot click, and leaving them unstubbed would hang.
"""

from __future__ import annotations

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QLineEdit, QMessageBox, QSpinBox
from pytestqt.qtbot import QtBot
from sqlalchemy import select

from technowb.adapters.db.models import AuditLog, Setting
from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Role
from technowb.core.settings_registry import SettingGroup, group_specs, specs
from technowb.services.auth import Session
from technowb.ui import users_dialog as users_module
from technowb.ui.settings_dialog import SettingsDialog
from technowb.ui.users_dialog import NewUserDialog, UsersDialog

OWNER_PASSWORD = "owner-pass-1"
SECRET_KEY = "email.password"


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password=OWNER_PASSWORD)
        yield ctx


@pytest.fixture
def admin(context: AppContext) -> Session:
    return context.sign_in("owner", OWNER_PASSWORD)


@pytest.fixture
def operator(context: AppContext, admin: Session) -> Session:
    context.user_service.create_user(
        admin,
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR,
        password="operator-pass-1",
    )
    context.commit()
    record = context.users.find("ravi")
    assert record is not None
    return Session(
        username=record.username,
        full_name=record.full_name,
        role=Role.OPERATOR,
        signed_in_at=admin.signed_in_at,
        user_id=record.id,
    )


# ------------------------------------------------------------ settings


class TestSettingsDialog:
    def test_an_operator_cannot_open_it(
        self, qtbot: QtBot, context: AppContext, operator: Session
    ) -> None:
        """FR-302. Refused at construction, not merely hidden from the menu."""
        with pytest.raises(PermissionError):
            SettingsDialog(context, operator)

    def test_every_setting_has_an_editor(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1305. The predecessor's dialog omitted the ticket number, every
        password and the camera preview size, so a site that needed them had
        to edit JSON by hand."""
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        assert set(dialog._editors) == {spec.key for spec in specs()}

    def test_there_is_a_tab_per_group(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        assert dialog.tabs.count() == len(list(SettingGroup))

    def test_it_loads_the_current_values(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        context.settings.set(admin, "company.name", "Techno Scale")
        context.commit()
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        widget = dialog._editors["company.name"].widget
        assert isinstance(widget, QLineEdit)
        assert widget.text() == "Techno Scale"

    def test_saving_a_change_persists_and_audits_it(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        spin = dialog._editors["weighbridge.capacity_kg"].widget
        assert isinstance(spin, QSpinBox)
        spin.setValue(50000)
        dialog.buttons.accepted.emit()

        assert dialog.result() == QDialog.DialogCode.Accepted
        assert context.settings.integer("weighbridge.capacity_kg") == 50000
        row = context.db.get(Setting, "weighbridge.capacity_kg")
        assert row is not None and row.value == "50000"
        entry = context.db.scalar(
            select(AuditLog).where(AuditLog.entity_id == "weighbridge.capacity_kg")
        )
        assert entry is not None and entry.user_name == "Site Owner"

    def test_saving_nothing_changes_nothing(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """Opening Settings and pressing Save must not write 90 audit entries."""
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.buttons.accepted.emit()
        assert (
            context.db.scalars(select(AuditLog).where(AuditLog.entity_type == "setting")).all()
            == []
        )

    def test_a_decimal_setting_is_not_routed_through_a_float(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1603. ``QDoubleSpinBox`` would be a C++ double; these are money."""
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        field = dialog._editors["charges.default_weighment_charge"].widget
        assert isinstance(field, QLineEdit), "a decimal setting must not use a spin box"
        field.setText("123.45")
        dialog.buttons.accepted.emit()

        stored = context.settings.decimal("charges.default_weighment_charge")
        assert stored == Decimal("123.45")
        assert str(stored) == "123.45"

    def test_an_out_of_range_value_is_refused(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        field = dialog._editors["charges.gst_rate_percent"].widget
        assert isinstance(field, QLineEdit)
        field.setText("250")
        dialog.buttons.accepted.emit()

        assert dialog.result() != QDialog.DialogCode.Accepted
        assert "above the maximum" in dialog.message_text
        assert context.settings.decimal("charges.gst_rate_percent") == Decimal("18.00")

    def test_a_refused_save_applies_none_of_the_changes(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """All or nothing. Half-applied settings are how a dialog leaves the
        product in a state the operator cannot reason about."""
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        good = dialog._editors["company.name"].widget
        assert isinstance(good, QLineEdit)
        good.setText("Techno Scale")
        bad = dialog._editors["charges.gst_rate_percent"].widget
        assert isinstance(bad, QLineEdit)
        bad.setText("250")
        dialog.buttons.accepted.emit()

        assert context.settings.text("company.name") == ""

    def test_a_secret_field_starts_empty(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1301. The dialog never decrypts to populate itself, so a
        shoulder-surfer gets nothing from opening Settings."""
        context.settings.set(admin, SECRET_KEY, "hunter2")
        context.commit()
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        field = dialog._secret_fields[SECRET_KEY]
        assert field.text() == ""
        assert "set" in field.placeholderText()
        assert field.echoMode() == QLineEdit.EchoMode.Password

    def test_leaving_a_secret_blank_keeps_the_stored_one(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """Otherwise every visit to Settings would wipe the SMTP password."""
        context.settings.set(admin, SECRET_KEY, "hunter2")
        context.commit()
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.buttons.accepted.emit()
        assert context.settings.secret(SECRET_KEY) == "hunter2"

    def test_typing_a_secret_stores_it_encrypted(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog._secret_fields[SECRET_KEY].setText("hunter2")
        dialog.buttons.accepted.emit()

        row = context.db.get(Setting, SECRET_KEY)
        assert row is not None
        assert "hunter2" not in row.value, "D14: never stored in the clear"
        assert row.is_secret is True
        assert context.settings.secret(SECRET_KEY) == "hunter2"

    def test_restoring_a_tab_returns_it_to_the_defaults(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        context.settings.set(admin, "printing.copies", 5)
        context.commit()
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        for index in range(dialog.tabs.count()):
            if dialog.tabs.tabText(index) == SettingGroup.PRINTING.value:
                dialog.tabs.setCurrentIndex(index)
                break

        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        dialog.reset_tab.click()

        assert context.settings.integer("printing.copies") == 2
        assert not context.settings.is_set("printing.copies")

    def test_restoring_a_tab_can_be_declined(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        context.settings.set(admin, "printing.copies", 5)
        context.commit()
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.No)
        dialog.reset_tab.click()
        assert context.settings.integer("printing.copies") == 5

    def test_restart_required_settings_are_marked(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """A changed COM port that silently does nothing until the next
        restart is a support call."""
        assert any(spec.requires_restart for spec in group_specs(SettingGroup.INDICATOR))

    def test_changing_a_restart_setting_says_so(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shown: list[str] = []
        monkeypatch.setattr(
            QMessageBox,
            "information",
            lambda _parent, _title, text, *a, **k: shown.append(text),
        )
        dialog = SettingsDialog(context, admin)
        qtbot.addWidget(dialog)
        field = dialog._editors["indicator.port"].widget
        assert isinstance(field, QLineEdit)
        field.setText("COM7")
        dialog.buttons.accepted.emit()

        assert shown and "restart" in shown[0].lower()


# --------------------------------------------------------------- users


class TestUsersDialog:
    def test_an_operator_cannot_open_it(
        self, qtbot: QtBot, context: AppContext, operator: Session
    ) -> None:
        with pytest.raises(PermissionError):
            UsersDialog(context, operator)

    def test_it_lists_the_accounts(
        self, qtbot: QtBot, context: AppContext, admin: Session, operator: Session
    ) -> None:
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        names = {dialog.table.item(row, 0).text() for row in range(dialog.table.rowCount())}
        assert names == {"owner", "ravi"}

    def test_a_disabled_account_is_shown_as_disabled(
        self, qtbot: QtBot, context: AppContext, admin: Session, operator: Session
    ) -> None:
        record = context.users.find("ravi")
        assert record is not None and record.id is not None
        context.user_service.set_active(admin, record.id, active=False)
        context.commit()

        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        row = next(
            index
            for index in range(dialog.table.rowCount())
            if dialog.table.item(index, 0).text() == "ravi"
        )
        assert dialog.table.item(row, 3).text() == "Disabled"

    def test_a_new_account_shows_that_it_must_change_its_password(
        self, qtbot: QtBot, context: AppContext, admin: Session, operator: Session
    ) -> None:
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        row = next(
            index
            for index in range(dialog.table.rowCount())
            if dialog.table.item(index, 0).text() == "ravi"
        )
        assert "change password" in dialog.table.item(row, 3).text()

    def test_adding_a_user(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)

        def fake_exec(self: NewUserDialog) -> int:
            self.username.setText("meena")
            self.full_name.setText("Meena Rao")
            self.role.setCurrentText(Role.SUPERVISOR.value)
            self.password.setText("supervisor-pass-1")
            self.confirm.setText("supervisor-pass-1")
            return QDialog.DialogCode.Accepted

        monkeypatch.setattr(NewUserDialog, "exec", fake_exec)
        dialog.add.click()

        record = context.users.find("meena")
        assert record is not None
        assert record.role is Role.SUPERVISOR
        assert "meena" in dialog.message_text

    def test_the_refusal_to_disable_the_last_admin_is_shown(
        self, qtbot: QtBot, context: AppContext, admin: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The message is the service's own words, which say what to do next:
        a greyed-out button would say only "no"."""
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        row = next(
            index
            for index in range(dialog.table.rowCount())
            if dialog.table.item(index, 0).text() == "owner"
        )
        dialog.table.selectRow(row)
        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
        dialog.toggle_active.click()

        assert "signed in with" in dialog.message_text
        record = context.users.find("owner")
        assert record is not None and record.active is True

    def test_resetting_a_password(
        self,
        qtbot: QtBot,
        context: AppContext,
        admin: Session,
        operator: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """FR-1402: deliberate, attributed and audited -- the opposite of D15."""
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        row = next(
            index
            for index in range(dialog.table.rowCount())
            if dialog.table.item(index, 0).text() == "ravi"
        )
        dialog.table.selectRow(row)
        monkeypatch.setattr(
            users_module.QInputDialog, "getText", lambda *a, **k: ("fresh-pass-99", True)
        )
        dialog.reset_password.click()

        assert context.sign_in("ravi", "fresh-pass-99").username == "ravi"
        entry = context.db.scalar(select(AuditLog).where(AuditLog.event_type == "PASSWORD_RESET"))
        assert entry is not None
        assert entry.user_name == "Site Owner"

    def test_cancelling_a_reset_changes_nothing(
        self,
        qtbot: QtBot,
        context: AppContext,
        admin: Session,
        operator: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        monkeypatch.setattr(users_module.QInputDialog, "getText", lambda *a, **k: ("", False))
        dialog.reset_password.click()

        assert (
            context.db.scalar(select(AuditLog).where(AuditLog.event_type == "PASSWORD_RESET"))
            is None
        )

    def test_unlock_is_only_offered_when_there_is_a_lock(
        self, qtbot: QtBot, context: AppContext, admin: Session, operator: Session
    ) -> None:
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        assert dialog.unlock.isEnabled() is False

    def test_unlock_clears_a_lockout(
        self, qtbot: QtBot, context: AppContext, admin: Session, operator: Session
    ) -> None:
        from technowb.services.auth import AuthenticationError

        for _ in range(5):
            with pytest.raises(AuthenticationError):
                context.sign_in("ravi", "guessing")

        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        row = next(
            index
            for index in range(dialog.table.rowCount())
            if dialog.table.item(index, 0).text() == "ravi"
        )
        dialog.table.selectRow(row)
        assert dialog.unlock.isEnabled() is True
        dialog.unlock.click()

        record = context.users.find("ravi")
        assert record is not None
        assert record.locked_until is None
        assert record.failed_attempts == 0

    def test_nothing_is_enabled_without_a_selection(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = UsersDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.clearSelection()
        dialog._update_buttons()
        assert dialog.rename.isEnabled() is False
        assert dialog.reset_password.isEnabled() is False
        assert dialog.add.isEnabled() is True


class TestNewUserDialog:
    def test_mismatched_passwords_are_refused(self, qtbot: QtBot, context: AppContext) -> None:
        dialog = NewUserDialog(context)
        qtbot.addWidget(dialog)
        dialog.username.setText("meena")
        dialog.full_name.setText("Meena Rao")
        dialog.password.setText("supervisor-pass-1")
        dialog.confirm.setText("different")
        dialog.buttons.accepted.emit()

        assert dialog.result() != QDialog.DialogCode.Accepted
        assert "do not match" in dialog.message_text

    def test_the_role_survives_qts_enum_conversion(self, qtbot: QtBot, context: AppContext) -> None:
        """Qt stores a StrEnum in userData as a plain str, so
        ``currentData() is Role.ADMIN`` is False while ``==`` is True. The
        typed accessor is what keeps that from leaking into the service."""
        dialog = NewUserDialog(context)
        qtbot.addWidget(dialog)
        dialog.role.setCurrentText(Role.VIEWER.value)
        assert dialog.selected_role is Role.VIEWER
