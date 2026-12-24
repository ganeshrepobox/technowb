"""Simulated weight indicator -- FR-527.

Implements the same port as the serial adapter, so the whole application runs
without hardware.

This is a **product requirement, not a developer convenience**. The
predecessor had no simulator (AS-IS §A4.7), which meant it could not be
demonstrated to a prospective customer, could not be tested in CI, and could
not be developed without a physical indicator on the desk. For software sold
to many sites, each of those is a commercial problem.

FR-528: every reading is flagged ``simulated=True``, and a ticket saved from a
simulated reading carries that flag to the database and onto the printed slip.
Demo data must never be mistakable for a real weighment.
"""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from technowb.core.weight_frames import IndicatorStability
from technowb.ports.indicator import (
    ConnectionState,
    IndicatorReading,
    WeightListener,
)

__all__ = [
    "ScriptedEvent",
    "SimulatedWeightIndicator",
    "arrival_sequence",
    "departure_sequence",
    "weighment_cycle",
]

log = logging.getLogger(__name__)

_TICK_SECONDS = 0.1


@dataclass(frozen=True, slots=True)
class ScriptedEvent:
    """One step of a simulated scenario.

    ``weight_kg`` of ``None`` means the line goes quiet -- used to exercise
    the OFFLINE alarm (FR-522) without unplugging anything.
    """

    weight_kg: float | None
    hold_seconds: float = 0.1
    stability: IndicatorStability = IndicatorStability.UNKNOWN


def arrival_sequence(
    *,
    settles_at_kg: float = 25_400,
    settle_seconds: float = 2.0,
    noise_kg: float = 8.0,
) -> list[ScriptedEvent]:
    """A realistic vehicle arrival: drive on, oscillate, settle, drive off.

    One arrival at one weight. A two-visit weighment is two of these, so the
    caller passes the tare for the first and the gross for the second rather
    than this function pretending to know about both.

    The settling curve matters. A simulator that jumps straight to a steady
    figure would let the stability gate (FR-507) pass instantly and never
    exercise the case it exists for -- a weight captured while the truck is
    still rolling, which the predecessor allowed (defect D4).
    """
    events: list[ScriptedEvent] = [ScriptedEvent(0.0, 0.3)]

    # Driving on: a rising ramp that overshoots.
    for fraction in (0.15, 0.45, 0.8, 1.08, 0.94):
        events.append(
            ScriptedEvent(
                round(settles_at_kg * fraction),
                0.2,
                IndicatorStability.UNSTABLE,
            )
        )

    # Settling: converging oscillation around the true figure.
    swing = noise_kg * 6
    while swing > noise_kg:
        events.append(
            ScriptedEvent(round(settles_at_kg + swing), 0.15, IndicatorStability.UNSTABLE)
        )
        events.append(
            ScriptedEvent(round(settles_at_kg - swing / 2), 0.15, IndicatorStability.UNSTABLE)
        )
        swing /= 2

    # Stable, held long enough to satisfy the gate's hold window.
    steady_ticks = max(1, int(settle_seconds / _TICK_SECONDS) + 6)
    events.extend(
        ScriptedEvent(settles_at_kg, _TICK_SECONDS, IndicatorStability.STABLE)
        for _ in range(steady_ticks)
    )

    return events


def departure_sequence(*, from_kg: float = 25_400, resting_kg: float = 0.0) -> list[ScriptedEvent]:
    """The vehicle driving off, settling back to an empty platform.

    Kept separate from ``arrival_sequence`` deliberately. An arrival ENDS
    settled -- that is the moment the operator captures -- so a sequence named
    "arrival" that finished with the platform empty would leave the stability
    gate shut at exactly the wrong point, and a looping demo would spend most
    of its time unable to capture.

    A full cycle is ``arrival_sequence() + departure_sequence()``.
    """
    events = [
        ScriptedEvent(round(from_kg * fraction), 0.2, IndicatorStability.UNSTABLE)
        for fraction in (0.7, 0.3, 0.05)
    ]
    events.append(ScriptedEvent(resting_kg, 0.5, IndicatorStability.STABLE))
    return events


def weighment_cycle(*, tare_kg: float = 10_000, gross_kg: float = 25_400) -> list[ScriptedEvent]:
    """A whole two-visit weighment: empty vehicle in, then loaded vehicle in.

    What a demonstration actually wants -- both captures of a real weighment,
    netting to ``gross_kg - tare_kg``.
    """
    return [
        *arrival_sequence(settles_at_kg=tare_kg),
        *departure_sequence(from_kg=tare_kg),
        *arrival_sequence(settles_at_kg=gross_kg),
        *departure_sequence(from_kg=gross_kg),
    ]


@dataclass
class SimulatedWeightIndicator:
    """Replays a scripted scenario as if it were a live indicator.

    With no script it idles at ``resting_kg`` with a little jitter, which is
    what an empty platform actually does -- a dead-steady zero would not
    exercise the stability tolerance either.
    """

    script: Sequence[ScriptedEvent] | None = None
    resting_kg: float = 0.0
    jitter_kg: float = 3.0
    loop: bool = True
    seed: int | None = 1234

    _listeners: list[WeightListener] = field(default_factory=list, init=False)
    _shutdown: threading.Event = field(default_factory=threading.Event, init=False)
    _thread: threading.Thread | None = field(default=None, init=False)
    _state: ConnectionState = field(default=ConnectionState.DISCONNECTED, init=False)
    _last_reading: IndicatorReading | None = field(default=None, init=False)
    _random: random.Random = field(init=False)

    def __post_init__(self) -> None:
        # Seeded by default so a test or a demo is reproducible.
        self._random = random.Random(self.seed)

    @property
    def state(self) -> ConnectionState:
        return self._state

    @property
    def last_reading(self) -> IndicatorReading | None:
        return self._last_reading

    def subscribe(self, listener: WeightListener) -> None:
        self._listeners.append(listener)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._shutdown.clear()
        self._state = ConnectionState.CONNECTED
        self._thread = threading.Thread(
            target=self._run, name="technowb-indicator-sim", daemon=True
        )
        self._thread.start()
        log.info("simulated indicator started -- readings are flagged as simulated")

    def stop(self, *, timeout: float = 2.0) -> None:
        # Named `_shutdown`, never `_stop` -- see FR-525 and defect D1.
        self._shutdown.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        self._thread = None
        self._state = ConnectionState.DISCONNECTED

    def emit(self, reading: IndicatorReading) -> None:
        """Deliver one reading directly, bypassing the thread.

        For tests that drive the application a reading at a time rather than
        waiting on wall-clock timing.
        """
        self._last_reading = reading
        for listener in self._listeners:
            listener(reading)

    def _events(self) -> Iterator[ScriptedEvent]:
        while not self._shutdown.is_set():
            if self.script:
                yield from self.script
                if not self.loop:
                    return
            else:
                yield ScriptedEvent(None, _TICK_SECONDS)

    def _run(self) -> None:
        for event in self._events():
            if self._shutdown.is_set():
                return

            if event.weight_kg is None and self.script:
                # A scripted gap: go quiet so the OFFLINE alarm is exercised.
                self._state = ConnectionState.STALE
            else:
                base = self.resting_kg if event.weight_kg is None else event.weight_kg
                jitter = self._random.uniform(-self.jitter_kg, self.jitter_kg)
                self._state = ConnectionState.CONNECTED
                self.emit(
                    IndicatorReading(
                        kilograms=round(base + jitter, 1),
                        stability=event.stability,
                        at_seconds=time.monotonic(),
                        simulated=True,
                    )
                )

            if self._shutdown.wait(event.hold_seconds):
                return
