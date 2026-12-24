"""Weighment orchestration -- what the operator may do, and when.

The service is Qt-free precisely so these rules can be tested here rather
than through a UI. The predecessor's equivalent lived inside a 125 KB
`gui.py`, which is why its stability gate could never be retrofitted.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from technowb.core.stability import StabilityConfig, StabilityState
from technowb.core.types import GstTreatment, PaymentMode, TicketStatus, TicketType
from technowb.core.validation import WeightLimits
from technowb.core.weight_frames import IndicatorStability
from technowb.ports.indicator import ConnectionState, IndicatorReading
from technowb.services.weighment_service import (
    CaptureRefusal,
    GstPolicy,
    PendingTicket,
    WeighmentService,
)


class StubIndicator:
    """A hand-driven indicator -- readings are pushed, not timed."""

    def __init__(self, state: ConnectionState = ConnectionState.CONNECTED) -> None:
        self.state = state
        self.last_reading: IndicatorReading | None = None
        self._listeners: list[object] = []

    def subscribe(self, listener: object) -> None:
        self._listeners.append(listener)

    def push(
        self,
        kilograms: float,
        *,
        at_seconds: float,
        stability: IndicatorStability = IndicatorStability.UNKNOWN,
        simulated: bool = False,
    ) -> None:
        reading = IndicatorReading(
            kilograms=kilograms,
            stability=stability,
            at_seconds=at_seconds,
            simulated=simulated,
        )
        self.last_reading = reading
        for listener in self._listeners:
            listener(reading)  # type: ignore[operator]

    def settle(self, kilograms: float, *, until: float = 3.0, step: float = 0.1) -> None:
        """Hold a steady weight long enough to satisfy the stability gate."""
        moment = 0.0
        while moment <= until:
            self.push(kilograms, at_seconds=moment)
            moment += step

    def start(self) -> None: ...
    def stop(self, *, timeout: float = 2.0) -> None: ...


def service(**kwargs: object) -> tuple[WeighmentService, StubIndicator]:
    indicator = kwargs.pop("indicator", None) or StubIndicator()
    svc = WeighmentService(indicator=indicator, **kwargs)  # type: ignore[arg-type]
    return svc, indicator  # type: ignore[return-value]


class TestWeightDisplay:
    def test_no_reading_shows_dashes_not_a_zero(self) -> None:
        """A zero would look like an empty platform. It is not the same as
        'we have not heard from the indicator'."""
        svc, _ = service()
        assert svc.display(now=0.0).text == "----"

    def test_a_reading_is_rounded_to_whole_kilograms(self) -> None:
        """BR-415: rounded, not truncated."""
        svc, indicator = service()
        indicator.push(15_399.6, at_seconds=0.0)
        assert svc.display(now=0.0).text == "15400"

    def test_the_status_banner_reports_waiting_then_motion_then_stable(self) -> None:
        svc, indicator = service()
        assert svc.display(now=0.0).status_text == "WAITING"

        indicator.push(15_400, at_seconds=0.0)
        assert svc.display(now=0.1).status_text == "IN MOTION"

        indicator.settle(15_400)
        assert svc.display(now=3.0).status_text == "STABLE"

    def test_a_simulated_reading_is_flagged_on_the_display(self) -> None:
        """FR-528: the operator must be able to see it is not real."""
        svc, indicator = service()
        indicator.push(15_400, at_seconds=0.0, simulated=True)
        assert svc.display(now=0.0).simulated is True


class TestOfflineAlarm:
    """FR-522 -- the state the predecessor had no concept of."""

    @pytest.mark.parametrize(
        "state",
        [ConnectionState.STALE, ConnectionState.DISCONNECTED, ConnectionState.RECONNECTING],
    )
    def test_each_unusable_state_raises_the_alarm(self, state: ConnectionState) -> None:
        indicator = StubIndicator(state)
        svc, _ = service(indicator=indicator)
        indicator.push(15_400, at_seconds=0.0)
        display = svc.display(now=0.0)
        assert display.is_offline
        assert display.status_text == "INDICATOR OFFLINE"

    def test_a_stale_line_still_shows_its_last_number(self) -> None:
        """The number stays visible but the banner says it is not live. The
        predecessor showed the number with no banner at all, so a truck could
        be weighed against the previous truck's figure (defect D1)."""
        indicator = StubIndicator()
        svc, _ = service(indicator=indicator)
        indicator.settle(15_400)
        indicator.state = ConnectionState.STALE

        display = svc.display(now=3.0)
        assert display.text == "15400"
        assert display.is_offline


