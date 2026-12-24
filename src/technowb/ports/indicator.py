"""The weight-indicator port.

Two implementations: ``adapters.serial_indicator`` talks to a real indicator
over RS-232, ``adapters.fake_indicator`` simulates one. They are
interchangeable, which is what makes FR-527's simulator nearly free -- and
without it the product cannot be demonstrated to a prospect or tested in CI,
which the predecessor could not do at all (AS-IS §A4.7).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from technowb.core.weight_frames import IndicatorStability

__all__ = [
    "ConnectionState",
    "IndicatorReading",
    "SerialSettings",
    "WeightIndicator",
    "WeightListener",
]


class ConnectionState(StrEnum):
    """FR-521.

    The predecessor had no connection state at all. Its watchdog restarted
    the reader every six seconds and the operator saw a frozen number with no
    indication anything was wrong -- so a truck could be weighed against the
    previous truck's reading (defect D1, AS-IS §A4.5).

    STALE is the state that matters: connected, but nothing has arrived
    recently. It is what drives the OFFLINE alarm (FR-522) and disables
    capture (FR-523).
    """

    DISCONNECTED = "DISCONNECTED"
    CONNECTING = "CONNECTING"
    CONNECTED = "CONNECTED"
    STALE = "STALE"
    RECONNECTING = "RECONNECTING"

    @property
    def is_usable(self) -> bool:
        """Whether a weight from this state may be captured (FR-523)."""
        return self is ConnectionState.CONNECTED


@dataclass(frozen=True, slots=True)
class IndicatorReading:
    """One weight delivered to the application."""

    kilograms: float
    stability: IndicatorStability
    at_seconds: float
    simulated: bool = False


# Called on every reading. Implementations must not block it -- in the Qt
# adapter it crosses a thread boundary as a signal.
WeightListener = Callable[[IndicatorReading], None]


@dataclass(frozen=True, slots=True)
class SerialSettings:
    """FR-500.

    The predecessor hard-coded 8-N-1 and exposed only port and baud, which is
    a real limitation for a customer whose indicator needs 7-E-1 (AS-IS
    §A4.1). Everything is configurable here.

    Defaults match the predecessor's so a migrated installation behaves
    identically on first run.
    """

    port: str = "COM1"
    baud_rate: int = 2400
    data_bits: int = 8
    parity: str = "N"
    stop_bits: float = 1
    flow_control: str = "none"
    # FR-522: how long without a reading before the line counts as stale.
    stale_after_seconds: float = 5.0
    # FR-511: readings outside this range are discarded as noise.
    minimum_kg: float = 0.0
    maximum_kg: float = 200_000.0

    def __post_init__(self) -> None:
        if self.baud_rate <= 0:
            raise ValueError(f"Baud rate must be positive, got {self.baud_rate}")
        if self.data_bits not in (5, 6, 7, 8):
            raise ValueError(f"Data bits must be 5-8, got {self.data_bits}")
        if self.parity not in ("N", "E", "O", "M", "S"):
            raise ValueError(f"Parity must be one of N/E/O/M/S, got {self.parity!r}")
        if self.stop_bits not in (1, 1.5, 2):
            raise ValueError(f"Stop bits must be 1, 1.5 or 2, got {self.stop_bits}")
        if self.flow_control not in ("none", "xonxoff", "rtscts", "dsrdtr"):
            raise ValueError(f"Unknown flow control {self.flow_control!r}")
        if self.stale_after_seconds <= 0:
            raise ValueError("Stale timeout must be positive")
        if self.minimum_kg >= self.maximum_kg:
            raise ValueError("Minimum weight must be below the maximum")


class WeightIndicator(Protocol):
    """A source of live weight readings."""

    @property
    def state(self) -> ConnectionState: ...

    @property
    def last_reading(self) -> IndicatorReading | None:
        """The most recent reading, or None. Stale once the state says so."""
        ...

    def start(self) -> None:
        """Begin acquiring. Returns immediately; connection is asynchronous."""
        ...

    def stop(self, *, timeout: float = 2.0) -> None:
        """Stop acquiring and release the port.

        Must actually terminate. The predecessor's equivalent raised
        ``TypeError`` on every call because its stop flag shadowed
        ``Thread._stop()``, so no reader was ever reaped and each restart
        leaked a thread and a COM handle (defect D1, FR-525).
        """
        ...

    def subscribe(self, listener: WeightListener) -> None:
        """Register a callback for each reading."""
        ...
