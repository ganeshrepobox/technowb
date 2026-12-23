"""Weight, goods value and GST arithmetic.

These are the figures a customer is charged on. Every rule in
docs/REQUIREMENTS.md sections 4.9 and 10.3 is tested directly, including the
rounding behaviour -- which is where the predecessor was quietly wrong on
every ticket it ever printed.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from technowb.core.calculations import (
    CalculationError,
    goods_value,
    gst_breakdown,
    net_from_stored_tare,
    net_from_two_weights,
    round_kg,
    to_tonnes,
)
from technowb.core.types import GstTreatment


class TestRounding:
    """BR-415: round, never truncate."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            (1234.9, 1235),  # the predecessor gave 1234
            (1234.5, 1235),  # half rounds UP, not to even
            (1234.4, 1234),
            (1235.5, 1236),  # banker's rounding would give 1236 too...
            (1236.5, 1237),  # ...but here it would give 1236. Half-up is 1237.
            (0.5, 1),  # Python's round(0.5) is 0
            (0.4, 0),
            (-1234.5, -1235),  # half away from zero
        ],
    )
    def test_rounds_half_away_from_zero(self, raw: float, expected: int) -> None:
        assert round_kg(raw) == expected

    def test_the_predecessors_truncation_bias_is_gone(self) -> None:
        """A 900 g remainder was silently discarded on every ticket."""
        assert round_kg(1234.9) == 1235
        assert int(1234.9) == 1234  # what the old code did

    def test_accepts_decimal_int_and_numeric_string(self) -> None:
        assert round_kg(Decimal("1234.6")) == 1235
        assert round_kg(1234) == 1234
        assert round_kg("1234.6") == 1235

    def test_float_imprecision_does_not_leak(self) -> None:
        """Decimal(0.1) is 0.1000000000000000055...; str() first avoids it."""
        assert round_kg(0.1 + 0.2) == 0


class TestNetFromTwoWeights:
    """BR-412: net is the absolute difference."""

    def test_second_heavier(self) -> None:
        assert net_from_two_weights(10_000, 25_400) == 15_400

    def test_first_heavier_gives_the_same_net(self) -> None:
        """A vehicle may arrive loaded or arrive empty -- both are valid."""
        assert net_from_two_weights(25_400, 10_000) == 15_400

    def test_equal_weights_give_zero(self) -> None:
        """Rejected by validation rule 6, not by the calculation itself."""
        assert net_from_two_weights(12_000, 12_000) == 0

    def test_fractional_weights_round(self) -> None:
        assert net_from_two_weights(Decimal("10000.4"), Decimal("25400.9")) == 15_401

    @pytest.mark.parametrize("bad", ["", "   ", "abc", None, object()])
    def test_malformed_input_raises_rather_than_returning_zero(self, bad: object) -> None:
        """BR-417: the predecessor returned net "0" on any parse error."""
        with pytest.raises(CalculationError):
            net_from_two_weights(bad, 25_400)


class TestNetFromStoredTare:
    """BR-413 and BR-404."""

    def test_subtracts_the_stored_tare(self) -> None:
        assert net_from_stored_tare(25_400, 10_000) == 15_400

    def test_gross_equal_to_tare_is_rejected(self) -> None:
        with pytest.raises(CalculationError, match="not greater than the stored tare"):
            net_from_stored_tare(10_000, 10_000)

    def test_gross_below_tare_is_rejected(self) -> None:
        """Usually an empty vehicle or a stale stored tare -- both need seeing."""
        with pytest.raises(CalculationError, match="not greater than the stored tare"):
            net_from_stored_tare(9_000, 10_000)


class TestTonnes:
    """BR-414: kilograms are the stored unit; convert at the point of use."""

    def test_converts(self) -> None:
        assert to_tonnes(15_400) == Decimal("15.4")

    def test_keeps_full_precision(self) -> None:
        """Not rounded here -- the caller's own rule decides the precision."""
        assert to_tonnes(1) == Decimal("0.001")