class TestCaptureGate:
    """FR-508, FR-523: the buttons are gated, and the refusal says why."""

    def test_capture_is_refused_before_any_reading(self) -> None:
        svc, _ = service()
        assert svc.capture_refusal(now=0.0) is CaptureRefusal.OFFLINE
        assert not svc.can_capture_first(now=0.0)

    def test_capture_is_refused_while_the_weight_is_moving(self) -> None:
        """The exact case the predecessor allowed (defect D4)."""
        svc, indicator = service()
        for tick in range(10):
            indicator.push(20_000 + tick * 200, at_seconds=tick * 0.1)
        assert svc.capture_refusal(now=1.0) is CaptureRefusal.IN_MOTION

    def test_capture_is_permitted_once_settled(self) -> None:
        svc, indicator = service()
        indicator.settle(15_400)
        assert svc.capture_refusal(now=3.0) is CaptureRefusal.NONE
        assert svc.can_capture_first(now=3.0)

    def test_capture_is_refused_while_offline(self) -> None:
        """FR-523."""
        indicator = StubIndicator()
        svc, _ = service(indicator=indicator)
        indicator.settle(15_400)
        indicator.state = ConnectionState.STALE
        assert svc.capture_refusal(now=3.0) is CaptureRefusal.OFFLINE

    def test_the_indicators_own_unstable_flag_overrides_our_judgement(self) -> None:
        """FR-506: the indicator knows whether its load cells have settled
        better than we can infer from the numbers."""
        svc, indicator = service()
        moment = 0.0
        while moment <= 3.0:
            indicator.push(15_400, at_seconds=moment, stability=IndicatorStability.UNSTABLE)
            moment += 0.1
        # Our own tracker sees a rock-steady number...
        assert svc.display(now=3.0).stability is StabilityState.STABLE
        # ...but the indicator says otherwise, and it wins.
        assert svc.capture_refusal(now=3.0) is CaptureRefusal.IN_MOTION

    def test_the_indicators_stable_flag_permits_capture_immediately(self) -> None:
        """A single ST reading is enough -- waiting out our own hold window on
        top would make the gate needlessly slow on indicators that already
        report stability."""
        svc, indicator = service()
        indicator.push(15_400, at_seconds=0.0, stability=IndicatorStability.STABLE)
        assert svc.capture_refusal(now=0.1) is CaptureRefusal.NONE

    def test_an_out_of_range_reading_is_refused(self) -> None:
        svc, indicator = service(limits=WeightLimits(maximum_kg=20_000))
        indicator.settle(19_999)
        assert svc.capture_refusal(now=3.0) is CaptureRefusal.NONE
        indicator.settle(25_000, until=6.0)
        assert svc.capture_refusal(now=6.0) is CaptureRefusal.OUT_OF_RANGE

    def test_capturing_twice_is_refused(self) -> None:
        svc, indicator = service()
        indicator.settle(15_400)
        svc.capture(now=3.0)
        assert svc.capture_refusal(now=3.0) is CaptureRefusal.ALREADY_CAPTURED

    def test_every_refusal_explains_itself(self) -> None:
        """A greyed-out button with no explanation is how an operator ends up
        power-cycling the indicator."""
        for refusal in CaptureRefusal:
            if refusal is CaptureRefusal.NONE:
                assert refusal.message == ""
            else:
                assert refusal.message


