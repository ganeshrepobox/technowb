"""Save-time validation chain -- docs/REQUIREMENTS.md section 4.8."""

from __future__ import annotations

from decimal import Decimal

import pytest

from technowb.core.types import PaymentMode, TicketType
from technowb.core.validation import (
    Severity,
    TicketDraft,
    WeightLimits,
    validate_for_save,
)


def complete_draft(**overrides: object) -> TicketDraft:
    """A draft that passes every rule, for overriding one field at a time."""
    defaults: dict[str, object] = {
        "ticket_type": TicketType.TWO_VISIT,
        "vehicle_number": "TN01AB1234",
        "first_weight": 10_000,
        "second_weight": 25_400,
        "weighment_charge": Decimal("200"),
        "payment_mode": PaymentMode.CASH,
    }
    defaults.update(overrides)
    return TicketDraft(**defaults)  # type: ignore[arg-type]


def rules_hit(result: object, severity: Severity | None = None) -> set[int]:
    issues = result.issues  # type: ignore[attr-defined]
    if severity is not None:
        issues = [i for i in issues if i.severity is severity]
    return {i.rule for i in issues}


class TestHappyPath:
    def test_a_complete_draft_saves(self) -> None:
        result = validate_for_save(complete_draft())
        assert result.can_save
        assert not result.blocking


class TestRule1VehicleRequired:
    @pytest.mark.parametrize("vehicle", ["", "   "])
    def test_missing_vehicle_blocks(self, vehicle: str) -> None:
        result = validate_for_save(complete_draft(vehicle_number=vehicle))
        assert not result.can_save
        assert 1 in rules_hit(result, Severity.BLOCKING)


class TestRule2VehicleFormat:
    def test_odd_format_warns_but_does_not_block(self) -> None:
        """FR-604: trailers, site vehicles and foreign plates all exist."""
        result = validate_for_save(complete_draft(vehicle_number="TRAILER-7"))
        assert result.can_save
        assert 2 in rules_hit(result, Severity.WARNING)

    def test_standard_registration_produces_no_warning(self) -> None:
        result = validate_for_save(complete_draft(vehicle_number="TN01AB1234"))
        assert 2 not in rules_hit(result)

    def test_lowercase_is_normalised_before_matching(self) -> None:
        result = validate_for_save(complete_draft(vehicle_number="tn01ab1234"))
        assert 2 not in rules_hit(result)


class TestRule3MandatoryFields:
    def test_a_configured_mandatory_field_blocks_when_blank(self) -> None:
        """FR-600: which optional fields are mandatory is per-site."""
        result = validate_for_save(
            complete_draft(mandatory_fields={"transporter": "", "party_id": 4})
        )
        assert not result.can_save
        blocking = [i for i in result.blocking if i.rule == 3]
        assert blocking[0].field_name == "transporter"
        assert "Transporter is required" in blocking[0].message

    def test_populated_mandatory_fields_pass(self) -> None:
        result = validate_for_save(
            complete_draft(mandatory_fields={"transporter": "ACME LOGISTICS"})
        )
        assert result.can_save


class TestRule4FirstWeight:
    def test_missing_first_weight_blocks(self) -> None:
        result = validate_for_save(complete_draft(first_weight=None))
        assert not result.can_save
        assert 4 in rules_hit(result, Severity.BLOCKING)


class TestRule5RangeAndCapacity:
    def test_weight_above_the_ceiling_blocks(self) -> None:
        result = validate_for_save(complete_draft(second_weight=250_000))
        assert not result.can_save
        assert 5 in rules_hit(result, Severity.BLOCKING)

    def test_negative_weight_blocks(self) -> None:
        result = validate_for_save(complete_draft(first_weight=-5))
        assert not result.can_save
        assert 5 in rules_hit(result, Severity.BLOCKING)

    def test_overload_warns_rather_than_blocking(self) -> None:
        """FR-512: a safety matter the operator must see, not a refusal."""
        result = validate_for_save(
            complete_draft(second_weight=61_000),
            limits=WeightLimits(rated_capacity_kg=60_000),
        )
        assert result.can_save
        warnings = [i for i in result.warnings if i.rule == 5]
        assert "OVERLOAD" in warnings[0].message

    def test_below_the_minimum_ticketable_weight_warns(self) -> None:
        """FR-513: probably an empty platform."""
        result = validate_for_save(complete_draft(first_weight=100, second_weight=20_000))
        assert result.can_save
        assert 5 in rules_hit(result, Severity.WARNING)

    def test_non_numeric_weight_blocks(self) -> None:
        result = validate_for_save(complete_draft(first_weight="heavy"))
        assert not result.can_save
        assert 5 in rules_hit(result, Severity.BLOCKING)


