"""Weighment lifecycle -- docs/REQUIREMENTS.md section 4.1 and 4.7."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from technowb.core.types import TicketStatus, TicketType
from technowb.core.weighment import (
    EXCLUDED_FROM_TOTALS,
    PendingTicketView,
    TransitionError,
    can_transition,
    is_stale,
    require_transition,
    resolve_initial_status,
    stale_bucket,
)

NOW = datetime(2026, 12, 23, 14, 0, 0)


class TestPermittedTransitions:
    """BR-400: transitions are one-directional."""

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (TicketStatus.DRAFT, TicketStatus.PENDING),
            (TicketStatus.DRAFT, TicketStatus.COMPLETED),
            (TicketStatus.PENDING, TicketStatus.COMPLETED),
            (TicketStatus.PENDING, TicketStatus.VOIDED),
            (TicketStatus.COMPLETED, TicketStatus.CANCELLED),
        ],
    )
    def test_allowed(self, current: TicketStatus, target: TicketStatus) -> None:
        assert can_transition(current, target)
        require_transition(current, target)

    @pytest.mark.parametrize(
        ("current", "target"),
        [
            (TicketStatus.COMPLETED, TicketStatus.PENDING),  # no going back
            (TicketStatus.COMPLETED, TicketStatus.VOIDED),  # completed cancels, not voids
            (TicketStatus.PENDING, TicketStatus.CANCELLED),  # pending voids, not cancels
            (TicketStatus.PENDING, TicketStatus.DRAFT),
            (TicketStatus.CANCELLED, TicketStatus.COMPLETED),
            (TicketStatus.VOIDED, TicketStatus.PENDING),
            (TicketStatus.DRAFT, TicketStatus.CANCELLED),
        ],
    )
    def test_forbidden(self, current: TicketStatus, target: TicketStatus) -> None:
        assert not can_transition(current, target)
        with pytest.raises(TransitionError):
            require_transition(current, target)

    def test_terminal_states_explain_the_replacement_route(self) -> None:
        """The likely caller error is attempting to un-cancel; the answer is
        a replacement ticket, not a different status (FR-1206)."""
        with pytest.raises(TransitionError, match="Create a new ticket referencing it"):
            require_transition(TicketStatus.CANCELLED, TicketStatus.COMPLETED)

    def test_a_status_cannot_transition_to_itself(self) -> None:
        for status in TicketStatus:
            assert not can_transition(status, status)


class TestInitialStatus:
    """Which modes produce a pending ticket -- sections 4.2 to 4.5."""

    def test_two_visit_without_a_second_weight_is_pending(self) -> None:
        assert (
            resolve_initial_status(TicketType.TWO_VISIT, has_second_weight=False)
            is TicketStatus.PENDING
        )

    def test_two_visit_with_a_second_weight_completes(self) -> None:
        assert (
            resolve_initial_status(TicketType.TWO_VISIT, has_second_weight=True)
            is TicketStatus.COMPLETED
        )

    def test_stored_tare_completes_in_one_sitting(self) -> None:
        """BR-402: nets against the vehicle master, no second visit."""
        assert (
            resolve_initial_status(TicketType.STORED_TARE, has_second_weight=False)
            is TicketStatus.COMPLETED
        )

    def test_single_visit_completes(self) -> None:
        """Defect D3: the predecessor blocked this mode outright."""
        assert (
            resolve_initial_status(TicketType.SINGLE_VISIT, has_second_weight=True)
            is TicketStatus.COMPLETED
        )

    def test_weigh_only_never_creates_a_pending_record(self) -> None:
        """BR-407."""
        assert (
            resolve_initial_status(TicketType.WEIGH_ONLY, has_second_weight=False)
            is TicketStatus.COMPLETED
        )


class TestTotalsExclusion:
    """FR-1203, FR-1105: cancelled and voided tickets never reach a total."""

    def test_cancelled_and_voided_are_excluded(self) -> None:
        assert TicketStatus.CANCELLED in EXCLUDED_FROM_TOTALS
        assert TicketStatus.VOIDED in EXCLUDED_FROM_TOTALS

    def test_draft_is_excluded(self) -> None:
        assert TicketStatus.DRAFT in EXCLUDED_FROM_TOTALS

    def test_completed_is_counted(self) -> None:
        assert TicketStatus.COMPLETED not in EXCLUDED_FROM_TOTALS

    def test_pending_is_counted(self) -> None:
        """A pending ticket has a real first weight; the Open Tickets report
        needs it, and tonnage totals legitimately include none of its net
        because it has none yet."""
        assert TicketStatus.PENDING not in EXCLUDED_FROM_TOTALS


class TestPendingAgeing:
    """FR-405 to FR-408, FR-1116."""

    def test_age_is_measured_from_capture(self) -> None:
        view = PendingTicketView(
            ticket_number="TSW/26-27/000147",
            vehicle_number="TN01AB1234",
            party_name="ACME STEEL",
            material_name="IRON ORE",
            first_weight_kg=10_000,
            captured_at=NOW - timedelta(hours=5),
        )
        assert view.age(now=NOW) == timedelta(hours=5)

    def test_fresh_ticket_is_not_stale(self) -> None:
        assert not is_stale(NOW - timedelta(hours=3), now=NOW)

    def test_ticket_past_the_threshold_is_stale(self) -> None:
        assert is_stale(NOW - timedelta(hours=25), now=NOW)

    def test_exactly_at_the_threshold_is_stale(self) -> None:
        assert is_stale(NOW - timedelta(hours=24), now=NOW)

    def test_threshold_is_configurable(self) -> None:
        """FR-406."""
        assert is_stale(NOW - timedelta(hours=5), now=NOW, threshold_hours=4)
        assert not is_stale(NOW - timedelta(hours=5), now=NOW, threshold_hours=8)

    @pytest.mark.parametrize(
        ("hours", "expected"),
        [
            (0.5, "under 4h"),
            (3.9, "under 4h"),
            (4.0, "4-12h"),
            (11.9, "4-12h"),
            (12.0, "12-24h"),
            (23.9, "12-24h"),
            (24.0, "over 24h"),
            (200.0, "over 24h"),
        ],
    )
    def test_ageing_buckets(self, hours: float, expected: str) -> None:
        assert stale_bucket(NOW - timedelta(hours=hours), now=NOW) == expected

    def test_pending_view_carries_material_and_party(self) -> None:
        """BR-410: the predecessor's chooser showed neither, leaving an
        operator picking between two tickets for the same vehicle blind."""
        view = PendingTicketView(
            ticket_number="TSW/26-27/000147",
            vehicle_number="TN01AB1234",
            party_name="ACME STEEL",
            material_name="IRON ORE",
            first_weight_kg=10_000,
            captured_at=NOW,
        )
        assert view.material_name == "IRON ORE"
        assert view.party_name == "ACME STEEL"