class TestCapture:
    def test_capturing_records_the_rounded_weight(self) -> None:
        svc, indicator = service()
        indicator.settle(15_399.6)
        assert svc.capture(now=3.0) == 15_400
        assert svc.draft.first_weight == 15_400

    def test_capturing_while_blocked_raises_with_the_reason(self) -> None:
        svc, _ = service()
        with pytest.raises(ValueError, match="OFFLINE"):
            svc.capture(now=0.0)

    def test_a_supervisor_can_force_an_unstable_capture(self) -> None:
        """FR-510."""
        svc, indicator = service()
        for tick in range(10):
            indicator.push(20_000 + tick * 200, at_seconds=tick * 0.1)
        assert svc.capture(now=1.0, force=True) > 0
        assert svc.captured_unstable is True

    def test_forcing_does_not_bypass_the_offline_block(self) -> None:
        """An override is for a moving truck, not for a dead indicator -- if
        no reading has arrived there is nothing to capture."""
        svc, _ = service()
        with pytest.raises(ValueError, match="OFFLINE"):
            svc.capture(now=0.0, force=True)

    def test_a_normal_capture_is_not_flagged_unstable(self) -> None:
        svc, indicator = service()
        indicator.settle(15_400)
        svc.capture(now=3.0)
        assert svc.captured_unstable is False


class TestSecondWeight:
    def test_a_two_visit_second_capture_needs_a_pending_ticket(self) -> None:
        svc, indicator = service()
        indicator.settle(25_400)
        assert svc.capture_refusal(now=3.0, second=True) is CaptureRefusal.NO_PENDING_TICKET

    def test_resuming_a_pending_ticket_permits_the_second_capture(self) -> None:
        svc, indicator = service()
        svc.load_pending(
            PendingTicket(
                ticket_number="TSW/26-27/000147",
                vehicle_number="TN01AB1234",
                first_weight_kg=10_000,
            )
        )
        indicator.settle(25_400)
        assert svc.can_capture_second(now=3.0)

    def test_resuming_restores_the_whole_ticket_not_three_fields(self) -> None:
        """FR-400. The predecessor restored only the first weight, the party
        and the bill number, discarding the material, product and container
        the operator entered on the first visit."""
        svc, _ = service()
        pending = PendingTicket(
            ticket_number="TSW/26-27/000147",
            vehicle_number="TN01AB1234",
            first_weight_kg=10_000,
            party_name="ACME STEEL",
            product="IRON ORE",
            material="FINES",
            container_no="CONT-4471",
            load_location="YARD 3",
            unload_location="PLANT 1",
            transporter="ACME LOGISTICS",
            payment_mode=PaymentMode.CREDIT,
        )
        svc.load_pending(pending)

        assert svc.restored is not None
        assert svc.restored.material == "FINES"
        assert svc.restored.container_no == "CONT-4471"
        assert svc.restored.load_location == "YARD 3"
        assert svc.restored.transporter == "ACME LOGISTICS"
        assert svc.draft.first_weight == 10_000
        assert svc.draft.vehicle_number == "TN01AB1234"
        assert svc.draft.payment_mode is PaymentMode.CREDIT


class TestNetWeight:
    def test_an_incomplete_ticket_has_no_net_yet(self) -> None:
        """Not an error -- the operator has simply not finished."""
        svc, _ = service()
        assert svc.net_weight() is None

    def test_two_weights_give_the_absolute_difference(self) -> None:
        svc, _ = service()
        svc.draft.first_weight = 10_000
        svc.draft.second_weight = 25_400
        assert svc.net_weight() == 15_400

    def test_the_direction_of_travel_does_not_matter(self) -> None:
        """BR-412: a vehicle may arrive loaded or arrive empty."""
        svc, _ = service()
        svc.draft.first_weight = 25_400
        svc.draft.second_weight = 10_000
        assert svc.net_weight() == 15_400

    def test_a_weigh_only_ticket_has_no_net_at_all(self) -> None:
        """BR-406."""
        svc, _ = service()
        svc.draft.ticket_type = TicketType.WEIGH_ONLY
        svc.draft.first_weight = 15_400
        assert svc.net_weight() is None

    def test_stored_tare_nets_against_the_vehicle_master(self) -> None:
        svc, _ = service()
        svc.stored_tare_kg = 10_000
        svc.use_stored_tare()
        svc.draft.first_weight = 25_400
        assert svc.net_weight() == 15_400

    def test_a_gross_below_the_stored_tare_yields_no_net(self) -> None:
        """BR-404: validation rule 7 refuses the save; the display simply has
        nothing to show."""
        svc, _ = service()
        svc.stored_tare_kg = 10_000
        svc.use_stored_tare()
        svc.draft.first_weight = 9_000
        assert svc.net_weight() is None

    def test_using_a_stored_tare_that_does_not_exist_is_refused(self) -> None:
        svc, _ = service()
        with pytest.raises(ValueError, match="no stored tare"):
            svc.use_stored_tare()

    def test_applying_a_stored_tare_requires_an_explicit_action(self) -> None:
        """BR-402: never applied silently -- it decides what the customer is
        charged."""
        svc, _ = service()
        svc.stored_tare_kg = 10_000
        assert svc.draft.ticket_type is TicketType.TWO_VISIT
        svc.use_stored_tare()
        assert svc.draft.ticket_type is TicketType.STORED_TARE


