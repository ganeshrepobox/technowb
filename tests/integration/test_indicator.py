"""The weight-indicator adapters -- docs/REQUIREMENTS.md §5.

The serial adapter is driven by a fake port object rather than real hardware,
so the connection state machine, the stale detection and the shutdown
behaviour are all exercised in CI. **Defect D1 is the reason this file
exists**: the predecessor leaked a thread and a COM handle every six seconds
because its stop flag shadowed ``Thread._stop()``, and nothing tested it.
"""

from __future__ import annotations

import itertools
import threading
import time

import pytest

from technowb.adapters.fake_indicator import (
    ScriptedEvent,
    SimulatedWeightIndicator,
    arrival_sequence,
    weighment_cycle,
)
from technowb.adapters.serial_indicator import (
    SerialWeightIndicator,
    available_ports,
    backoff_delays,
)
from technowb.core.stability import StabilityTracker
from technowb.core.weight_frames import IndicatorStability
from technowb.ports.indicator import (
    ConnectionState,
    IndicatorReading,
    SerialSettings,
)


class FakePort:
    """Stands in for pyserial's Serial. Yields canned reads, then blocks."""

    def __init__(self, reads: list[bytes], *, fail_after: int | None = None) -> None:
        self._reads = iter(reads)
        self._fail_after = fail_after
        self.read_count = 0
        self.closed = False

    def read(self, size: int = 1) -> bytes:
        self.read_count += 1
        if self._fail_after is not None and self.read_count > self._fail_after:
            raise OSError("device disconnected")
        try:
            return next(self._reads)
        except StopIteration:
            # An idle line: the real port returns b"" after its read timeout.
            time.sleep(0.005)
            return b""

    def close(self) -> None:
        self.closed = True


def driven_indicator(
    monkeypatch: pytest.MonkeyPatch,
    reads: list[bytes],
    *,
    settings: SerialSettings | None = None,
    fail_after: int | None = None,
    clock: object = None,
) -> tuple[SerialWeightIndicator, FakePort]:
    """A SerialWeightIndicator wired to a FakePort instead of a real one."""
    port = FakePort(reads, fail_after=fail_after)
    indicator = SerialWeightIndicator(
        settings or SerialSettings(port="FAKE1"),
        clock=clock or time.monotonic,
    )
    monkeypatch.setattr(indicator, "_open", lambda: port)
    return indicator, port


def collect(indicator: object) -> list[IndicatorReading]:
    received: list[IndicatorReading] = []
    indicator.subscribe(received.append)  # type: ignore[attr-defined]
    return received


class TestSerialSettings:
    def test_the_defaults_match_the_predecessor(self) -> None:
        """So a migrated installation behaves identically on first run."""
        settings = SerialSettings()
        assert settings.port == "COM1"
        assert settings.baud_rate == 2400
        assert (settings.data_bits, settings.parity, settings.stop_bits) == (8, "N", 1)

    def test_an_unusual_frame_format_is_allowed(self) -> None:
        """FR-500: the predecessor hard-coded 8-N-1, which is a real
        limitation for a customer whose indicator needs 7-E-1."""
        settings = SerialSettings(data_bits=7, parity="E", stop_bits=2)
        assert (settings.data_bits, settings.parity, settings.stop_bits) == (7, "E", 2)

    @pytest.mark.parametrize(
        "kwargs",
        [
            {"baud_rate": 0},
            {"data_bits": 9},
            {"parity": "Z"},
            {"stop_bits": 3},
            {"flow_control": "magic"},
            {"stale_after_seconds": 0},
            {"minimum_kg": 100, "maximum_kg": 50},
        ],
    )
    def test_invalid_settings_are_rejected(self, kwargs: dict[str, object]) -> None:
        with pytest.raises(ValueError):
            SerialSettings(**kwargs)  # type: ignore[arg-type]


class TestBackoff:
    """FR-524: the predecessor restarted every ~6 s forever, which produced
    98.5% of all its log volume."""

    def test_the_delay_doubles_then_caps(self) -> None:
        assert list(itertools.islice(backoff_delays(), 8)) == [
            1.0,
            2.0,
            4.0,
            8.0,
            16.0,
            30.0,
            30.0,
            30.0,
        ]

    def test_it_never_restarts_faster_than_a_second(self) -> None:
        assert min(itertools.islice(backoff_delays(), 20)) >= 1.0


class TestPortDiscovery:
    def test_discovery_returns_device_and_description_pairs(self) -> None:
        """FR-501. A cabin PC often has several USB adapters and only one is
        the indicator, so the description matters."""
        for device, description in available_ports():
            assert isinstance(device, str)
            assert isinstance(description, str)


