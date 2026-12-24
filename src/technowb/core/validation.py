"""Save-time validation -- docs/REQUIREMENTS.md section 4.8.

The ten rules run in the order the table specifies, and the first blocking
failure stops the save with a message naming what is wrong.

Two rules warn rather than block, deliberately:

- Rule 2, vehicle-number format (FR-604). Trailers, site vehicles and foreign
  plates all exist, and a weighbridge that refuses to weigh them is useless.
- Rule 10, party credit limit (FR-1010). A Supervisor may authorise it.

FR-410: a validation failure must never lose the operator's entered data, so
nothing here mutates the ticket. It reports, and the caller decides.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from technowb.core.calculations import CalculationError, net_from_two_weights
from technowb.core.types import LoadUnload, Movement, PaymentMode, TicketType

__all__ = [
    "Severity",
    "ValidationIssue",
    "ValidationResult",
    "WeightLimits",
    "validate_for_save",
]

# FR-604: shipped default for Indian registrations. Configurable per site,
# and a non-match only ever warns.
DEFAULT_VEHICLE_PATTERN = r"^[A-Z]{2}[0-9]{1,2}[A-Z]{0,3}[0-9]{4}$"


class Severity(StrEnum):
    BLOCKING = "BLOCKING"
    WARNING = "WARNING"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One problem found. ``field_name`` is what the UI focuses (FR-410)."""

    rule: int
    severity: Severity
    field_name: str
    message: str


@dataclass(frozen=True, slots=True)
class ValidationResult:
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def blocking(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.BLOCKING)

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.WARNING)

    @property
    def can_save(self) -> bool:
        return not self.blocking


@dataclass(frozen=True, slots=True)
class WeightLimits:
    """Range and capacity -- FR-511, FR-512, FR-513.

    ``maximum_kg`` is the parse ceiling (the predecessor's 200 t, kept as the
    default). ``rated_capacity_kg`` is the bridge's own rating and warns
    rather than blocks: an overloaded truck is a safety matter the operator
    must see, not a ticket to silently refuse.
    """

    minimum_kg: int = 0
    maximum_kg: int = 200_000
    rated_capacity_kg: int | None = None
    minimum_ticketable_kg: int = 500


@dataclass(slots=True)
class TicketDraft:
    """The values being validated.

    A plain carrier, not the persisted ticket. Weights are raw operator or
    indicator input and may be absent, blank or malformed -- checking that is
    the job here.
    """

    ticket_type: TicketType
    vehicle_number: str = ""
    first_weight: object = None
    second_weight: object = None
    stored_tare: object = None
    weighment_charge: object = None
    rate_per_tonne: object = None
    payment_mode: PaymentMode | None = None

    # The descriptive fields. They take no part in the numeric rules, but
    # they are what the save writes and what FR-600's per-site mandatory
    # check reads, so they belong on the one carrier the form already treats
    # as the single source of truth -- not left sitting in widgets where
    # nothing below the UI can see them.
    party: str = ""
    product: str = ""
    material: str = ""
    container_no: str = ""
    load_location: str = ""
    unload_location: str = ""
    transporter: str = ""
    driver_name: str = ""
    driver_licence: str = ""
    movement: Movement | None = None
    load_unload: LoadUnload | None = None
    remarks: str = ""

    mandatory_fields: dict[str, object] = field(default_factory=dict)


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _check_numeric(
    value: object, *, rule: int, field_name: str, label: str
) -> ValidationIssue | None:
    """Numeric and non-negative, or a blocking issue naming the field."""
    try:
        amount = Decimal(str(value).strip())
    except Exception:
        return ValidationIssue(rule, Severity.BLOCKING, field_name, f"{label} must be a number")
    if amount < 0:
        return ValidationIssue(rule, Severity.BLOCKING, field_name, f"{label} cannot be negative")
    return None