class TestChargeBreakdown:
    def test_no_charge_entered_yields_nothing(self) -> None:
        svc, _ = service()
        assert svc.charge_breakdown() is None

    def test_gst_disabled_passes_the_charge_through(self) -> None:
        svc, _ = service()
        svc.draft.weighment_charge = Decimal("200")
        taxable, gst, total = svc.charge_breakdown()  # type: ignore[misc]
        assert (taxable, gst, total) == (Decimal("200.00"), Decimal("0.00"), Decimal("200.00"))

    def test_gst_exclusive_adds_the_tax(self) -> None:
        svc, _ = service(gst=GstPolicy(enabled=True, rate_percent=Decimal("18")))
        svc.draft.weighment_charge = Decimal("200")
        taxable, gst, total = svc.charge_breakdown()  # type: ignore[misc]
        assert (taxable, gst, total) == (Decimal("200.00"), Decimal("36.00"), Decimal("236.00"))

    def test_gst_inclusive_extracts_the_tax(self) -> None:
        svc, _ = service(
            gst=GstPolicy(
                enabled=True,
                rate_percent=Decimal("18"),
                treatment=GstTreatment.INCLUSIVE,
            )
        )
        svc.draft.weighment_charge = Decimal("236")
        taxable, gst, total = svc.charge_breakdown()  # type: ignore[misc]
        assert (taxable, gst, total) == (Decimal("200.00"), Decimal("36.00"), Decimal("236.00"))

    def test_a_non_numeric_charge_yields_nothing_rather_than_raising(self) -> None:
        """FR-409 blocks the save; the live panel just shows nothing."""
        svc, _ = service()
        svc.draft.weighment_charge = "two hundred"
        assert svc.charge_breakdown() is None


class TestResultingStatus:
    def test_a_two_visit_first_weight_saves_as_pending(self) -> None:
        svc, _ = service()
        svc.draft.first_weight = 10_000
        assert svc.resulting_status() is TicketStatus.PENDING

    def test_a_two_visit_second_weight_completes(self) -> None:
        svc, _ = service()
        svc.draft.first_weight = 10_000
        svc.draft.second_weight = 25_400
        assert svc.resulting_status() is TicketStatus.COMPLETED

    @pytest.mark.parametrize(
        "mode",
        [TicketType.STORED_TARE, TicketType.SINGLE_VISIT, TicketType.WEIGH_ONLY],
    )
    def test_the_other_modes_complete_in_one_sitting(self, mode: TicketType) -> None:
        svc, _ = service()
        svc.draft.ticket_type = mode
        svc.draft.first_weight = 15_400
        assert svc.resulting_status() is TicketStatus.COMPLETED


class TestClear:
    def test_clearing_starts_a_fresh_ticket(self) -> None:
        svc, indicator = service()
        indicator.settle(15_400)
        svc.capture(now=3.0)
        svc.draft.vehicle_number = "TN01AB1234"
        svc.clear()

        assert svc.draft.first_weight is None
        assert svc.draft.vehicle_number == ""
        assert svc.pending_ticket_number is None
        assert svc.captured_unstable is False

    def test_clearing_resets_the_sticky_choices(self) -> None:
        """FR-608: a remembered Sales/Purchase flag silently mislabels the
        next transaction."""
        svc, _ = service()
        svc.draft.payment_mode = PaymentMode.CREDIT
        svc.clear()
        assert svc.draft.payment_mode is None

    def test_clearing_does_not_reset_the_stability_tracker(self) -> None:
        """The platform's state has not changed because the operator cleared
        the form -- a truck sitting on it is still sitting on it."""
        svc, indicator = service()
        indicator.settle(15_400)
        assert svc.display(now=3.0).stability is StabilityState.STABLE
        svc.clear()
        assert svc.display(now=3.0).stability is StabilityState.STABLE


