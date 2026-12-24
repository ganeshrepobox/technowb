"""The backup screen as a real Qt widget.

The service is tested against the archives it writes. What is asserted here
is the part that only the dialog decides: that a site with no backup is told
so prominently, that restore is Admin authority, and that an archive which
failed verification cannot be selected for restore.

The restore path itself is not driven here -- it closes the application by
design, which a widget test cannot survive. It has its own test against the
files in tests/integration/test_backup.py.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Role
from technowb.services.auth import Session, hash_password
from technowb.ui.backup_dialog import BackupDialog


@pytest.fixture
def context(tmp_path: Path) -> Iterator[AppContext]:
    with open_context(tmp_path / "technowb.db") as ctx:
        ctx.create_first_admin(username="owner", full_name="Site Owner", password="owner-pass-1")
        yield ctx


@pytest.fixture
def admin(context: AppContext) -> Session:
    # `backup.local_path` is left blank, so the service falls back to
    # `paths.backups_dir()` -- which conftest's autouse fixture has already
    # pointed at this test's tmp_path.
    return context.sign_in("owner", "owner-pass-1")


def _operator(context: AppContext) -> Session:
    from technowb.adapters.db.models import User

    user = User(
        username="ravi",
        full_name="Ravi Kumar",
        role=Role.OPERATOR.value,
        password_hash=hash_password("operator-pass-1"),
        active=True,
        must_change_password=False,
        failed_attempts=0,
        created_at=datetime.now(),
    )
    context.db.add(user)
    context.db.flush()
    context.commit()
    return Session(
        username=user.username,
        full_name=user.full_name,
        role=Role.OPERATOR,
        signed_in_at=datetime.now(),
        user_id=user.id,
    )


class TestBackupDialog:
    def test_a_site_with_no_backup_is_told_so(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1706. The predecessor has no working backup at all (D17) and
        says nothing about it."""
        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        assert "not protected" in dialog.status_text

    def test_backup_now_writes_one(self, qtbot: QtBot, context: AppContext, admin: Session) -> None:
        """FR-1707."""
        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.backup_now.click()

        assert "Backup written" in dialog.message_text
        assert dialog.table.rowCount() == 1

    def test_the_status_updates_after_a_backup(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.backup_now.click()
        assert "Last backup" in dialog.status_text
        assert "not protected" not in dialog.status_text

    def test_an_operator_cannot_restore(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1705: restoring replaces every ticket on the machine, so it is
        Admin authority -- the same as a data reset."""
        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.backup_now.click()

        operator = _operator(context)
        theirs = BackupDialog(context, operator)
        qtbot.addWidget(theirs)
        theirs.table.selectRow(0)
        assert theirs.restore.isEnabled() is False

    def test_an_admin_can_restore_a_verified_backup(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.backup_now.click()
        dialog.table.selectRow(0)
        assert dialog.restore.isEnabled() is True

    def test_an_unverified_archive_cannot_be_restored(
        self, qtbot: QtBot, context: AppContext, admin: Session, tmp_path: Path
    ) -> None:
        """A file that could not be read is listed so the operator knows it
        is there, and refused so they cannot restore from it."""
        backups = tmp_path / "backups"
        backups.mkdir(parents=True, exist_ok=True)
        (backups / "technowb-backup-20260101-000000.zip").write_bytes(b"not a zip")

        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.table.selectRow(0)
        assert dialog.restore.isEnabled() is False
        assert dialog.table.item(0, 3).text() == "NO"

    def test_nothing_is_restorable_without_a_selection(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.backup_now.click()
        dialog.table.clearSelection()
        dialog._update_buttons()
        assert dialog.restore.isEnabled() is False

    def test_the_archive_is_listed_with_its_contents(
        self, qtbot: QtBot, context: AppContext, admin: Session
    ) -> None:
        """FR-1705: the date and contents are shown before anything is
        touched. 'Pick a file and hope' is not a restore procedure."""
        dialog = BackupDialog(context, admin)
        qtbot.addWidget(dialog)
        dialog.backup_now.click()

        headers = [
            dialog.table.horizontalHeaderItem(index).text()
            for index in range(dialog.table.columnCount())
        ]
        assert headers == ["Taken", "Tickets", "Size", "Verified", "File"]
        assert dialog.table.item(0, 3).text() == "yes"
