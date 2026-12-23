"""Weight, goods value and GST arithmetic.

Every rule here is numbered in docs/REQUIREMENTS.md sections 4.9 and 10.3.
These are the figures a customer is charged on, so each one is tested
directly.

**Rounding is half-up, never banker's.** Python's built-in `round()` rounds
half to even: `round(0.5) == 0` and `round(1234.5) == 1234`. For weights and
money that is wrong and, worse, wrong *asymmetrically* in a way nobody
notices until a customer audits a year of tickets. Everything here uses
Decimal with ROUND_HALF_UP.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import NamedTuple

from technowb.core.types import GstTreatment, Rupees, Weight

__all__ = [
    "CalculationError",
    "GstBreakdown",
    "goods_value",
    "gst_breakdown",
    "net_from_stored_tare",
    "net_from_two_weights",
    "round_kg",
    "to_tonnes",
]

_KG_PER_TONNE = Decimal(1000)
_PAISE = Decimal("0.01")


class CalculationError(ValueError):
    """A calculation could not be performed.

    BR-417: a calculation failure is never silent. The predecessor returned
    net `"0"` on any parse error, so a malformed weight silently became a
    zero-weight ticket. Raising is the point -- callers must refuse the save,
    not substitute a default.
    """


def _decimal(value: object, *, field: str) -> Decimal:
    """Coerce to Decimal, or raise with a message naming the field."""
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        # str() first: Decimal(0.1) is 0.1000000000000000055511151231257827.
        return Decimal(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise CalculationError(f"{field} is required")
        try:
            return Decimal(text)
        except InvalidOperation as exc:
            raise CalculationError(f"{field} must be a number, got {value!r}") from exc
    raise CalculationError(f"{field} must be a number, got {type(value).__name__}")


def round_kg(value: object, *, field: str = "weight") -> Weight:
    """Round to the nearest whole kilogram, half away from zero.

    BR-415. The predecessor truncated with `int()` at four separate points,
    so 1,234.9 kg became 1,234 kg -- a systematic bias of up to 1 kg against
    whoever was being charged by weight, on every single ticket.
    """
    amount = _decimal(value, field=field)
    return int(amount.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def to_tonnes(kilograms: object, *, field: str = "weight") -> Decimal:
    """Convert kilograms to tonnes.

    BR-414: weights are stored and displayed in kilograms throughout, and
    converted at the point of use. Not rounded here -- the caller decides the
    precision its own rule requires.
    """
    return _decimal(kilograms, field=field) / _KG_PER_TONNE


def net_from_two_weights(
    first_weight: object,
    second_weight: object,
) -> Weight:
    """Net weight for the two-visit and single-visit modes.

    BR-412: ``net = |second - first|``. The absolute difference is kept
    deliberately -- it handles both directions of travel, since a vehicle may
    arrive loaded or arrive empty. Which weight was the gross is recorded
    separately as GrossTareIdentity (FR-401), not inferred here.
    """
    first = _decimal(first_weight, field="First weight")
    second = _decimal(second_weight, field="Second weight")
    return round_kg(abs(second - first), field="Net weight")


def net_from_stored_tare(
    gross_weight: object,
    stored_tare: object,
) -> Weight:
    """Net weight for the stored-tare mode.

    BR-413: ``net = gross - stored_tare``.

    BR-404: a gross at or below the stored tare is rejected rather than
    yielding a zero or negative net. It usually means the vehicle is empty or
    the stored tare is stale -- both of which the operator must see.
    """
    gross = _decimal(gross_weight, field="Gross weight")
    tare = _decimal(stored_tare, field="Stored tare")
    if gross <= tare:
        raise CalculationError(
            f"Gross weight ({gross} kg) is not greater than the stored tare ({tare} kg)"
        )
    return round_kg(gross - tare, field="Net weight")


def goods_value(net_kg: object, rate_per_tonne: object) -> Rupees:
    """Value of the goods weighed.

    BR-416: ``goods_value = round(net_kg / 1000 x rate_per_tonne, 2)``.

    Distinct from the weighment charge, which is the fee for performing the
    weighing and always applies. The predecessor had both plus a third field
    and no way to tell them apart; goods value was permanently zero because
    the rate had no input control (defect D2).
    """
    tonnes = to_tonnes(net_kg, field="Net weight")
    rate = _decimal(rate_per_tonne, field="Rate per tonne")
    if rate < 0:
        raise CalculationError(f"Rate per tonne cannot be negative, got {rate}")
    return (tonnes * rate).quantize(_PAISE, rounding=ROUND_HALF_UP)


class GstBreakdown(NamedTuple):
    """The tax figures stored on a ticket and printed on the slip.

    ``cgst`` and ``sgst`` are populated for an intra-state supply and ``igst``
    for inter-state; the unused pair is zero. FR-1004 requires both halves to
    be shown separately where CGST+SGST applies.
    """

    taxable: Rupees
    gst: Rupees
    total: Rupees
    cgst: Rupees
    sgst: Rupees
    igst: Rupees


def gst_breakdown(
    charge: object,
    *,
    rate_percent: object,
    treatment: GstTreatment = GstTreatment.EXCLUSIVE,
    inter_state: bool = False,
    enabled: bool = True,
) -> GstBreakdown:
    """Split a charge into taxable value, GST and total -- FR-1004.

    ``exclusive``: the entered charge IS the taxable value and GST is added.
    ``inclusive``: the entered charge is the total and GST is extracted.

    With GST disabled the charge passes through untaxed, which is the correct
    behaviour for a site that is not registered.
    """
    amount = _decimal(charge, field="Weighment charge")
    if amount < 0:
        raise CalculationError(f"Weighment charge cannot be negative, got {amount}")

    zero = Decimal("0.00")
    if not enabled:
        settled = amount.quantize(_PAISE, rounding=ROUND_HALF_UP)
        return GstBreakdown(settled, zero, settled, zero, zero, zero)

    rate = _decimal(rate_percent, field="GST rate")
    if rate < 0:
        raise CalculationError(f"GST rate cannot be negative, got {rate}")

    if treatment is GstTreatment.EXCLUSIVE:
        taxable = amount.quantize(_PAISE, rounding=ROUND_HALF_UP)
        gst = (taxable * rate / Decimal(100)).quantize(_PAISE, rounding=ROUND_HALF_UP)
        total = taxable + gst
    else:
        total = amount.quantize(_PAISE, rounding=ROUND_HALF_UP)
        taxable = (total * Decimal(100) / (Decimal(100) + rate)).quantize(
            _PAISE, rounding=ROUND_HALF_UP
        )
        # Derive GST by subtraction rather than computing it independently,
        # so taxable + gst always equals the total the customer pays. Rounding
        # each separately can leave a one-paise discrepancy on the slip.
        gst = total - taxable

    if inter_state:
        return GstBreakdown(taxable, gst, total, zero, zero, gst)

    # Intra-state: split equally, and give any odd paise to CGST so the two
    # halves still sum exactly to the GST charged.
    half = (gst / Decimal(2)).quantize(_PAISE, rounding=ROUND_HALF_UP)
    return GstBreakdown(taxable, gst, total, half, gst - half, zero)