class TestValidationWiring:
    def test_a_complete_draft_passes(self) -> None:
        svc, _ = service()
        svc.draft.vehicle_number = "TN01AB1234"
        svc.draft.first_weight = 10_000
        svc.draft.second_weight = 25_400
        svc.draft.weighment_charge = Decimal("200")
        svc.draft.payment_mode = PaymentMode.CASH
        assert svc.validate().can_save

    def test_the_configured_limits_reach_the_validator(self) -> None:
        svc, _ = service(limits=WeightLimits(rated_capacity_kg=20_000))
        svc.draft.vehicle_number = "TN01AB1234"
        svc.draft.first_weight = 10_000
        svc.draft.second_weight = 25_000
        svc.draft.weighment_charge = Decimal("200")
        result = svc.validate()
        assert result.can_save  # overload warns, never blocks (FR-512)
        assert any("OVERLOAD" in issue.message for issue in result.warnings)


class TestStabilityConfiguration:
    def test_a_site_can_widen_the_tolerance(self) -> None:
        """A pit-mounted bridge settles differently from a surface one."""
        svc, indicator = service(
            stability_config=StabilityConfig(tolerance_kg=100, hold_seconds=1.0)
        )
        moment = 0.0
        while moment <= 1.5:
            indicator.push(15_400 + (50 if int(moment * 10) % 2 else -40), at_seconds=moment)
            moment += 0.1
        # A 90 kg band would fail the 20 kg default but passes at 100.
        assert svc.display(now=1.5).stability is StabilityState.STABLE


class TestWithoutAnIndicator:
    def test_the_service_works_with_no_indicator_attached(self) -> None:
        """The settings screen and the reports run before one is configured."""
        svc = WeighmentService()
        assert svc.capture_refusal(now=0.0) is CaptureRefusal.NO_INDICATOR
        assert svc.display(now=0.0).is_offline
        assert svc.net_weight() is None


class TestBannerAndButtonAgree:
    """The banner and the Capture button must never contradict each other.

    Found by running the app: the banner read "IN MOTION" while Capture was
    enabled, because our tracker had not caught up but the indicator had
    already reported ST. An operator told to wait while the button is live
    will either distrust the banner or distrust the button.
    """

    def test_an_indicator_stable_reading_shows_stable_immediately(self) -> None:
        svc, indicator = service()
        indicator.push(15_400, at_seconds=0.0, stability=IndicatorStability.STABLE)
        display = svc.display(now=0.1)
        assert display.status_text == "STABLE"
        assert svc.can_capture_first(now=0.1)

    def test_an_indicator_unstable_reading_shows_motion_despite_steady_numbers(
        self,
    ) -> None:
        svc, indicator = service()
        moment = 0.0
        while moment <= 3.0:
            indicator.push(15_400, at_seconds=moment, stability=IndicatorStability.UNSTABLE)
            moment += 0.1
        display = svc.display(now=3.0)
        assert display.status_text == "IN MOTION"
        assert not svc.can_capture_first(now=3.0)

    @pytest.mark.parametrize(
        ("indicator_says", "steady"),
        [
            (IndicatorStability.STABLE, False),
            (IndicatorStability.STABLE, True),
            (IndicatorStability.UNSTABLE, True),
            (IndicatorStability.UNKNOWN, True),
            (IndicatorStability.UNKNOWN, False),
        ],
    )
    def test_they_agree_in_every_combination(
        self, indicator_says: IndicatorStability, steady: bool
    ) -> None:
        svc, indicator = service()
        moment = 0.0
        while moment <= 3.0:
            weight = 15_400 if steady else 15_400 + int(moment * 1000)
            indicator.push(weight, at_seconds=moment, stability=indicator_says)
            moment += 0.1

        display = svc.display(now=3.0)
        banner_says_ready = display.status_text == "STABLE"
        button_is_live = svc.can_capture_first(now=3.0)
        assert (
            banner_says_ready == button_is_live
        ), f"banner {display.status_text!r} disagrees with capture={button_is_live}"
