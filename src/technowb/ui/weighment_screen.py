"""The cabin screen -- the live weight panel, the form, and the actions.

NFR-303 is a real requirement here, not polish: the predecessor's Capture and
Save were **mouse-only**, with no accelerator for any of them. A cabin
operator works by keyboard with a queue of trucks waiting, so every action
has a function key and the key is printed on the button.

The screen contains no business rules. It asks the service what is permitted,
renders the answer, and reports the reason when something is refused --
because a greyed-out button with no explanation is how an operator ends up
power-cycling the indicator.
"""

from __future__ import annotations

import time

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from technowb.services.weighment_service import CaptureRefusal, WeighmentService
from technowb.ui.live_weight import LiveWeightPanel
from technowb.ui.weighment_form import WeighmentForm

__all__ = ["WeighmentScreen"]

_GATE_POLL_MS = 150


class WeighmentScreen(QWidget):
    """The screen an operator spends their whole shift on."""

    save_requested = Signal()
    #: FR-514. The screen has neither the session nor the user service, so
    #: it asks the window to run the authorisation and tell it the answer.
    manual_weight_requested = Signal()

    def __init__(
        self,
        service: WeighmentService,
        parent: QWidget | None = None,
        *,
        clock: object = time.monotonic,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._clock = clock

        self.live_weight = LiveWeightPanel()
        self.form = WeighmentForm(service)
        self._status = QLabel("")
        self._status.setStyleSheet("color: #A3161B; font-weight: 600; padding: 4px;")
        self._status.setWordWrap(True)
        # Which concern last wrote the banner: "gate" or "validation".
        self._status_owner = "gate"

        self.capture_first = self._action("Capture &1st Weight", "F1")
        self.capture_second = self._action("Capture &2nd Weight", "F2")
        self.save = self._action("&Save Ticket", "F4")
        self.clear = self._action("C&lear", "F5")
        # FR-514/517. Last, and deliberately not styled like the others: a
        # typed weight is an exception, and the button that starts one should
        # not sit in the muscle-memory path of Capture and Save.
        self.manual_entry = self._action("Enter Weight by &Hand", "F6")

        self._build()
        self._wire(clock=clock)

    # ------------------------------------------------------------ building

    def _action(self, text: str, key: str) -> QPushButton:
        """A button with its shortcut shown on the face.

        NFR-303: an accelerator nobody can see is an accelerator nobody uses.
        """
        button = QPushButton(f"{text}  [{key}]")
        button.setMinimumHeight(44)  # NFR-306: touch-friendly target
        button.setStyleSheet("font-size: 12pt; font-weight: 600;")
        shortcut = QShortcut(QKeySequence(key), self)
        shortcut.activated.connect(button.animateClick)
        return button

    def _build(self) -> None:
        actions = QHBoxLayout()
        actions.setSpacing(8)
        for button in (self.capture_first, self.capture_second, self.save, self.clear):
            actions.addWidget(button)
        actions.addWidget(self.manual_entry)

        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.addWidget(self.form, 1)
        left.addWidget(self._status)
        left.addLayout(actions)

        left_pane = QWidget()
        left_pane.setLayout(left)

        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(self.live_weight)
        right.addStretch(1)
        right_pane = QWidget()
        right_pane.setLayout(right)
        right_pane.setFixedWidth(320)

        layout = QHBoxLayout()
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(left_pane, 1)
        layout.addWidget(right_pane)
        self.setLayout(layout)

    # -------------------------------------------------------------- wiring

    def _wire(self, *, clock: object) -> None:
        self.live_weight.bind(lambda: self._service.display(now=float(clock())))  # type: ignore[operator]

        self.capture_first.clicked.connect(lambda: self._capture(second=False))
        self.capture_second.clicked.connect(lambda: self._capture(second=True))
        self.save.clicked.connect(self._on_save)
        self.clear.clicked.connect(self.reset)
        self.manual_entry.clicked.connect(self.manual_weight_requested.emit)
        self.form.changed.connect(self._refresh_gate)

        # The gate is polled rather than pushed: stability can lapse with no
        # new reading at all -- a truck that starts rolling sends the same
        # number for a moment first -- so an event-driven refresh would leave
        # the buttons enabled when they should not be.
        self._gate_timer = QTimer(self)
        self._gate_timer.setInterval(_GATE_POLL_MS)
        self._gate_timer.timeout.connect(self._refresh_gate)
        self._gate_timer.start()
        self._refresh_gate()

    # ------------------------------------------------------------- actions

    def _capture(self, *, second: bool) -> None:
        now = float(self._clock())  # type: ignore[operator]
        try:
            self._service.capture(now=now, second=second)
        except ValueError as exc:
            self._set_status(str(exc), owner="validation")
            return
        self._set_status("", owner="validation")
        self.form.show_weights()
        self._refresh_gate()

    def _on_save(self) -> None:
        result = self._service.validate()
        if not result.can_save:
            first = result.blocking[0]
            self._set_status(first.message, owner="validation")
            self._focus_field(first.field_name)
            return

        if result.warnings:
            # FR-512 and friends warn without blocking; the operator sees them
            # and the save proceeds.
            self._set_status(" / ".join(w.message for w in result.warnings), owner="validation")
        else:
            self._set_status("", owner="validation")
        self.save_requested.emit()

    def _focus_field(self, field_name: str) -> None:
        """FR-410: focus moves to the offending field, and nothing is lost."""
        widget = getattr(self.form, field_name, None)
        if widget is not None and hasattr(widget, "setFocus"):
            widget.setFocus(Qt.FocusReason.OtherFocusReason)

    def reset(self) -> None:
        self._service.clear()
        self.form.reset()
        self._set_status("", owner="validation")
        self.apply_manual_authorisation()
        self._refresh_gate()

    def apply_manual_authorisation(self) -> None:
        """Reflect whether a weight may be typed -- FR-514, FR-517, FR-519.

        Called after the window has run the authorisation, and again on every
        reset, because the authority is good for one ticket only (FR-519) and
        the boxes must lock themselves again behind the next truck.

        The banner says so for as long as it applies. A typed weight is
        marked on the slip and counted in the reports, and the operator
        should not be able to forget which kind of ticket they are on.
        """
        authorised = self._service.manual_weight_authorised
        self.form.set_manual_entry_allowed(authorised)
        self.manual_entry.setEnabled(not authorised)
        if authorised:
            self._set_status(
                "Weights are being entered by hand, authorised by "
                f"{self._service.manual_weight_authorised_by}. This ticket "
                "will be marked on the slip and in the reports.",
                owner="validation",
            )

    def _set_status(self, text: str, *, owner: str) -> None:
        """Write the banner, recording which concern owns it.

        A validation message must survive the next gate poll 150 ms later, and
        a gate message must not be left stale by a validation one.
        """
        if owner == "gate" and self._status_owner == "validation" and self._status.text():
            return
        self._status.setText(text)
        self._status_owner = owner

    # ---------------------------------------------------------------- gate

    def _refresh_gate(self) -> None:
        """Enable or disable capture, and explain any refusal.

        FR-508 gates the buttons on stability; FR-523 blocks capture while
        the indicator is offline.
        """
        now = float(self._clock())  # type: ignore[operator]
        first = self._service.capture_refusal(now=now, second=False)
        second = self._service.capture_refusal(now=now, second=True)

        self.capture_first.setEnabled(first is CaptureRefusal.NONE)
        self.capture_second.setEnabled(second is CaptureRefusal.NONE)

        # Surface the blocking reason, but only when it is something the
        # operator can act on. "Already captured" is the normal state of a
        # finished field and would otherwise sit there as a permanent
        # complaint.
        #
        # Gate messages and validation messages share the banner, so each
        # tracks who owns the current text. An earlier version only wrote when
        # the banner was empty, which meant the first OFFLINE message stuck
        # and a later "still moving" never appeared -- the operator was told
        # to check a cable while the real problem was a rolling truck.
        actionable = {
            CaptureRefusal.OFFLINE,
            CaptureRefusal.IN_MOTION,
            CaptureRefusal.OUT_OF_RANGE,
        }
        if first in actionable:
            self._set_status(first.message, owner="gate")
        elif self._status_owner == "gate":
            self._set_status("", owner="gate")

    # ------------------------------------------------------- introspection

    @property
    def status_text(self) -> str:
        return self._status.text()

    def stop(self) -> None:
        """Release timers so the screen can be closed cleanly."""
        self._gate_timer.stop()
        self.live_weight.stop()
