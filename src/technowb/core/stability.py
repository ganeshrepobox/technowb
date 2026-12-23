"""Weight stability detection -- FR-507 to FR-510.

The predecessor had none. Its weight reader says so outright: *"No averaging
or stabilization of the actual weight is performed."* An operator could
capture a weight while the truck was still rolling, which is the single most
likely cause of a disputed ticket (defect D4).

This is pure logic over a series of readings. It holds no timer and starts no
thread -- the caller supplies the timestamp with each reading, which is what
makes the whole gate testable without hardware or sleeping.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from enum import StrEnum

__all__ = [
    "StabilityConfig",
    "StabilityState",
    "StabilityTracker",
]


class StabilityState(StrEnum):
    """What the operator sees next to the live weight -- FR-509.

    Readable from across a weighbridge cabin, which is why there are three
    states and not a boolean: NO_DATA is not the same as IN_MOTION, and
    showing a stale number as though it were live is how the predecessor let
    a truck be weighed against the previous truck's reading.
    """

    NO_DATA = "NO_DATA"
    IN_MOTION = "IN_MOTION"
    STABLE = "STABLE"


@dataclass(frozen=True, slots=True)
class StabilityConfig:
    """Site-configurable stability thresholds -- FR-507.

    Defaults are the values specified in REQUIREMENTS.md. Both are
    configurable because bridge damping varies: a 60-tonne pit-mounted bridge
    settles differently from a surface-mounted one.
    """

    tolerance_kg: int = 20
    hold_seconds: float = 2.0

    def __post_init__(self) -> None:
        if not 5 <= self.tolerance_kg <= 200:
            raise ValueError(f"Tolerance must be 5-200 kg, got {self.tolerance_kg}")
        if not 0.5 <= self.hold_seconds <= 10.0:
            raise ValueError(f"Hold duration must be 0.5-10 s, got {self.hold_seconds}")


class StabilityTracker:
    """Decides whether the reading has settled enough to capture.

    A reading is stable when every sample inside the rolling hold window has
    stayed within the tolerance band -- that is, when ``max - min`` across the
    window does not exceed the tolerance, and the window spans at least the
    hold duration.

    Note what this deliberately does NOT do: it never averages or smooths the
    weight. The value captured is always a real reading from the indicator,
    not a computed one. A customer disputing a ticket is entitled to a figure
    the indicator actually displayed.
    """

    def __init__(self, config: StabilityConfig | None = None) -> None:
        self._config = config or StabilityConfig()
        # (timestamp_seconds, weight_kg), oldest first.
        self._window: deque[tuple[float, float]] = deque()

    @property
    def config(self) -> StabilityConfig:
        return self._config

    def reset(self) -> None:
        """Discard history.

        Called when the indicator goes offline or reconnects: readings from
        before a gap say nothing about whether the platform is settled now.
        """
        self._window.clear()

    def add_reading(self, weight_kg: float, *, at_seconds: float) -> StabilityState:
        """Record a reading and return the resulting state.

        ``at_seconds`` is a monotonic timestamp supplied by the caller. Taking
        it as an argument rather than reading a clock is what lets the hold
        window be tested deterministically, without sleeping.
        """
        if self._window and at_seconds < self._window[-1][0]:
            # Time went backwards -- a clock adjustment, or readings arriving
            # out of order. The window is no longer meaningful.
            self.reset()

        self._window.append((at_seconds, float(weight_kg)))
        self._trim(now=at_seconds)
        return self.state(now=at_seconds)

    def state(self, *, now: float) -> StabilityState:
        """The state as of ``now``, without recording a reading.

        Lets the UI poll the gate between readings so a vehicle that stops
        sending updates does not sit on a stale STABLE indication.
        """
        if not self._window:
            return StabilityState.NO_DATA

        span = now - self._window[0][0]
        if span < self._config.hold_seconds:
            return StabilityState.IN_MOTION

        weights = [weight for _, weight in self._window]
        if (max(weights) - min(weights)) > self._config.tolerance_kg:
            return StabilityState.IN_MOTION

        return StabilityState.STABLE

    def is_stable(self, *, now: float) -> bool:
        """Whether capture is permitted -- FR-508 gates the buttons on this."""
        return self.state(now=now) is StabilityState.STABLE

    def _trim(self, *, now: float) -> None:
        """Drop readings older than the hold window.

        One sample before the cutoff is retained so the window still spans the
        full hold duration; discarding it would make `span` shorter than the
        hold and stability unreachable at a slow sample rate.
        """
        cutoff = now - self._config.hold_seconds
        while len(self._window) > 1 and self._window[1][0] <= cutoff:
            self._window.popleft()
