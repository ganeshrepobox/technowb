"""Backup status, Backup now, and Restore -- FR-1705 to FR-1707.

The restore half is deliberately heavy-handed. It replaces the live database,
so it asks twice, says what it is about to overwrite, and tells the operator
the application must close afterwards. A restore that feels casual is a
restore somebody performs by accident.
"""

from __future__ import annotations

import logging
from datetime import datetime

from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from technowb import paths
from technowb.app_context import AppContext
from technowb.core.permissions import Capability
from technowb.services.auth import Session
from technowb.services.backup_service import BackupError, BackupRecord, restore_archive

__all__ = ["BackupDialog"]

log = logging.getLogger(__name__)

_ERROR_STYLE = "color: #A3161B; font-weight: 600;"
_OK_STYLE = "color: #1B6B2F; font-weight: 600;"
_STALE_STYLE = "color: #A3161B; font-weight: 600; padding: 6px;"
_FRESH_STYLE = "color: #1B6B2F; padding: 6px;"

_COLUMNS = ("Taken", "Tickets", "Size", "Verified", "File")


class BackupDialog(QDialog):
    """What has been backed up, and how to get it back."""

    def __init__(
        self, context: AppContext, session: Session, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Backups -- technowb")
        self.setModal(True)
        self.resize(760, 460)
        self._context = context
        self._session = session
        self._service = context.backup_service()
        self._records: list[BackupRecord] = []
        #: Set when a restore has been performed, so the window knows the
        #: application must close rather than carry on against a database
        #: that was swapped underneath it.
        self.restored = False

        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)

        self._message = QLabel("")
        self._message.setWordWrap(True)
        self._message.hide()

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.itemSelectionChanged.connect(self._update_buttons)

        self.backup_now = QPushButton("&Backup now")
        self.restore = QPushButton("&Restore selected...")
        self.backup_now.clicked.connect(self._backup_now)
        self.restore.clicked.connect(self._restore)
        # FR-1705: restoring replaces every ticket on the machine, so it is
        # Admin authority -- the same as a data reset.
        self.restore.setEnabled(session.can(Capability.RESET_DATA))

        actions = QHBoxLayout()
        for button in (self.backup_now, self.restore):
            button.setMinimumHeight(34)
            actions.addWidget(button)
        actions.addStretch(1)

        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)

        layout = QVBoxLayout()
        layout.setContentsMargins(12, 12, 12, 12)
        layout.addWidget(self.status_label)
        layout.addWidget(self.table, 1)
        layout.addLayout(actions)
        layout.addWidget(self._message)
        layout.addWidget(close)
        self.setLayout(layout)

        self.refresh()

    # --------------------------------------------------------- listing

    def refresh(self) -> None:
        status = self._service.status()
        self.status_label.setText(status.message)
        # FR-1706: a prominent warning, not a line of grey text among others.
        self.status_label.setStyleSheet(_STALE_STYLE if status.is_stale else _FRESH_STYLE)

        self._records = self._service.list_backups()
        self.table.setRowCount(len(self._records))
        for row, record in enumerate(self._records):
            values = (
                f"{record.created_at:%d-%m-%Y %H:%M}",
                str(record.ticket_count),
                f"{record.size_mb:.1f} MB",
                "yes" if record.verified else "NO",
                record.path.name,
            )
            for column, text in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self._update_buttons()

    def _selected(self) -> BackupRecord | None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        return self._records[rows[0].row()]

    def _update_buttons(self) -> None:
        record = self._selected()
        self.restore.setEnabled(
            record is not None and record.verified and self._session.can(Capability.RESET_DATA)
        )

    # --------------------------------------------------------- actions

    def _backup_now(self) -> None:
        """FR-1707. Before an upgrade, or before anything irreversible."""
        try:
            record = self._service.create(self._session, reason="manual")
            self._context.commit()
        except BackupError as exc:
            self._context.rollback()
            self._show(str(exc), ok=False)
            return
        self._show(f"Backup written: {record.description}", ok=True)
        self.refresh()

    def _restore(self) -> None:
        """FR-1705. Asked twice, and the application closes afterwards."""
        record = self._selected()
        if record is None:
            return

        status = self._service.status()
        current = status.last
        first = QMessageBox.question(
            self,
            "Restore backup",
            f"Restore the backup taken {record.created_at:%d-%m-%Y %H:%M}?\n\n"
            f"It contains {record.ticket_count} ticket(s).\n\n"
            "Every ticket, master and setting on this machine will be replaced "
            "by the contents of that backup. Anything weighed since then will "
            "be gone from the live database.",
        )
        if first != QMessageBox.StandardButton.Yes:
            return

        second = QMessageBox.warning(
            self,
            "This cannot be undone from inside the application",
            "A copy of the current database is saved first, so a mistake is "
            "recoverable by support -- but not by you, and not from this "
            "screen.\n\ntechnowb will close once the restore is done.\n\n"
            "Restore now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if second != QMessageBox.StandardButton.Yes:
            return

        # Audited BEFORE the database is replaced: the archive's own audit
        # log is what survives, and it cannot contain an entry about being
        # restored over.
        try:
            from technowb.services.audit import AuditEvent

            self._context.audit.record(
                self._session,
                AuditEvent.RESTORE_PERFORMED,
                f"Restoring from {record.path.name} " f"(taken {record.created_at:%d-%m-%Y %H:%M})",
                entity_type="backup",
                entity_id=record.path.name,
                old_value={"live_backup": current.path.name if current else None},
            )
            self._context.commit()
        except Exception:
            log.exception("could not audit the restore; continuing")

        log.warning("restore requested from %s by %s", record.path, self._session.username)
        self._context.close()

        try:
            safety = restore_archive(
                record.path,
                database_path=paths.database_file(),
                photos_dir=paths.photos_dir(),
                safety_dir=paths.backups_dir() / "pre-restore",
                now=datetime.now(),
            )
        except BackupError as exc:
            QMessageBox.critical(
                self,
                "Restore failed",
                f"{exc}\n\nNothing was changed. technowb will close; start it "
                "again to carry on.",
                QMessageBox.StandardButton.Ok,
            )
            self.restored = True
            self.accept()
            QApplication.quit()
            return

        QMessageBox.information(
            self,
            "Restored",
            f"The backup has been restored.\n\nThe database that was replaced "
            f"is saved at:\n{safety}\n\ntechnowb will now close. Start it "
            "again to use the restored data.",
            QMessageBox.StandardButton.Ok,
        )
        self.restored = True
        self.accept()
        QApplication.quit()

    # -------------------------------------------------------- feedback

    def _show(self, text: str, *, ok: bool) -> None:
        self._message.setText(text)
        self._message.setStyleSheet(_OK_STYLE if ok else _ERROR_STYLE)
        self._message.show()

    @property
    def message_text(self) -> str:
        return self._message.text()

    @property
    def status_text(self) -> str:
        return self.status_label.text()