class TestGoodsValue:
    """BR-416: tonnes x rate, to two decimal places."""

    def test_computes_to_paise(self) -> None:
        assert goods_value(15_400, Decimal("450")) == Decimal("6930.00")

    def test_rounds_half_up_at_two_places(self) -> None:
        # 1234 kg = 1.234 t; x 100.50 = 124.0170 -> 124.02
        assert goods_value(1234, Decimal("100.50")) == Decimal("124.02")

    def test_zero_rate_is_valid(self) -> None:
        """A site not trading the goods leaves the rate at zero."""
        assert goods_value(15_400, 0) == Decimal("0.00")

    def test_negative_rate_is_rejected(self) -> None:
        with pytest.raises(CalculationError, match="cannot be negative"):
            goods_value(15_400, Decimal("-1"))

    def test_result_is_decimal_not_float(self) -> None:
        """FR-1603: money is exact. 0.1 + 0.2 must be 0.3."""
        assert isinstance(goods_value(1000, 1), Decimal)


class TestGstExclusive:
    """FR-1004, exclusive: the charge IS the taxable value."""

    def test_eighteen_percent_on_two_hundred(self) -> None:
        result = gst_breakdown(Decimal("200"), rate_percent=18)
        assert result.taxable == Decimal("200.00")
        assert result.gst == Decimal("36.00")
        assert result.total == Decimal("236.00")

    def test_intra_state_splits_equally(self) -> None:
        result = gst_breakdown(Decimal("200"), rate_percent=18)
        assert result.cgst == Decimal("18.00")
        assert result.sgst == Decimal("18.00")
        assert result.igst == Decimal("0.00")

    def test_inter_state_uses_igst_only(self) -> None:
        result = gst_breakdown(Decimal("200"), rate_percent=18, inter_state=True)
        assert result.igst == Decimal("36.00")
        assert result.cgst == Decimal("0.00")
        assert result.sgst == Decimal("0.00")


class TestGstInclusive:
    """FR-1004, inclusive: the charge is the total and GST is extracted."""

    def test_reverses_the_exclusive_case(self) -> None:
        result = gst_breakdown(Decimal("236"), rate_percent=18, treatment=GstTreatment.INCLUSIVE)
        assert result.taxable == Decimal("200.00")
        assert result.gst == Decimal("36.00")
        assert result.total == Decimal("236.00")

    def test_components_always_sum_to_the_total(self) -> None:
        """Deriving GST by subtraction avoids a one-paise slip discrepancy."""
        for charge in ("100", "150.55", "237.77", "999.99", "1"):
            result = gst_breakdown(
                Decimal(charge), rate_percent=18, treatment=GstTreatment.INCLUSIVE
            )
            assert result.taxable + result.gst == result.total, charge


class TestGstEdgeCases:
    def test_disabled_passes_the_charge_through_untaxed(self) -> None:
        result = gst_breakdown(Decimal("200"), rate_percent=18, enabled=False)
        assert result.taxable == Decimal("200.00")
        assert result.gst == Decimal("0.00")
        assert result.total == Decimal("200.00")

    def test_zero_rate(self) -> None:
        result = gst_breakdown(Decimal("200"), rate_percent=0)
        assert result.gst == Decimal("0.00")
        assert result.total == Decimal("200.00")

    def test_split_halves_sum_to_the_gst_charged(self) -> None:
        """An odd number of paise must not vanish in the split."""
        result = gst_breakdown(Decimal("100.05"), rate_percent=18)
        assert result.cgst + result.sgst == result.gst

    def test_negative_charge_is_rejected(self) -> None:
        with pytest.raises(CalculationError, match="cannot be negative"):
            gst_breakdown(Decimal("-10"), rate_percent=18)

    def test_non_numeric_charge_is_rejected(self) -> None:
        """FR-409: the predecessor accepted any string and reported it as 0."""
        with pytest.raises(CalculationError, match="must be a number"):
            gst_breakdown("two hundred", rate_percent=18)

    def test_blank_charge_is_rejected(self) -> None:
        with pytest.raises(CalculationError, match="is required"):
            gst_breakdown("", rate_percent=18)
