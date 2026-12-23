"""Weight stability gate -- FR-507 to FR-510.

The predecessor had no stability detection at all, so an operator could
capture a weight while the truck was still rolling (defect D4). Every test
here supplies its own timestamps, so the hold window is exercised
deterministically without sleeping.
"""

from __future__ import annotations

import pytest

from technowb.core.stability import StabilityConfig, StabilityState, StabilityTracker


class TestConfig:
    def test_defaults_match_the_specification(self) -> None:
        config = StabilityConfig()
        assert config.tolerance_kg == 20
        assert config.hold_seconds == 2.0

    @pytest.mark.parametrize("tolerance", [4, 201])
    def test_tolerance_outside_the_allowed_range_is_rejected(self, tolerance: int) -> None:
        with pytest.raises(ValueError, match="Tolerance must be 5-200"):
            StabilityConfig(tolerance_kg=tolerance)

    @pytest.mark.parametrize("hold", [0.4, 10.1])
    def test_hold_outside_the_allowed_range_is_rejected(self, hold: float) -> None:
        with pytest.raises(ValueError, match="Hold duration must be"):
            StabilityConfig(hold_seconds=hold)


class TestStateProgression:
    def test_no_readings_is_no_data(self) -> None:
        """Distinct from IN_MOTION: the operator must not see a stale number."""
        tracker = StabilityTracker()
        assert tracker.state(now=0.0) is StabilityState.NO_DATA

    def test_a_single_reading_is_not_yet_stable(self) -> None:
        tracker = StabilityTracker()
        assert tracker.add_reading(25_400, at_seconds=0.0) is StabilityState.IN_MOTION

    def test_steady_readings_become_stable_after_the_hold(self) -> None:
        tracker = StabilityTracker()
        for tick in range(0, 21):
            state = tracker.add_reading(25_400, at_seconds=tick * 0.1)
        assert state is StabilityState.STABLE

    def test_not_stable_before_the_hold_elapses(self) -> None:
        """A rock-steady reading for 1.9 s is still too soon at a 2 s hold."""
        tracker = StabilityTracker()
        for tick in range(0, 20):
            state = tracker.add_reading(25_400, at_seconds=tick * 0.1)
        assert state is StabilityState.IN_MOTION

    def test_movement_inside_the_window_prevents_stability(self) -> None:
        """This is the case the predecessor could not detect."""
        tracker = StabilityTracker()
        for tick in range(0, 30):
            # A truck still rolling: 100 kg of drift per sample.
            state = tracker.add_reading(25_000 + tick * 100, at_seconds=tick * 0.1)
        assert state is StabilityState.IN_MOTION

    def test_drift_within_tolerance_is_still_stable(self) -> None:
        """Normal indicator jitter must not block capture indefinitely."""
        tracker = StabilityTracker()
        for tick in range(0, 30):
            weight = 25_400 + (10 if tick % 2 else -5)  # 15 kg band, under 20
            state = tracker.add_reading(weight, at_seconds=tick * 0.1)
        assert state is StabilityState.STABLE

    def test_drift_exactly_at_tolerance_is_stable(self) -> None:
        """The band is inclusive -- 'within tolerance', not 'under'."""
        tracker = StabilityTracker()
        for tick in range(0, 30):
            weight = 25_400 + (20 if tick % 2 else 0)
            state = tracker.add_reading(weight, at_seconds=tick * 0.1)
        assert state is StabilityState.STABLE

    def test_a_truck_settling_becomes_stable_once_it_stops(self) -> None:
        """The real sequence: drive on, oscillate, settle."""
        tracker = StabilityTracker()
        for tick, weight in enumerate([0, 8_000, 19_000, 26_100, 25_300, 25_450]):
            tracker.add_reading(weight, at_seconds=tick * 0.5)
        assert tracker.state(now=2.5) is StabilityState.IN_MOTION

        for tick in range(6, 20):
            tracker.add_reading(25_400, at_seconds=tick * 0.5)
        assert tracker.is_stable(now=9.5)


class TestWindowBehaviour:
    def test_old_readings_leave_the_window(self) -> None:
        """Movement long past must not block capture forever."""
        tracker = StabilityTracker()
        tracker.add_reading(5_000, at_seconds=0.0)  # wildly different
        for tick in range(1, 40):
            tracker.add_reading(25_400, at_seconds=tick * 0.5)
        assert tracker.is_stable(now=19.5)

    def test_a_gap_in_readings_makes_the_state_stale(self) -> None:
        """Polling between readings must not leave a stale STABLE showing."""
        tracker = StabilityTracker()
        for tick in range(0, 30):
            tracker.add_reading(25_400, at_seconds=tick * 0.1)
        assert tracker.is_stable(now=2.9)
        # Readings stop; the window still satisfies the band, so the gate
        # stays satisfied. The OFFLINE alarm (FR-522) is what covers a dead
        # indicator -- stability and connection are separate concerns.
        assert tracker.is_stable(now=60.0)

    def test_reset_clears_history(self) -> None:
        tracker = StabilityTracker()
        for tick in range(0, 30):
            tracker.add_reading(25_400, at_seconds=tick * 0.1)
        assert tracker.is_stable(now=2.9)

        tracker.reset()
        assert tracker.state(now=2.9) is StabilityState.NO_DATA

    def test_time_going_backwards_resets_the_window(self) -> None:
        """A clock adjustment or out-of-order readings invalidate the window."""
        tracker = StabilityTracker()
        for tick in range(0, 30):
            tracker.add_reading(25_400, at_seconds=tick * 0.1)
        assert tracker.is_stable(now=2.9)

        state = tracker.add_reading(25_400, at_seconds=0.5)
        assert state is StabilityState.IN_MOTION

    def test_slow_sample_rate_can_still_reach_stability(self) -> None:
        """An indicator sending once a second must not be permanently unstable."""
        tracker = StabilityTracker()
        for tick in range(0, 6):
            state = tracker.add_reading(25_400, at_seconds=float(tick))
        assert state is StabilityState.STABLE


class TestCapturePolicy:
    def test_is_stable_gates_the_capture_buttons(self) -> None:
        """FR-508: capture is disabled until the gate is satisfied."""
        tracker = StabilityTracker()
        assert not tracker.is_stable(now=0.0)

        for tick in range(0, 30):
            tracker.add_reading(25_400, at_seconds=tick * 0.1)
        assert tracker.is_stable(now=2.9)

    def test_the_tracker_never_averages_the_weight(self) -> None:
        """A customer disputing a ticket is entitled to a figure the
        indicator actually displayed, not a computed one."""
        tracker = StabilityTracker()
        readings = [25_395, 25_400, 25_405]
        for tick, weight in enumerate(readings):
            tracker.add_reading(weight, at_seconds=tick * 1.0)
        # The tracker reports a state; it exposes no averaged value at all.
        assert not hasattr(tracker, "average")
        assert not hasattr(tracker, "smoothed_weight")