class TestRule6NetAboveZero:
    def test_a_two_visit_first_visit_needs_no_second_weight(self) -> None:
        """§4.3 step 4: the first visit saves as PENDING.

        This test previously asserted the opposite, which made the primary
        mode of a weighbridge impossible to save -- caught only when the save
        path was wired end to end.
        """
        result = validate_for_save(complete_draft(second_weight=None))
        assert result.can_save

    def test_a_two_visit_return_visit_requires_the_second_weight(self) -> None:
        """The same draft on the visit that completes the ticket."""
        result = validate_for_save(complete_draft(second_weight=None), completing=True)
        assert not result.can_save
        assert 6 in rules_hit(result, Severity.BLOCKING)

    def test_a_single_visit_always_requires_both_weights(self) -> None:
        """Both are typed in one go, so a missing second is an error however
        the save was reached (FR-403, defect D3)."""
        result = validate_for_save(
            complete_draft(ticket_type=TicketType.SINGLE_VISIT, second_weight=None)
        )
        assert not result.can_save
        assert 6 in rules_hit(result, Severity.BLOCKING)

    def test_equal_weights_block(self) -> None:
        result = validate_for_save(complete_draft(first_weight=12_000, second_weight=12_000))
        assert not result.can_save
        blocking = [i for i in result.blocking if i.rule == 6]
        assert "the two weights are the same" in blocking[0].message

    def test_weigh_only_needs_no_second_weight(self) -> None:
        """BR-406: no net weight is calculated at all."""
        result = validate_for_save(
            complete_draft(ticket_type=TicketType.WEIGH_ONLY, second_weight=None)
        )
        assert result.can_save

    def test_stored_tare_needs_no_second_weight(self) -> None:
        result = validate_for_save(
            complete_draft(
                ticket_type=TicketType.STORED_TARE,
                first_weight=25_400,
                second_weight=None,
                stored_tare=10_000,
            )
        )
        assert result.can_save


class TestRule7StoredTare:
    def test_missing_stored_tare_blocks_and_suggests_the_alternative(self) -> None:
        result = validate_for_save(
            complete_draft(ticket_type=TicketType.STORED_TARE, second_weight=None, stored_tare=None)
        )
        assert not result.can_save
        blocking = [i for i in result.blocking if i.rule == 7]
        assert "two-visit weighment" in blocking[0].message

    def test_gross_at_or_below_the_tare_blocks(self) -> None:
        """BR-404: an empty vehicle, or a stale stored tare."""
        result = validate_for_save(
            complete_draft(
                ticket_type=TicketType.STORED_TARE,
                first_weight=10_000,
                second_weight=None,
                stored_tare=10_000,
            )
        )
        assert not result.can_save
        assert 7 in rules_hit(result, Severity.BLOCKING)


class TestRule8WeighmentCharge:
    def test_non_numeric_charge_blocks(self) -> None:
        """FR-409: the predecessor accepted any string, reported as zero."""
        result = validate_for_save(complete_draft(weighment_charge="two hundred"))
        assert not result.can_save
        blocking = [i for i in result.blocking if i.rule == 8]
        assert "must be a number" in blocking[0].message

    def test_blank_charge_blocks(self) -> None:
        result = validate_for_save(complete_draft(weighment_charge=""))
        assert not result.can_save
        assert 8 in rules_hit(result, Severity.BLOCKING)

    def test_negative_charge_blocks(self) -> None:
        result = validate_for_save(complete_draft(weighment_charge=Decimal("-10")))
        assert not result.can_save
        assert 8 in rules_hit(result, Severity.BLOCKING)

    def test_zero_charge_is_permitted(self) -> None:
        """A waived fee is legitimate; a typo is not."""
        result = validate_for_save(complete_draft(weighment_charge=Decimal("0")))
        assert result.can_save


class TestRule9Rate:
    def test_non_numeric_rate_blocks_when_goods_trading_is_on(self) -> None:
        result = validate_for_save(
            complete_draft(rate_per_tonne="cheap"), goods_trading_enabled=True
        )
        assert not result.can_save
        assert 9 in rules_hit(result, Severity.BLOCKING)

    def test_rate_is_ignored_when_goods_trading_is_off(self) -> None:
        """FR-1000: most public weighbridges never trade the goods."""
        result = validate_for_save(
            complete_draft(rate_per_tonne="cheap"), goods_trading_enabled=False
        )
        assert result.can_save


class TestRule10CreditLimit:
    def test_exceeding_the_limit_warns_with_the_balance(self) -> None:
        """FR-1010: a Supervisor may authorise it."""
        result = validate_for_save(
            complete_draft(payment_mode=PaymentMode.CREDIT),
            party_outstanding=Decimal("49900"),
            party_credit_limit=Decimal("50000"),
        )
        assert result.can_save
        warnings = [i for i in result.warnings if i.rule == 10]
        assert "Credit limit exceeded" in warnings[0].message
        assert "50100" in warnings[0].message

    def test_within_the_limit_is_silent(self) -> None:
        result = validate_for_save(
            complete_draft(payment_mode=PaymentMode.CREDIT),
            party_outstanding=Decimal("1000"),
            party_credit_limit=Decimal("50000"),
        )
        assert 10 not in rules_hit(result)

    def test_cash_payment_ignores_the_limit(self) -> None:
        result = validate_for_save(
            complete_draft(payment_mode=PaymentMode.CASH),
            party_outstanding=Decimal("99999"),
            party_credit_limit=Decimal("100"),
        )
        assert 10 not in rules_hit(result)


class TestReportingBehaviour:
    def test_every_rule_is_evaluated_not_just_the_first_failure(self) -> None:
        """The operator sees everything wrong at once, rather than fixing one
        field per attempt."""
        result = validate_for_save(
            complete_draft(vehicle_number="", first_weight=None, weighment_charge="abc")
        )
        assert {1, 4, 8} <= rules_hit(result, Severity.BLOCKING)

    def test_issues_are_returned_in_rule_order(self) -> None:
        result = validate_for_save(complete_draft(vehicle_number="", weighment_charge="abc"))
        rules = [i.rule for i in result.issues]
        assert rules == sorted(rules)

    def test_validation_does_not_mutate_the_draft(self) -> None:
        """FR-410: a failure must never lose the operator's entered data."""
        draft = complete_draft(vehicle_number="tn01ab1234", weighment_charge="abc")
        validate_for_save(draft)
        assert draft.vehicle_number == "tn01ab1234"
        assert draft.weighment_charge == "abc"
