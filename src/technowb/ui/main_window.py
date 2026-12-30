"""The application window.

It hosts the weighment screen and the camera tiles, and owns the menus, the
signed-in identity on the status bar, and the save path.

The dependency check it used to carry now lives in `technowb.diagnostics`,
so that `technowb.exe --check` can report a broken Qt instead of dying of
one.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from technowb import __version__, paths
from technowb.app_context import AppContext, open_context
from technowb.core.permissions import Capability
from technowb.diagnostics import environment_report
from technowb.ports.camera import Camera
from technowb.services.audit import AuditEvent
from technowb.services.auth import Session
from technowb.services.diagnostics_service import DiagnosticsError
from technowb.services.weighment_save import WeighmentSaver
from technowb.services.weighment_service import PendingTicket, WeighmentService
from technowb.ui.auth_dialogs import ChangePasswordDialog, authorise, sign_in
from technowb.ui.backup_dialog import BackupDialog
from technowb.ui.camera_panel import CameraPanel
from technowb.ui.cancel_dialog import MANUAL_WEIGHT_REASONS, CancelReasonDialog
from technowb.ui.masters_dialog import MastersDialog
from technowb.ui.pending_dialog import PendingTicketDialog, describe_age
from technowb.ui.reports_window import ReportsWindow
from technowb.ui.settings_dialog import SettingsDialog
from technowb.ui.tickets_dialog import TicketsDialog
from technowb.ui.users_dialog import UsersDialog
from technowb.ui.weighment_screen import WeighmentScreen

log = logging.getLogger(__name__)


def _cameras_for(context: AppContext, *, simulated: bool) -> list[Camera]:
    """The site's cameras, or simulated ones in a demonstration.

    `--simulate` exists so the product can be shown to a prospect and tested
    in CI with no hardware (FR-527). A demonstration with a live weight and
    two black rectangles makes the cameras look broken, so when nothing is
    configured the simulator supplies a pair -- and every image it produces
    is stamped SIMULATED so it can never be mistaken for evidence.
    """
    configured = context.open_cameras()
    if configured or not simulated:
        return configured
    from technowb.adapters.fake_camera import FakeCamera

    cameras: list[Camera] = [FakeCamera(1), FakeCamera(2)]
    for camera in cameras:
        camera.open()
    return cameras


def _with_cameras(weighment: QWidget, cameras: CameraPanel) -> QWidget:
    """The weighment screen, with the camera tiles beside it.

    A site with no camera gets the weighment screen alone and the full
    width: NFR-304 asks the window to work on a 1366x768 cabin PC, and
    giving a third of that to an empty panel would be a poor trade.
    """
    if not cameras.cameras:
        # Left alive but unparented rather than deleted: the window keeps a
        # reference to it, and a deleted C++ object behind a live Python
        # attribute is a crash waiting for the next `self.cameras` call.
        return weighment
    container = QWidget()
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(weighment, 1)
    layout.addWidget(cameras)
    container.setLayout(layout)
    return container


class MainWindow(QMainWindow):
    """The application window. Hosts the weighment screen."""

    def __init__(
        self,
        context: AppContext,
        session: Session,
        *,
        simulated: bool = False,
    ) -> None:
        super().__init__()
        self._context = context
        self._session = session
        #: Set when the user signs out, so `run` knows to offer the login
        #: dialog again rather than exiting the process.
        self.signed_out = False
        self.setWindowTitle(f"technowb {__version__}  --  {session.full_name}")
        # NFR-304: must work at 1366x768 and above, so the window asks for a
        # size that fits one rather than assuming a large monitor.
        self.resize(1280, 760)
        self.setMinimumSize(1100, 700)

        indicator: object
        if simulated:
            from technowb.adapters.fake_indicator import (
                SimulatedWeightIndicator,
                weighment_cycle,
            )

            indicator = SimulatedWeightIndicator(script=weighment_cycle(), loop=True)
        else:
            from technowb.adapters.serial_indicator import SerialWeightIndicator

            indicator = SerialWeightIndicator()

        self._indicator = indicator
        # Built from the site's settings rather than from constructor
        # defaults. Without this a site could configure a 40-tonne capacity
        # and still be warned at 60: the setting exists, the dialog writes
        # it, and nothing read it.
        self._service = WeighmentService(
            indicator=indicator,  # type: ignore[arg-type]
            limits=context.weight_limits(),
            stability_config=context.stability_config(),
            gst=context.gst_policy(),
            goods_trading_enabled=context.settings.flag("charges.goods_trading"),
            mandatory_field_names=context.mandatory_field_names(),
        )
        # NOT `self.screen` -- QWidget.screen() already exists and returns a
        # QScreen, so assigning over it shadows a Qt method.
        self.weighment = WeighmentScreen(self._service)
        # FR-815: the cameras are opened once, here, and live as long as the
        # window. Opening one per save would put a five-second RTSP
        # handshake in the middle of the operator pressing Save.
        self.cameras = CameraPanel(_cameras_for(context, simulated=simulated))
        self.cameras.capture_requested.connect(self._capture_photograph)
        self.setCentralWidget(_with_cameras(self.weighment, self.cameras))
        self.weighment.save_requested.connect(self._on_save)
        self.weighment.manual_weight_requested.connect(self._authorise_manual_weight)
        self.weighment.form.vehicle_number.editingFinished.connect(self._offer_pending)

        #: The PENDING ticket being completed, if the operator is on a second
        #: visit. FR-702 keeps that as one row, so the save updates this
        #: rather than inserting another.
        self._resuming: object | None = None

        #: FR-303. The Supervisor who authorised a typed weight on the ticket
        #: in progress, so the save's audit entry can name both people. FR-519
        #: clears it with the ticket.
        self._manual_approval: Session | None = None

        self._build_menus()
        self._show_identity()
        self._start_backup_schedule()

        indicator.start()  # type: ignore[attr-defined]

    # ----------------------------------------------------------- chrome

    def _build_menus(self) -> None:
        """FR-302 has two halves, and this is the presentation one.

        An action the signed-in role cannot perform is disabled here *and*
        refused by the service it calls. Hiding alone is what the predecessor
        did -- its partial-reset menu entry was hidden from nobody and could
        delete bills.
        """
        bar = self.menuBar()

        file_menu = bar.addMenu("&File")
        self.action_change_password = QAction("Change my &password...", self)
        self.action_change_password.triggered.connect(self._change_password)
        file_menu.addAction(self.action_change_password)
        file_menu.addSeparator()
        self.action_sign_out = QAction("Sign &out", self)
        self.action_sign_out.triggered.connect(self._sign_out)
        file_menu.addAction(self.action_sign_out)
        self.action_exit = QAction("E&xit", self)
        self.action_exit.triggered.connect(self.close)
        file_menu.addAction(self.action_exit)

        admin_menu = bar.addMenu("&Administration")
        self.action_settings = QAction("&Settings...", self)
        self.action_settings.triggered.connect(self._open_settings)
        self.action_settings.setEnabled(self._session.can(Capability.CHANGE_SETTINGS))
        admin_menu.addAction(self.action_settings)

        self.action_masters = QAction("&Master data...", self)
        self.action_masters.triggered.connect(self._open_masters)
        self.action_masters.setEnabled(self._session.can(Capability.EDIT_MASTERS))
        admin_menu.addAction(self.action_masters)

        self.action_reports = QAction("&Reports...", self)
        self.action_reports.triggered.connect(self._open_reports)
        self.action_reports.setEnabled(self._session.can(Capability.VIEW_REPORTS))
        admin_menu.addAction(self.action_reports)

        self.action_tickets = QAction("&Tickets...", self)
        self.action_tickets.triggered.connect(self._open_tickets)
        # Everyone who can see a report can see the register; what they may
        # DO to a ticket is gated inside the dialog and in the service.
        self.action_tickets.setEnabled(self._session.can(Capability.VIEW_REPORTS))
        admin_menu.addAction(self.action_tickets)

        self.action_backups = QAction("&Backups...", self)
        self.action_backups.triggered.connect(self._open_backups)
        self.action_backups.setEnabled(self._session.can(Capability.VIEW_REPORTS))
        admin_menu.addAction(self.action_backups)

        self.action_users = QAction("&Users...", self)
        self.action_users.triggered.connect(self._open_users)
        self.action_users.setEnabled(self._session.can(Capability.MANAGE_USERS))
        admin_menu.addAction(self.action_users)

        help_menu = bar.addMenu("&Help")
        # NFR-700. Available to everyone, deliberately: the person on the
        # phone to support at seven in the morning is the operator, not the
        # owner, and the bundle contains no secret and no ticket data.
        self.action_diagnostics = QAction("Create a &diagnostics bundle...", self)
        self.action_diagnostics.triggered.connect(self._create_diagnostics)
        help_menu.addAction(self.action_diagnostics)

    def _show_identity(self) -> None:
        """Who is signed in, permanently visible.

        An operator who cannot see whose name is going on the ticket they are
        about to print has no way to notice that the previous shift never
        signed out.

        A **permanent widget**, not `showMessage`. Transient messages share
        one slot, so the next thing to use it -- a saved ticket, the overdue
        backup warning -- replaced the identity and it never came back.
        """
        self.identity_label = QLabel(
            f"Signed in: {self._session.full_name}  ({self._session.role.value})"
        )
        self.statusBar().addPermanentWidget(self.identity_label)

    def _start_backup_schedule(self) -> None:
        """FR-1700. Checked at start-up and hourly thereafter.

        A cabin PC is often switched off overnight, so a timer set for 23:30
        would simply never fire. Asking "is one due?" catches up the next
        time the machine is on.
        """
        self._backup_timer = QTimer(self)
        self._backup_timer.setInterval(60 * 60 * 1000)
        self._backup_timer.timeout.connect(self._run_scheduled_backup)
        self._backup_timer.start()
        self._run_scheduled_backup()

        status = self._context.backup_service().status()
        if status.is_stale:
            # FR-1706: prominent, not buried. A site running without
            # backups should be reminded every time it starts.
            self.statusBar().showMessage(status.message, 0)

    def _run_scheduled_backup(self) -> None:
        record = self._context.backup_if_due()
        if record is not None:
            self.statusBar().showMessage(f"Backup written: {record.description}", 20000)

    # ------------------------------------------------------------- save

    def _saver(self) -> WeighmentSaver:
        """Built per save, so a settings change reaches the next weighment."""
        from technowb.adapters.reportlab_tickets.renderer import ReportLabTicketRenderer
        from technowb.adapters.win32_printing import Win32Printer
        from technowb.ports.ticket_renderer import CompanyHeader, PrintLayout

        settings = self._context.settings
        layout = PrintLayout(settings.text("printing.layout"))
        printing = settings.flag("printing.print_on_save")
        return WeighmentSaver(
            weighment=self._service,
            tickets=self._context.ticket_service(),
            renderer=ReportLabTicketRenderer(),
            company=CompanyHeader(
                name=settings.text("company.name"),
                address=settings.text("company.address"),
                gstin=settings.text("company.gstin"),
                phone=settings.text("company.phone"),
            ),
            layout=layout,
            # `paths.tickets_dir()`, not a folder named here. `ensure_data_tree`
            # creates it and the installer grants the operators write access
            # to it by name; a directory invented at this call site has
            # neither, so on a real per-machine install a standard user could
            # save a ticket and never get a slip (FR-1300, defect D13's
            # neighbour).
            slips_dir=paths.tickets_dir(),
            commit=self._context.commit,
            rollback=self._context.rollback,
            printer=Win32Printer() if printing else None,
            print_target=self._context.print_target(layout.value) if printing else None,
            photos=self._context.photo_service(self.cameras.cameras),
        )

    def _capture_photograph(self) -> None:
        """FR-819: photograph something noteworthy, outside a save.

        Filed against the vehicle number on the form when there is one, so
        the photograph can be found later by the only thing the operator
        will remember about it. The predecessor's equivalent was a Test Cam
        button that showed a picture and saved nothing.
        """
        service = self._context.photo_service(self.cameras.cameras)
        if not service.cameras:
            self.cameras.show_message(
                "Capture on save is switched off; nothing was photographed.", ok=False
            )
            return
        vehicle = self.weighment.form.vehicle_number.text().strip() or "manual"
        captured = service.capture_for(vehicle)
        kept = len(captured.paths)
        if captured.warning:
            self.cameras.show_message(captured.warning, ok=False)
        else:
            self.cameras.show_message(f"{kept} photograph(s) saved.", ok=True)

    def _authorise_manual_weight(self) -> None:
        """Unlock the weight boxes for one ticket -- FR-514 to FR-519.

        Three things have to happen before an operator may type a weight,
        and the predecessor did none of them: establish that someone with
        the authority agreed (FR-514), capture why (FR-515), and write it
        down against the person who agreed (FR-516).

        The *last live reading* goes in the audit entry deliberately. It is
        the question a disputed ticket turns on a year later -- was the
        indicator dead, or was it working and disagreed with? Neither the
        ticket nor the typed value can answer that afterwards.
        """
        session = self._session
        approver: Session | None = None
        if not session.can(Capability.MANUAL_WEIGHT_OVERRIDE):
            # FR-303: not a refusal -- a Supervisor may authorise it here,
            # and the record will name them.
            approver = authorise(
                self._context,
                self,
                action="Entering a weight by hand",
                capability=Capability.MANUAL_WEIGHT_OVERRIDE,
            )
            if approver is None:
                return

        reading = self._service.display(now=time.monotonic())
        indicator_says = (
            "the indicator is offline"
            if reading.kilograms is None
            else f"the indicator reads {reading.kilograms} kg ({reading.stability.name})"
        )
        reason = CancelReasonDialog.ask(
            self,
            title="Enter a weight by hand",
            prompt=(
                "This ticket will be marked as a typed weight on the printed "
                "slip and counted as an override in the reports.\n\n"
                f"Right now {indicator_says}.\n\n"
                "Why can the weight not be captured from the indicator?"
            ),
            reasons=MANUAL_WEIGHT_REASONS,
        )
        if not reason:
            return

        # The authority is the approver's where there is one, and the
        # operator's own otherwise; either way the entry names who it was.
        acting = session.with_approval(approver) if approver is not None else session
        authoriser = approver.full_name if approver is not None else session.full_name
        try:
            self._service.authorise_manual_weight(approved_by=authoriser, reason=reason)
            self._context.audit.record(
                acting,
                AuditEvent.MANUAL_WEIGHT,
                f"Manual weight entry authorised while {indicator_says}",
                entity_type="weighment",
                entity_id=self.weighment.form.vehicle_number.text().strip() or "(no vehicle)",
                reason=reason,
            )
            self._context.commit()
        except Exception as exc:
            self._context.rollback()
            log.exception("could not authorise a manual weight")
            QMessageBox.warning(self, "Not authorised", str(exc), QMessageBox.StandardButton.Ok)
            return

        self._manual_approval = approver
        self.weighment.apply_manual_authorisation()
        self.weighment.form.first_weight.setFocus()

    def _saving_session(self) -> Session:
        """Who the save is attributed to -- FR-303, FR-516.

        The operator, carrying the Supervisor's authorisation when one was
        given for a typed weight. The ticket still records the operator;
        what the approval adds is the approver's name on the audit entry,
        which is the only thing that makes the override attributable.
        """
        if self._manual_approval is None:
            return self._session
        return self._session.with_approval(self._manual_approval)

    def _on_save(self) -> None:
        """FR-409: the weighment is written and the slip produced.

        A refusal is shown and nothing is written. The operator keeps what
        they typed -- re-entering a whole ticket because one field was wrong
        is how the predecessor's save was experienced.
        """
        try:
            outcome = self._saver().save(self._saving_session(), existing=self._resuming)  # type: ignore[arg-type]
        except Exception as exc:
            log.exception("save failed")
            QMessageBox.warning(self, "Could not save", str(exc), QMessageBox.StandardButton.Ok)
            return

        self.statusBar().showMessage(outcome.message, 15000)
        if outcome.warning:
            QMessageBox.warning(
                self, "Ticket saved", outcome.warning, QMessageBox.StandardButton.Ok
            )
        self._resuming = None
        # FR-519: the authority was for this ticket, and the next truck
        # starts from the indicator again. `reset` re-locks the boxes.
        self._manual_approval = None
        self.weighment.reset()

    def _offer_pending(self) -> None:
        """BR-400, BR-409, BR-410: a vehicle with open tickets completes one.

        Looked up when the operator leaves the vehicle field -- the moment
        they have said which truck it is, and before they have typed anything
        a restore would overwrite.
        """
        number = self.weighment.form.vehicle_number.text().strip()
        if not number or self._resuming is not None:
            return
        try:
            service = self._context.ticket_service()
            open_tickets = service.open_tickets_for(number)
        except Exception:
            log.exception("could not look up open tickets for %s", number)
            return
        if not open_tickets:
            return

        chosen = self._choose_pending(open_tickets, number)
        if chosen is None:
            return

        stored = service.open_ticket_for_number(chosen.ticket_number)
        if stored is None:  # pragma: no cover - the row vanished mid-dialog
            return
        self._resuming = stored
        # FR-400: the FULL ticket, not three fields. The predecessor dropped
        # the material, product and container the operator had entered, so a
        # completed ticket could disagree with the pending slip the driver
        # was already holding.
        self._service.load_pending(chosen)
        self.weighment.form.apply_restored()
        self.statusBar().showMessage(
            f"Completing ticket {chosen.ticket_number}, open "
            f"{describe_age(chosen.age(datetime.now()))}. Capture the second weight.",
            0,
        )

    def _choose_pending(
        self, open_tickets: list[PendingTicket], number: str
    ) -> PendingTicket | None:
        """One is confirmed; more than one is chosen from a list (BR-410)."""
        if len(open_tickets) == 1:
            only = open_tickets[0]
            answer = QMessageBox.question(
                self,
                "Open ticket for this vehicle",
                f"{number} has open ticket {only.ticket_number}, first weight "
                f"{only.first_weight_kg} kg, open "
                f"{describe_age(only.age(datetime.now()))}.\n\nComplete it now?",
            )
            return only if answer == QMessageBox.StandardButton.Yes else None

        dialog = PendingTicketDialog(open_tickets, now=datetime.now(), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return dialog.selected

    # ---------------------------------------------------------- actions

    def _create_diagnostics(self) -> None:
        """NFR-700. One file, written where the operator can find it.

        The path is shown *and* the folder can be opened from the dialog.
        Showing it alone was not enough: the bundle lands under
        ``%PROGRAMDATA%``, which Windows Explorer hides by default, so an
        owner who went looking for the folder found no such folder and
        reasonably concluded nothing had been written.
        """
        try:
            bundle = self._context.diagnostics_service().create(self._session)
            self._context.commit()
        except DiagnosticsError as exc:
            self._context.rollback()
            QMessageBox.warning(self, "Diagnostics", str(exc), QMessageBox.StandardButton.Ok)
            return
        except Exception as exc:
            self._context.rollback()
            log.exception("the diagnostics bundle failed")
            QMessageBox.warning(
                self,
                "Diagnostics",
                f"The diagnostics bundle could not be created ({exc}).",
                QMessageBox.StandardButton.Ok,
            )
            return

        self.statusBar().showMessage(f"Diagnostics bundle: {bundle.path}", 30000)
        box = QMessageBox(self)
        box.setWindowTitle("Diagnostics bundle created")
        box.setIcon(QMessageBox.Icon.Information)
        box.setText(
            f"{bundle.description}\n\n{bundle.path}\n\n"
            "Email that file to support. It contains the logs, the settings "
            "with passwords removed, and a summary of this installation -- "
            "not your tickets, photographs or database.\n\n"
            "That folder is hidden by Windows, so browsing to it will not "
            "find it. Use the button below, or paste the path into the "
            "Explorer address bar."
        )
        box.addButton(QMessageBox.StandardButton.Ok)
        reveal = box.addButton("Open the &folder", QMessageBox.ButtonRole.ActionRole)
        box.exec()
        if box.clickedButton() is reveal:
            self._reveal(bundle.path)

    def _reveal(self, path: Path) -> None:
        """Open the containing folder, selecting the file where possible.

        Explorer with ``/select`` puts the cursor on the file itself, which
        is the difference between "here is a folder" and "here is the file
        to attach". A failure is not worth a dialog -- the path is already
        on screen and in the status bar -- so it is logged and dropped.
        """
        try:
            if sys.platform == "win32":
                subprocess.Popen(["explorer", f"/select,{path}"])
            else:  # pragma: no cover -- the product is Windows-only (NFR-500)
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        except OSError:
            log.exception("could not open the diagnostics folder")

    def _open_settings(self) -> None:
        SettingsDialog(self._context, self._session, self).exec()

    def _open_masters(self) -> None:
        MastersDialog(self._context, self._session, self).exec()

    def _open_reports(self) -> None:
        ReportsWindow(self._context, self._session, self).exec()

    def _open_tickets(self) -> None:
        TicketsDialog(self._context, self._session, self).exec()

    def _open_backups(self) -> None:
        dialog = BackupDialog(self._context, self._session, self)
        dialog.exec()
        if dialog.restored:
            # The database underneath us was replaced; carrying on against
            # a closed context would fail on the next keystroke.
            self.close()

    def _open_users(self) -> None:
        UsersDialog(self._context, self._session, self).exec()

    def _change_password(self) -> None:
        ChangePasswordDialog(self._context, self._session, parent=self).exec()

    def _sign_out(self) -> None:
        confirm = QMessageBox.question(self, "Sign out", f"Sign out {self._session.full_name}?")
        if confirm != QMessageBox.StandardButton.Yes:
            return
        self._context.sign_out(self._session)
        self.signed_out = True
        self.close()

    def closeEvent(self, event: object) -> None:  # noqa: N802 -- Qt's name
        """Release the indicator and the timers.

        NFR-200 requires a 30-day unattended run with no leaks, and defect D1
        was precisely a reader that was never reaped -- so shutdown is
        explicit rather than left to the garbage collector.
        """
        self._backup_timer.stop()
        self.weighment.stop()
        self.cameras.stop()
        self._indicator.stop()  # type: ignore[attr-defined]
        super().closeEvent(event)  # type: ignore[arg-type]


class BuildCheckWindow(QMainWindow):
    """The phase-0 environment report, still reachable via ``--check``.

    Kept because it is what the installer and CI run against a packaged build
    to catch defect D30 -- a dependency missing from the bundle.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"technowb {__version__}  --  build check")
        self.resize(820, 560)

        heading = QLabel("Build verification")
        heading.setStyleSheet("font-size: 20px; font-weight: 600; padding: 4px 0;")

        report = QPlainTextEdit(environment_report())
        report.setReadOnly(True)
        report.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 12, 16, 16)
        layout.addWidget(heading)
        layout.addWidget(report)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)


def run(*, simulated: bool = False) -> int:
    """Start the Qt application. Returns the process exit code."""
    # NFR-304: Qt 6 handles per-monitor DPI natively. The predecessor computed
    # one scale factor at startup and never recomputed it, as a workaround for
    # Tkinter's weak high-DPI support.
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("technowb")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("Techno Scale Weighing Solutions")

    with open_context() as context:
        while True:
            session = sign_in(context)
            if session is None:
                # Cancelled at the login or first-run dialog. Nothing has
                # started, so this is a clean exit rather than a failure.
                return 0

            window = MainWindow(context, session, simulated=simulated)
            window.show()
            code = app.exec()
            if not window.signed_out:
                return code
            # Signed out deliberately: back to the login dialog, without
            # restarting the process or reopening the database.