def validate_for_save(
    draft: TicketDraft,
    *,
    completing: bool = False,
    limits: WeightLimits | None = None,
    vehicle_pattern: str = DEFAULT_VEHICLE_PATTERN,
    goods_trading_enabled: bool = False,
    party_outstanding: Decimal | None = None,
    party_credit_limit: Decimal | None = None,
) -> ValidationResult:
    """Run the section 4.8 chain. Returns every issue found, in rule order.

    All rules are evaluated rather than stopping at the first failure, so the
    operator can see everything wrong at once instead of fixing one field per
    attempt. The caller presents the first blocking issue and focuses its
    field; `can_save` is the gate.
    """
    limits = limits or WeightLimits()
    issues: list[ValidationIssue] = []
    mode = draft.ticket_type
    needs_first = mode in (
        TicketType.TWO_VISIT,
        TicketType.STORED_TARE,
        TicketType.SINGLE_VISIT,
        TicketType.WEIGH_ONLY,
    )
    # A SINGLE_VISIT ticket has both weights typed in one go, so a missing
    # second weight is always an error. A TWO_VISIT ticket legitimately has
    # only the first weight on the first visit -- §4.3 step 4 saves it as
    # PENDING -- so the second weight is required only on the visit that
    # completes it. Demanding it unconditionally made the primary mode of a
    # weighbridge impossible to save.
    needs_second = mode is TicketType.SINGLE_VISIT or (mode is TicketType.TWO_VISIT and completing)
    # The net check runs whenever both weights are present, whatever the
    # mode: two equal weights mean nothing was loaded, and that is wrong on
    # a first visit as surely as on a completing one.
    needs_net = mode in (TicketType.TWO_VISIT, TicketType.SINGLE_VISIT)

    # Rule 1 -- vehicle number present.
    vehicle = draft.vehicle_number.strip().upper()
    if not vehicle:
        issues.append(
            ValidationIssue(1, Severity.BLOCKING, "vehicle_number", "Vehicle number is required")
        )

    # Rule 2 -- plausible format. Warns only (FR-604).
    elif not re.match(vehicle_pattern, vehicle):
        issues.append(
            ValidationIssue(
                2,
                Severity.WARNING,
                "vehicle_number",
                f"{vehicle} does not look like a standard registration -- check it is correct",
            )
        )

    # Rule 3 -- configured mandatory fields (FR-600, per-site).
    for name, value in draft.mandatory_fields.items():
        if _is_blank(value):
            label = name.replace("_", " ").capitalize()
            issues.append(ValidationIssue(3, Severity.BLOCKING, name, f"{label} is required"))

    # Rule 4 -- first weight present.
    if needs_first and _is_blank(draft.first_weight):
        issues.append(
            ValidationIssue(4, Severity.BLOCKING, "first_weight", "First weight is required")
        )

    # Rule 5 -- weights within range and capacity.
    for field_name, raw in (
        ("first_weight", draft.first_weight),
        ("second_weight", draft.second_weight),
    ):
        if _is_blank(raw):
            continue
        try:
            weight = Decimal(str(raw).strip())
        except Exception:
            issues.append(
                ValidationIssue(
                    5,
                    Severity.BLOCKING,
                    field_name,
                    f"{field_name.replace('_', ' ').capitalize()} must be a number",
                )
            )
            continue
        if weight < limits.minimum_kg or weight > limits.maximum_kg:
            issues.append(
                ValidationIssue(
                    5,
                    Severity.BLOCKING,
                    field_name,
                    f"Weight must be between {limits.minimum_kg} and {limits.maximum_kg} kg, "
                    f"got {weight} kg",
                )
            )
        elif limits.rated_capacity_kg is not None and weight > limits.rated_capacity_kg:
            # FR-512: a safety warning, not a refusal.
            issues.append(
                ValidationIssue(
                    5,
                    Severity.WARNING,
                    field_name,
                    f"OVERLOAD: {weight} kg exceeds the bridge capacity of "
                    f"{limits.rated_capacity_kg} kg",
                )
            )
        elif weight < limits.minimum_ticketable_kg:
            # FR-513: probably an empty platform.
            issues.append(
                ValidationIssue(
                    5,
                    Severity.WARNING,
                    field_name,
                    f"{weight} kg is below the {limits.minimum_ticketable_kg} kg minimum -- "
                    "is the platform empty?",
                )
            )

    # Rule 6 -- second weight present and net above zero.
    if needs_net:
        if _is_blank(draft.second_weight):
            if needs_second:
                issues.append(
                    ValidationIssue(
                        6, Severity.BLOCKING, "second_weight", "Second weight is required"
                    )
                )
        elif not _is_blank(draft.first_weight):
            try:
                net = net_from_two_weights(draft.first_weight, draft.second_weight)
            except CalculationError as exc:
                issues.append(ValidationIssue(6, Severity.BLOCKING, "second_weight", str(exc)))
            else:
                if net <= 0:
                    # Equal weights mean nothing was loaded or unloaded.
                    issues.append(
                        ValidationIssue(
                            6,
                            Severity.BLOCKING,
                            "second_weight",
                            "Net weight must be greater than zero -- "
                            "the two weights are the same",
                        )
                    )

    # Rule 7 -- gross above the stored tare (BR-404).
    if mode is TicketType.STORED_TARE:
        if _is_blank(draft.stored_tare):
            issues.append(
                ValidationIssue(
                    7,
                    Severity.BLOCKING,
                    "stored_tare",
                    "This vehicle has no stored tare -- use a two-visit weighment",
                )
            )
        elif not _is_blank(draft.first_weight):
            try:
                gross = Decimal(str(draft.first_weight).strip())
                tare = Decimal(str(draft.stored_tare).strip())
            except Exception:
                issues.append(
                    ValidationIssue(
                        7, Severity.BLOCKING, "stored_tare", "Stored tare must be a number"
                    )
                )
            else:
                if gross <= tare:
                    issues.append(
                        ValidationIssue(
                            7,
                            Severity.BLOCKING,
                            "first_weight",
                            f"Gross weight ({gross} kg) is not greater than the "
                            f"stored tare ({tare} kg)",
                        )
                    )

    # Rule 8 -- weighment charge numeric (FR-409).
    if _is_blank(draft.weighment_charge):
        issues.append(
            ValidationIssue(
                8, Severity.BLOCKING, "weighment_charge", "Weighment charge is required"
            )
        )
    else:
        issue = _check_numeric(
            draft.weighment_charge,
            rule=8,
            field_name="weighment_charge",
            label="Weighment charge",
        )
        if issue:
            issues.append(issue)

    # Rule 9 -- rate numeric when goods value applies.
    if goods_trading_enabled and not _is_blank(draft.rate_per_tonne):
        issue = _check_numeric(
            draft.rate_per_tonne, rule=9, field_name="rate_per_tonne", label="Rate per tonne"
        )
        if issue:
            issues.append(issue)

    # Rule 10 -- credit limit. Warns; a Supervisor may authorise (FR-1010).
    if (
        draft.payment_mode is PaymentMode.CREDIT
        and party_credit_limit is not None
        and party_outstanding is not None
    ):
        charge = Decimal("0")
        if not _is_blank(draft.weighment_charge):
            try:
                charge = Decimal(str(draft.weighment_charge).strip())
            except Exception:
                charge = Decimal("0")
        projected = party_outstanding + charge
        if projected > party_credit_limit:
            issues.append(
                ValidationIssue(
                    10,
                    Severity.WARNING,
                    "payment_mode",
                    f"Credit limit exceeded: outstanding would be {projected} "
                    f"against a limit of {party_credit_limit}. Supervisor authorisation required.",
                )
            )

    issues.sort(key=lambda i: i.rule)
    return ValidationResult(tuple(issues))