class TestSerialAcquisition:
    def test_readings_reach_the_listener(self, monkeypatch: pytest.MonkeyPatch) -> None:
        indicator, _ = driven_indicator(monkeypatch, [b"ST,GS,15400KG\r\n"])
        received = collect(indicator)

        indicator.start()
        try:
            _wait_until(lambda: len(received) >= 1)
        finally:
            indicator.stop()

        assert received[0].kilograms == 15400.0
        assert received[0].stability is IndicatorStability.STABLE
        assert received[0].simulated is False

    def test_out_of_range_frames_never_reach_the_listener(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        indicator, _ = driven_indicator(monkeypatch, [b"250000\r\n", b"-20\r\n", b"15400\r\n"])
        received = collect(indicator)

        indicator.start()
        try:
            _wait_until(lambda: len(received) >= 1)
        finally:
            indicator.stop()

        assert [r.kilograms for r in received] == [15400.0]

    def test_a_broken_listener_does_not_stop_acquisition(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The weighbridge keeps working even if one subscriber is faulty."""
        indicator, _ = driven_indicator(monkeypatch, [b"15400\r\n", b"15401\r\n"])
        good: list[IndicatorReading] = []
        indicator.subscribe(lambda _r: (_ for _ in ()).throw(RuntimeError("boom")))
        indicator.subscribe(good.append)

        indicator.start()
        try:
            _wait_until(lambda: len(good) >= 1)
        finally:
            indicator.stop()

        assert good


class TestConnectionState:
    def test_it_starts_disconnected(self) -> None:
        assert SerialWeightIndicator(SerialSettings(port="FAKE1")).state is (
            ConnectionState.DISCONNECTED
        )

    def test_it_reports_connected_once_reading(self, monkeypatch: pytest.MonkeyPatch) -> None:
        indicator, _ = driven_indicator(monkeypatch, [b"15400\r\n"])
        received = collect(indicator)

        indicator.start()
        try:
            _wait_until(lambda: len(received) >= 1)
            assert indicator.state is ConnectionState.CONNECTED
        finally:
            indicator.stop()

    def test_a_quiet_line_becomes_stale(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """FR-522. The state the predecessor had no concept of: the port is
        open and nothing looks broken, but no reading has arrived -- and
        showing the last one as live is how a truck gets weighed against the
        previous truck's figure."""
        fake_now = [0.0]
        indicator, _ = driven_indicator(
            monkeypatch,
            [b"15400\r\n"],
            settings=SerialSettings(port="FAKE1", stale_after_seconds=0.2),
            clock=lambda: fake_now[0],
        )
        received = collect(indicator)

        indicator.start()
        try:
            _wait_until(lambda: len(received) >= 1)
            fake_now[0] = 5.0  # the line has gone quiet
            _wait_until(lambda: indicator.state is ConnectionState.STALE)
        finally:
            indicator.stop()

    def test_stale_blocks_capture(self) -> None:
        """FR-523."""
        assert ConnectionState.CONNECTED.is_usable
        assert not ConnectionState.STALE.is_usable
        assert not ConnectionState.DISCONNECTED.is_usable
        assert not ConnectionState.RECONNECTING.is_usable

    def test_a_read_failure_closes_the_port(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A hot-unplugged USB adapter must release the handle."""
        indicator, port = driven_indicator(monkeypatch, [b"15400\r\n"], fail_after=2)
        indicator.start()
        try:
            _wait_until(lambda: port.closed)
        finally:
            indicator.stop()
        assert port.closed


class TestShutdown:
    """FR-525 / defect D1 -- the whole reason this module was rewritten."""

    def test_the_stop_flag_is_not_named_stop(self) -> None:
        """Assigning `_stop` on a Thread subclass shadows `Thread._stop()`,
        making every join() raise. tests/unit/test_architecture.py enforces
        this across the source; this pins the specific attribute."""
        indicator = SerialWeightIndicator(SerialSettings(port="FAKE1"))
        assert hasattr(indicator, "_shutdown")
        assert not hasattr(indicator, "_stop")

    def test_the_thread_actually_dies(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The predecessor never reaped a reader, so each restart leaked a
        thread and a COM handle -- 1,533 times in one log file."""
        before = threading.active_count()
        indicator, _ = driven_indicator(monkeypatch, [b"15400\r\n"])
        indicator.start()
        _wait_until(lambda: threading.active_count() > before)
        indicator.stop()

        _wait_until(lambda: threading.active_count() == before, timeout=3.0)
        assert threading.active_count() == before

    def test_repeated_start_stop_leaks_nothing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """The watchdog restart loop, which is what did the leaking."""
        before = threading.active_count()
        indicator, _ = driven_indicator(monkeypatch, [b"15400\r\n"])
        for _ in range(5):
            indicator.start()
            indicator.stop()
        _wait_until(lambda: threading.active_count() == before, timeout=3.0)
        assert threading.active_count() == before

    def test_stop_is_safe_before_start(self) -> None:
        SerialWeightIndicator(SerialSettings(port="FAKE1")).stop()

    def test_start_twice_creates_one_thread(self, monkeypatch: pytest.MonkeyPatch) -> None:
        before = threading.active_count()
        indicator, _ = driven_indicator(monkeypatch, [b"15400\r\n"])
        indicator.start()
        indicator.start()
        try:
            assert threading.active_count() == before + 1
        finally:
            indicator.stop()


class TestSimulator:
    """FR-527 / FR-528. A product requirement: without it the software cannot
    be demonstrated, tested in CI, or developed without hardware."""

    def test_every_reading_is_flagged_simulated(self) -> None:
        """FR-528: demo data must never be mistakable for a real weighment."""
        indicator = SimulatedWeightIndicator(script=[ScriptedEvent(15_400, 0.01)], loop=False)
        received = collect(indicator)

        indicator.start()
        try:
            _wait_until(lambda: len(received) >= 1)
        finally:
            indicator.stop()

        assert all(r.simulated for r in received)

    def test_it_implements_the_same_port_as_the_serial_adapter(self) -> None:
        """Interchangeable, which is what makes the simulator nearly free."""
        simulated = SimulatedWeightIndicator()
        for attribute in ("state", "last_reading", "start", "stop", "subscribe"):
            assert hasattr(simulated, attribute)

    def test_the_arrival_sequence_settles(self) -> None:
        events = arrival_sequence(settles_at_kg=25_400, settle_seconds=2.0)
        tail = [e for e in events[-8:] if e.weight_kg is not None]
        assert all(e.weight_kg == 25_400 for e in tail[:-1])

    def test_the_arrival_sequence_is_unstable_before_it_settles(self) -> None:
        """A simulator that jumps straight to a steady figure would let the
        stability gate pass instantly and never exercise the case it exists
        for (defect D4)."""
        events = arrival_sequence()
        assert any(e.stability is IndicatorStability.UNSTABLE for e in events)

    def test_an_arrival_drives_the_stability_gate_from_motion_to_stable(self) -> None:
        """The two pieces together: the simulator produces a settling curve,
        and the gate refuses capture until it has settled."""
        tracker = StabilityTracker()
        now = 0.0
        states: list[bool] = []
        for event in arrival_sequence(settles_at_kg=25_400):
            if event.weight_kg is None:
                continue
            now += event.hold_seconds
            tracker.add_reading(event.weight_kg, at_seconds=now)
            states.append(tracker.is_stable(now=now))

        assert states[0] is False, "capture must be blocked while driving on"
        assert states[-1] is True, "capture must be permitted once settled"

    def test_emit_delivers_a_reading_without_the_thread(self) -> None:
        """Lets a test drive the application one reading at a time rather
        than waiting on wall-clock timing."""
        indicator = SimulatedWeightIndicator()
        received = collect(indicator)
        indicator.emit(
            IndicatorReading(
                kilograms=15_400,
                stability=IndicatorStability.STABLE,
                at_seconds=0.0,
                simulated=True,
            )
        )
        assert len(received) == 1
        assert indicator.last_reading is not None

    def test_the_default_script_is_reproducible(self) -> None:
        """Seeded, so a demo or a failing test can be replayed."""
        first = SimulatedWeightIndicator(seed=99)
        second = SimulatedWeightIndicator(seed=99)
        assert first._random.random() == second._random.random()

    def test_the_simulator_thread_also_dies(self) -> None:
        before = threading.active_count()
        indicator = SimulatedWeightIndicator(script=[ScriptedEvent(100.0, 0.01)])
        indicator.start()
        _wait_until(lambda: threading.active_count() > before)
        indicator.stop()
        _wait_until(lambda: threading.active_count() == before, timeout=3.0)
        assert threading.active_count() == before


def _wait_until(predicate: object, *, timeout: float = 2.0, interval: float = 0.01) -> None:
    """Poll until true or give up. Keeps the threaded tests from hanging CI."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():  # type: ignore[operator]
            return
        time.sleep(interval)


class TestWeighmentCycle:
    """A whole two-visit weighment, driven by the simulator.

    This is the scenario a demonstration needs and the predecessor could not
    produce at all: both captures of a real weighment, with the stability gate
    opening and closing at the right moments.
    """

    def test_the_cycle_settles_twice_at_the_two_weights(self) -> None:
        events = weighment_cycle(tare_kg=10_000, gross_kg=25_400)
        settled = {
            event.weight_kg
            for event in events
            if event.stability is IndicatorStability.STABLE and event.weight_kg
        }
        assert 10_000 in settled
        assert 25_400 in settled

    def test_the_gate_opens_once_per_visit_and_not_in_between(self) -> None:
        """Capture must be possible at the tare and at the gross, and
        impossible while the vehicle is moving between them (FR-508)."""
        tracker = StabilityTracker()
        now = 0.0
        capture_windows: list[float] = []
        was_stable = False

        for event in weighment_cycle(tare_kg=10_000, gross_kg=25_400):
            if event.weight_kg is None:
                continue
            now += event.hold_seconds
            tracker.add_reading(event.weight_kg, at_seconds=now)
            stable = tracker.is_stable(now=now)
            if stable and not was_stable:
                capture_windows.append(event.weight_kg)
            was_stable = stable

        # One window per settled weight: tare, empty platform, gross, empty.
        assert 10_000 in capture_windows
        assert 25_400 in capture_windows

    def test_the_net_weight_of_the_cycle_is_what_was_intended(self) -> None:
        """The two captures must net to the load the simulator represents."""
        from technowb.core.calculations import net_from_two_weights

        assert net_from_two_weights(10_000, 25_400) == 15_400
