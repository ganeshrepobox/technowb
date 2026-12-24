"""The live weight panel -- the most important thing on the cabin screen.

NFR-300: the weight is ~60 pt so it is readable from across a weighbridge
cabin. NFR-307: high contrast, because the cabin is often sunlit.

FR-509 and FR-522 are what make this more than a number. The predecessor
showed a bare figure with no state at all, so a stale reading looked
identical to a live one -- and a truck could be weighed against the previous
truck's figure (defect D1). Here the banner always says which it is.

The widget holds no rules. It polls ``WeighmentService.display()`` and
renders the snapshot it gets back; every decision about what the state means
was made in the service and tested without Qt.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

from technowb.core.stability import StabilityState
from technowb.services.weighment_service import WeightDisplay

__all__ = ["LiveWeightPanel"]

# 120 ms: fast enough to feel live, slow enough not to flicker the 60 pt
# digits. The predecessor repainted its camera preview at this rate and the
# weight on every reading, which made the number jitter illegibly.
_REFRESH_MS = 120

_PALETTE = {
    "stable": ("#0A7A3F", "#FFFFFF"),  # the predecessor's green, kept
    "motion": ("#8A6100", "#FFFFFF"),
    "waiting": ("#3A3A3A", "#FFFFFF"),
    "offline": ("#A3161B", "#FFFFFF"),
}


class LiveWeightPanel(QFrame):
    """Shows the current weight, its stability, and the connection state."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setObjectName("liveWeightPanel")

        self._weight = QLabel("----")
        self._weight.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Consolas: a tabular font, so the digits do not shift sideways as the
        # weight changes. A proportional font makes a settling number look
        # like it is still moving.
        self._weight.setStyleSheet(
            "font-family: Consolas, 'Courier New', monospace;"
            "font-size: 60pt; font-weight: 700; padding: 4px 16px;"
        )

        self._unit = QLabel("kg")
        self._unit.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._unit.setStyleSheet("font-size: 14pt; font-weight: 600;")

        self._status = QLabel("WAITING")
        self._status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._status.setStyleSheet(
            "font-size: 15pt; font-weight: 700; letter-spacing: 2px; padding: 6px;"
        )

        self._badge = QLabel("")
        self._badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._badge.setStyleSheet("font-size: 11pt; font-weight: 700; color: #A3161B;")
        self._badge.hide()

        layout = QVBoxLayout()
        layout.setContentsMargins(8, 4, 8, 8)
        layout.setSpacing(0)
        layout.addWidget(self._weight)
        layout.addWidget(self._unit)
        layout.addWidget(self._status)
        layout.addWidget(self._badge)
        self.setLayout(layout)

        self._timer = QTimer(self)
        self._timer.setInterval(_REFRESH_MS)

    # ------------------------------------------------------------- binding

    def bind(self, snapshot_source: object) -> None:
        """Poll ``snapshot_source()`` for a :class:`WeightDisplay`.

        A callable rather than the service itself, so the panel can be driven
        from a test or a preview without constructing one.
        """
        self._timer.timeout.connect(lambda: self.apply(snapshot_source()))  # type: ignore[operator]
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    # ------------------------------------------------------------ painting

    def apply(self, display: WeightDisplay) -> None:
        """Render one snapshot. The only entry point that changes anything."""
        self._weight.setText(display.text)
        self._status.setText(display.status_text)

        background, foreground = self._colours(display)
        self.setStyleSheet(
            f"#liveWeightPanel {{ background: {background}; border-radius: 6px; }}"
            f"#liveWeightPanel QLabel {{ color: {foreground}; }}"
        )

        # FR-528: a simulated reading must never be mistakable for a real one.
        if display.simulated:
            self._badge.setText("SIMULATED -- NOT A REAL WEIGHMENT")
            self._badge.setStyleSheet("font-size: 11pt; font-weight: 700; color: #FFE08A;")
            self._badge.show()
        else:
            self._badge.hide()

    @staticmethod
    def _colours(display: WeightDisplay) -> tuple[str, str]:
        # effective_stability, not raw stability -- the colour, the banner
        # and the button must all agree (FR-506).
        if display.is_offline:
            return _PALETTE["offline"]
        stability = display.effective_stability
        if stability is StabilityState.STABLE:
            return _PALETTE["stable"]
        if stability is StabilityState.NO_DATA:
            return _PALETTE["waiting"]
        return _PALETTE["motion"]

    # ------------------------------------------------------- introspection

    @property
    def weight_text(self) -> str:
        """For tests and the diagnostics bundle."""
        return self._weight.text()

    @property
    def status_text(self) -> str:
        return self._status.text()

    @property
    def simulated_badge_visible(self) -> bool:
        return self._badge.isVisible()
