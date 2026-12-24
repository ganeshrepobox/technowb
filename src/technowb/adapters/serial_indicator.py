"""Serial weight indicator -- pyserial.

Implements ``ports.indicator.WeightIndicator``.

**FR-525 governs this file.** The predecessor's reader assigned
``self._stop = threading.Event()`` on a class deriving from
``threading.Thread``, which shadows ``Thread._stop()``. Every ``join()``
therefore raised ``TypeError: 'Event' object is not callable``, so no reader
was ever reaped while the watchdog kept starting new ones -- a thread and COM
handle leaked every six seconds, 1,533 times in one log file, and 98.5% of all
log volume was that one error repeating.

Three things here exist because of that:

- the stop signal is ``_shutdown``, never ``_stop``
- ``stop()`` joins with a timeout and reports whether the thread actually died
- reconnection uses exponential backoff, not a fixed six-second restart storm

A test in ``tests/unit/test_architecture.py`` fails the build on any
assignment to ``_stop`` anywhere in the source.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from typing import Protocol, cast

from technowb.core.weight_frames import FrameExtractor, parse_frame
from technowb.ports.indicator import (
    ConnectionState,
    IndicatorReading,
    SerialSettings,
    WeightListener,
)

__all__ = ["SerialWeightIndicator", "available_ports", "backoff_delays"]

log = logging.getLogger(__name__)

# FR-524: 1, 2, 4, 8, 16, then 30 s forever. The predecessor restarted every
# ~6 s indefinitely, which is what produced the log flood.
_BACKOFF_START = 1.0
_BACKOFF_CAP = 30.0

# How long a read blocks before the loop checks the shutdown flag and the
# stale timer. Short enough that stop() is prompt, long enough not to spin.
_READ_TIMEOUT = 0.05
_READ_SIZE = 64


class _SerialPort(Protocol):
    """The slice of pyserial's Serial that this adapter uses.

    pyserial ships no type stubs, so without this the port would be `object`
    and every call an untyped one. Naming the two methods actually used also
    documents the dependency: swapping pyserial for anything else means
    satisfying this, not re-reading the adapter.
    """

    def read(self, size: int = 1) -> bytes: ...

    def close(self) -> None: ...


def backoff_delays() -> Iterator[float]:
    """The reconnect delay sequence -- 1, 2, 4, 8, 16, 30, 30, ..."""
    delay = _BACKOFF_START
    while True:
        yield delay
        delay = min(delay * 2, _BACKOFF_CAP)


def available_ports() -> list[tuple[str, str]]:
    """FR-501: ``(device, description)`` for every serial port found.

    Presented as a dropdown rather than asking the operator to type ``COM1``,
    which is what the predecessor did -- and a cabin PC often has several
    USB-to-RS232 adapters, only one of which is the indicator.
    """
    try:
        from serial.tools import list_ports
    except ImportError:  # pragma: no cover -- pyserial is a hard dependency
        return []
    return [(p.device, p.description or p.device) for p in list_ports.comports()]


class SerialWeightIndicator:
    """Reads an indicator on a background thread.

    Listeners are called from that thread. In the UI the listener is a Qt
    signal emission, which marshals to the main thread; nothing here assumes
    a Qt event loop exists, so the adapter stays testable on its own.
    """

    def __init__(
        self,
        settings: SerialSettings | None = None,
        *,
        clock: object = time.monotonic,
    ) -> None:
        self._settings = settings or SerialSettings()
        self._clock = clock
        self._extractor = FrameExtractor()
        self._listeners: list[WeightListener] = []

        # NOT `_stop`. See the module docstring and FR-525.
        self._shutdown = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()

        self._state = ConnectionState.DISCONNECTED
        self._last_reading: IndicatorReading | None = None
        self._last_reading_at: float | None = None
        # FR-526: so a persistent fault is logged once rather than per retry.
        self._last_logged_state: ConnectionState | None = None

    # ---------------------------------------------------------------- state

    @property
    def settings(self) -> SerialSettings:
        return self._settings

    @property
    def state(self) -> ConnectionState:
        with self._lock:
            return self._state

    @property
    def last_reading(self) -> IndicatorReading | None:
        with self._lock:
            return self._last_reading

    def _set_state(self, state: ConnectionState) -> None:
        with self._lock:
            changed = self._state is not state
            self._state = state
        if changed and state is not self._last_logged_state:
            log.info("indicator %s on %s", state.value, self._settings.port)
            self._last_logged_state = state

    # ------------------------------------------------------------ lifecycle

    def subscribe(self, listener: WeightListener) -> None:
        self._listeners.append(listener)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._shutdown.clear()
        self._extractor.reset()
        self._thread = threading.Thread(target=self._run, name="technowb-indicator", daemon=True)
        self._set_state(ConnectionState.CONNECTING)
        self._thread.start()

    def stop(self, *, timeout: float = 2.0) -> None:
        """Stop the reader and release the port.

        Unlike the predecessor's, this actually joins and says so when it
        cannot. A thread that will not die is a bug worth seeing, not one to
        swallow (defect D1).
        """
        self._shutdown.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
            if thread.is_alive():
                log.error(
                    "indicator thread did not stop within %.1fs -- "
                    "the port may stay locked until the process exits",
                    timeout,
                )
        self._thread = None
        self._set_state(ConnectionState.DISCONNECTED)

    # ----------------------------------------------------------------- loop

    def _run(self) -> None:
        delays = backoff_delays()
        while not self._shutdown.is_set():
            port = self._open()
            if port is None:
                self._set_state(ConnectionState.RECONNECTING)
                # Wait on the event rather than sleeping, so stop() is prompt.
                if self._shutdown.wait(next(delays)):
                    break
                continue

            delays = backoff_delays()  # a successful open resets the backoff
            try:
                self._read_until_failure(port)
            finally:
                self._close(port)

            if not self._shutdown.is_set():
                self._set_state(ConnectionState.RECONNECTING)
                if self._shutdown.wait(next(delays)):
                    break

    def _open(self) -> _SerialPort | None:
        self._set_state(ConnectionState.CONNECTING)
        try:
            import serial

            port = serial.Serial(
                port=self._settings.port,
                baudrate=self._settings.baud_rate,
                bytesize=self._settings.data_bits,
                parity=self._settings.parity,
                stopbits=self._settings.stop_bits,
                timeout=_READ_TIMEOUT,
                xonxoff=self._settings.flow_control == "xonxoff",
                rtscts=self._settings.flow_control == "rtscts",
                dsrdtr=self._settings.flow_control == "dsrdtr",
            )
        except Exception as exc:
            # Logged at debug: an unplugged cable retries forever, and the
            # state change is already logged once (FR-526).
            log.debug("indicator open failed on %s: %s", self._settings.port, exc)
            return None

        self._extractor.reset()
        self._set_state(ConnectionState.CONNECTED)
        return cast(_SerialPort, port)

    def _close(self, port: _SerialPort) -> None:
        try:
            port.close()
        except Exception as exc:
            # Windows raises PermissionError(13) when the adapter is unplugged
            # mid-read. Expected, not a fault.
            log.debug("indicator close on %s: %s", self._settings.port, exc)

    def _read_until_failure(self, port: _SerialPort) -> None:
        while not self._shutdown.is_set():
            try:
                data = port.read(_READ_SIZE)
            except Exception as exc:
                log.debug("indicator read failed on %s: %s", self._settings.port, exc)
                return

            now = float(self._clock())  # type: ignore[operator]

            frames = self._extractor.feed(data, at_seconds=now) if data else []
            frames.extend(self._extractor.flush_if_quiet(now=now))
            for frame in frames:
                self._handle_frame(frame, now=now)

            self._update_staleness(now=now)

    def _handle_frame(self, frame: bytes, *, now: float) -> None:
        parsed = parse_frame(
            frame,
            minimum_kg=self._settings.minimum_kg,
            maximum_kg=self._settings.maximum_kg,
        )
        if parsed is None:
            return

        reading = IndicatorReading(
            kilograms=parsed.kilograms,
            stability=parsed.stability,
            at_seconds=now,
            simulated=False,
        )
        with self._lock:
            self._last_reading = reading
            self._last_reading_at = now
        self._set_state(ConnectionState.CONNECTED)
        self._notify(reading)

    def _update_staleness(self, *, now: float) -> None:
        """FR-522: a connected port that has gone quiet is STALE, not fine.

        This is the state the predecessor had no concept of. The port is open,
        so nothing looks broken -- but no reading has arrived, and showing the
        last one as though it were live is how a truck gets weighed against
        the previous truck's figure.
        """
        with self._lock:
            last = self._last_reading_at
        if last is None:
            return
        if (now - last) >= self._settings.stale_after_seconds:
            self._set_state(ConnectionState.STALE)

    def _notify(self, reading: IndicatorReading) -> None:
        for listener in self._listeners:
            try:
                listener(reading)
            except Exception:
                # A broken listener must not kill acquisition; the weighbridge
                # keeps working even if one subscriber is faulty.
                log.exception("indicator listener raised")
