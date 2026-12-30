"""Weighment orchestration -- the state the cabin screen binds to.

Deliberately **Qt-free**. Every rule about what the operator may do right now
-- whether capture is permitted, which mode applies, what the weight display
should say -- is decided here and tested without a UI. The widgets render this
state and send it events; they contain no business logic.

That split is what the predecessor lacked. Its 125 KB `gui.py` mixed the UI,
the rules and the hardware, so none of it could be tested and the stability
gate it needed could not be retrofitted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum

from technowb.core.calculations import (
    CalculationError,
    gst_breakdown,
    net_from_stored_tare,
    net_from_two_weights,
    round_kg,
)
from technowb.core.stability import StabilityConfig, StabilityState, StabilityTracker
from technowb.core.types import (
    GstTreatment,
    LoadUnload,
    Movement,
    PaymentMode,
    TicketStatus,
    TicketType,
)
from technowb.core.validation import (
    TicketDraft,
    ValidationResult,
    WeightLimits,
    validate_for_save,
)
from technowb.core.weighment import resolve_initial_status
from technowb.core.weight_frames import IndicatorStability
from technowb.ports.indicator import ConnectionState, IndicatorReading, WeightIndicator

__all__ = [
    "CaptureRefusal",
    "GstPolicy",
    "PendingTicket",
    "WeighmentService",
    "WeightDisplay",
]

log = logging.getLogger(__name__)


class CaptureRefusal(StrEnum):
    """Why capture is not permitted right now.

    An enum rather than a bool so the UI can say *why* the button is
    disabled. "Capture is greyed out" with no explanation is how an operator
    ends up power-cycling the indicator.
    """

    NONE = "NONE"
    NO_INDICATOR = "NO_INDICATOR"
    OFFLINE = "OFFLINE"
    IN_MOTION = "IN_MOTION"
    OUT_OF_RANGE = "OUT_OF_RANGE"
    ALREADY_CAPTURED = "ALREADY_CAPTURED"
    NO_PENDING_TICKET = "NO_PENDING_TICKET"

    @property
    def message(self) -> str:
        return {
            CaptureRefusal.NONE: "",
            CaptureRefusal.NO_INDICATOR: "No weight indicator configured",
            CaptureRefusal.OFFLINE: "INDICATOR OFFLINE -- no reading received",
            CaptureRefusal.IN_MOTION: "Weight is still moving -- wait for it to settle",
            CaptureRefusal.OUT_OF_RANGE: "Reading is outside the permitted range",
            CaptureRefusal.ALREADY_CAPTURED: "Already captured for this ticket",
            CaptureRefusal.NO_PENDING_TICKET: "No pending first weight for this vehicle",
        }[self]


@dataclass(frozen=True, slots=True)
class GstPolicy:
    """Per-site GST configuration -- FR-1003."""

    enabled: bool = False
    rate_percent: Decimal = Decimal("18")
    treatment: GstTreatment = GstTreatment.EXCLUSIVE
    inter_state: bool = False


@dataclass(frozen=True, slots=True)
class PendingTicket:
    """A pending ticket being resumed for its second weighment.

    Every field the first visit captured, because FR-400 requires all of them
    back -- not the three the predecessor restored.
    """

    ticket_number: str
    vehicle_number: str
    first_weight_kg: int
    first_weight_at: datetime | None = None
    party_name: str = ""
    product: str = ""
    material: str = ""
    container_no: str = ""
    load_location: str = ""
    unload_location: str = ""
    transporter: str = ""
    driver_name: str = ""
    movement: Movement | None = None
    load_unload: LoadUnload | None = None
    payment_mode: PaymentMode | None = None
    rate_per_tonne: Decimal | None = None
    weighment_charge: Decimal | None = None
    remarks: str = ""

    def age(self, now: datetime) -> timedelta | None:
        """How long this truck has been on site -- BR-410, FR-406.

        The chooser shows it because an operator picking between two tickets
        for the same vehicle otherwise has nothing to tell them apart, and
        the older one is usually the one that was forgotten.
        """
        if self.first_weight_at is None:
            return None
        return now - self.first_weight_at


@dataclass(frozen=True, slots=True)
class WeightDisplay:
    """Everything the big live-weight panel needs to render.

    One object rather than several properties so the UI can repaint from a
    consistent snapshot -- readings arrive on the acquisition thread, and
    reading four properties separately could straddle an update.
    """

    kilograms: int | None
    stability: StabilityState
    connection: ConnectionState
    indicator_says: IndicatorStability
    simulated: bool

    @property
    def text(self) -> str:
        """What the 60 pt display shows (NFR-300)."""
        if self.kilograms is None:
            return "----"
        return f"{self.kilograms}"

    @property
    def is_offline(self) -> bool:
        """FR-522: drives the OFFLINE alarm.

        The predecessor showed a frozen number with no indication, so a truck
        could be weighed against the previous truck's reading (defect D1).
        """
        return self.connection in (
            ConnectionState.STALE,
            ConnectionState.DISCONNECTED,
            ConnectionState.RECONNECTING,
        )

    @property
    def effective_stability(self) -> StabilityState:
        """Stability as the capture gate judges it.

        FR-506: where the indicator sends its own status word it is
        authoritative, so a reading it marks ST counts as stable even before
        our own hold window has elapsed, and one it marks US does not count as
        stable however steady the numbers look.

        This exists because the banner and the button MUST agree. Running the
        app showed the banner reading "IN MOTION" while Capture was enabled --
        our tracker had not caught up but the indicator had already reported
        ST. An operator told to wait while the button is live will either
        distrust the banner or distrust the button, and both are bad.
        """
        if self.indicator_says is IndicatorStability.UNSTABLE:
            return StabilityState.IN_MOTION
        if self.indicator_says is IndicatorStability.STABLE:
            return StabilityState.STABLE
        return self.stability

    @property
    def status_text(self) -> str:
        """The state banner beside the weight, readable across a cabin."""
        if self.is_offline:
            return "INDICATOR OFFLINE"
        stability = self.effective_stability
        if stability is StabilityState.STABLE:
            return "STABLE"
        if stability is StabilityState.NO_DATA:
            return "WAITING"
        return "IN MOTION"


@dataclass
class WeighmentService:
    """Holds the in-progress ticket and decides what the operator may do.

    The indicator is injected, so the same service drives a real serial
    indicator or the simulator with no change (FR-527).
    """

    indicator: WeightIndicator | None = None
    limits: WeightLimits = field(default_factory=WeightLimits)
    stability_config: StabilityConfig = field(default_factory=StabilityConfig)
    gst: GstPolicy = field(default_factory=GstPolicy)
    goods_trading_enabled: bool = False
    #: FR-600. The draft field names a site has made mandatory, resolved from
    #: `mandatory.*` in the settings registry. Empty means only the rules that
    #: are mandatory everywhere apply -- which is the predecessor's behaviour,
    #: and a reasonable default for a site that has not configured anything.
    mandatory_field_names: frozenset[str] = frozenset()

    draft: TicketDraft = field(
        default_factory=lambda: TicketDraft(ticket_type=TicketType.TWO_VISIT)
    )
    stored_tare_kg: int | None = None
    stored_tare_captured_at: datetime | None = None
    pending_ticket_number: str | None = None
    # Set when a pending ticket is resumed, so the form can repopulate.
    restored: PendingTicket | None = None
    manual_weight_authorised_by: str | None = None
    manual_weight_reason: str | None = None

    _tracker: StabilityTracker = field(init=False)
    _last: IndicatorReading | None = field(default=None, init=False)
    _captured_unstable: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self._tracker = StabilityTracker(self.stability_config)
        if self.indicator is not None:
            self.indicator.subscribe(self._on_reading)

    # ------------------------------------------------------------- readings

    def _on_reading(self, reading: IndicatorReading) -> None:
        """Called from the acquisition thread. Must not block."""
        self._last = reading
        self._tracker.add_reading(reading.kilograms, at_seconds=reading.at_seconds)

    def display(self, *, now: float) -> WeightDisplay:
        """A snapshot for the live-weight panel."""
        connection = (
            self.indicator.state if self.indicator is not None else ConnectionState.DISCONNECTED
        )
        reading = self._last
        return WeightDisplay(
            kilograms=None if reading is None else round_kg(reading.kilograms),
            stability=self._tracker.state(now=now),
            connection=connection,
            indicator_says=(IndicatorStability.UNKNOWN if reading is None else reading.stability),
            simulated=bool(reading and reading.simulated),
        )

    # -------------------------------------------------------------- capture

    def capture_refusal(self, *, now: float, second: bool = False) -> CaptureRefusal:
        """Why capture is blocked, or NONE.

        FR-508 gates the buttons on this; FR-523 blocks capture while offline.
        """
        if self.indicator is None:
            return CaptureRefusal.NO_INDICATOR

        display = self.display(now=now)
        if display.is_offline:
            return CaptureRefusal.OFFLINE
        if display.kilograms is None:
            return CaptureRefusal.OFFLINE

        # FR-506: where the indicator sends its own status word it is
        # authoritative -- it knows whether its load cells have settled better
        # than we can infer from the numbers.
        if display.indicator_says is IndicatorStability.UNSTABLE:
            return CaptureRefusal.IN_MOTION
        if (
            display.indicator_says is not IndicatorStability.STABLE
            and display.stability is not StabilityState.STABLE
        ):
            return CaptureRefusal.IN_MOTION

        if not (self.limits.minimum_kg <= display.kilograms <= self.limits.maximum_kg):
            return CaptureRefusal.OUT_OF_RANGE

        if second:
            if self.draft.ticket_type is TicketType.TWO_VISIT and not self.pending_ticket_number:
                return CaptureRefusal.NO_PENDING_TICKET
            if self.draft.second_weight is not None:
                return CaptureRefusal.ALREADY_CAPTURED
        elif self.draft.first_weight is not None:
            return CaptureRefusal.ALREADY_CAPTURED

        return CaptureRefusal.NONE

    def can_capture_first(self, *, now: float) -> bool:
        return self.capture_refusal(now=now) is CaptureRefusal.NONE

    def can_capture_second(self, *, now: float) -> bool:
        return self.capture_refusal(now=now, second=True) is CaptureRefusal.NONE

    def capture(self, *, now: float, second: bool = False, force: bool = False) -> int:
        """Record the live weight onto the draft and return it.

        ``force`` is the Supervisor override of FR-510: capturing a weight the
        gate has refused. The ticket records that it happened -- a customer
        disputing it is entitled to know.
        """
        refusal = self.capture_refusal(now=now, second=second)
        if refusal is not CaptureRefusal.NONE:
            if not force or refusal is not CaptureRefusal.IN_MOTION:
                raise ValueError(refusal.message)
            self._captured_unstable = True
            log.warning("unstable weight captured under supervisor override")

        reading = self._last
        if reading is None:  # pragma: no cover -- refusal covers it
            raise ValueError(CaptureRefusal.OFFLINE.message)

        kilograms = round_kg(reading.kilograms)
        if second:
            self.draft.second_weight = kilograms
        else:
            self.draft.first_weight = kilograms
        return kilograms

    @property
    def captured_unstable(self) -> bool:
        """Whether any weight on this ticket was captured under override."""
        return self._captured_unstable

    # ------------------------------------------------------- manual entry

    def authorise_manual_weight(self, *, approved_by: str, reason: str) -> None:
        """Permit a weight to be typed on this ticket -- FR-514, FR-515.

        The caller has already established the authority; what this records
        is *who* and *why*, because neither is recoverable afterwards and
        both end up on the audit entry and the ticket. The predecessor
        needed only a shared password and wrote nothing at all (D24).

        FR-519: this applies to one ticket. ``clear`` drops it, so the next
        truck starts from the indicator again.
        """
        authoriser = approved_by.strip()
        explanation = reason.strip()
        if not authoriser:
            raise ValueError("A manual weight must name who authorised it")
        if not explanation:
            raise ValueError("A manual weight needs a reason before it may be typed")
        self.manual_weight_authorised_by = authoriser
        self.manual_weight_reason = explanation
        log.warning("manual weight authorised by %s: %s", authoriser, explanation)

    @property
    def manual_weight_authorised(self) -> bool:
        """Whether a weight may be typed on this ticket at all.

        The weight boxes are read-only until this is true. Nothing validates
        a typed weight differently from a captured one -- FR-518 -- because
        both arrive on the same draft and ``validate`` checks the draft.
        """
        return self.manual_weight_authorised_by is not None

    # ------------------------------------------------------------- stored tare

    def use_stored_tare(self) -> None:
        """Switch to the stored-tare mode -- BR-402, BR-403.

        Requires an explicit operator action; a stored tare is never applied
        silently, because it decides what the customer is charged.
        """
        if self.stored_tare_kg is None:
            raise ValueError("This vehicle has no stored tare")
        self.draft.ticket_type = TicketType.STORED_TARE
        self.draft.stored_tare = self.stored_tare_kg

    # ------------------------------------------------------------ derived

    def net_weight(self) -> int | None:
        """The live net, or None when it cannot be computed yet.

        BR-417: a calculation failure is never silent, but an incomplete
        ticket is not a failure -- the operator has simply not finished.
        """
        mode = self.draft.ticket_type
        if mode is TicketType.WEIGH_ONLY:
            return None
        try:
            if mode is TicketType.STORED_TARE:
                if self.draft.first_weight is None or self.draft.stored_tare is None:
                    return None
                return net_from_stored_tare(self.draft.first_weight, self.draft.stored_tare)
            if self.draft.first_weight is None or self.draft.second_weight is None:
                return None
            return net_from_two_weights(self.draft.first_weight, self.draft.second_weight)
        except CalculationError:
            return None

    def charge_breakdown(self) -> tuple[Decimal, Decimal, Decimal] | None:
        """``(taxable, gst, total)`` for the charges panel, or None.

        FR-411: derived and read-only. Recalculates as its inputs change.
        """
        if self.draft.weighment_charge in (None, ""):
            return None
        try:
            result = gst_breakdown(
                self.draft.weighment_charge,
                rate_percent=self.gst.rate_percent,
                treatment=self.gst.treatment,
                inter_state=self.gst.inter_state,
                enabled=self.gst.enabled,
            )
        except CalculationError:
            return None
        return result.taxable, result.gst, result.total

    # ----------------------------------------------------------- validation

    def refresh_mandatory_fields(self) -> None:
        """Rebuild the FR-600 map the validator reads.

        Called whenever the form changes, because which fields are blank is
        what the check is about. Only configured names are included: a field
        absent from the map is simply not checked, which is how a site that
        does not collect a transporter avoids being asked for one.
        """
        draft = self.draft
        self.draft.mandatory_fields = {
            name: getattr(draft, name, None) for name in sorted(self.mandatory_field_names)
        }

    def validate(
        self,
        *,
        party_outstanding: Decimal | None = None,
        party_credit_limit: Decimal | None = None,
    ) -> ValidationResult:
        """Run the §4.8 chain against the current draft.

        ``completing`` tells rule 6 whether a second weight is due. A
        two-visit ticket on its first visit has only the first weight and
        saves as PENDING (§4.3); the same draft on the return visit must
        have both.
        """
        return validate_for_save(
            self.draft,
            completing=self.pending_ticket_number is not None,
            limits=self.limits,
            goods_trading_enabled=self.goods_trading_enabled,
            party_outstanding=party_outstanding,
            party_credit_limit=party_credit_limit,
        )

    def resulting_status(self) -> TicketStatus:
        """What status a save would produce -- §4.1."""
        return resolve_initial_status(
            self.draft.ticket_type,
            has_second_weight=self.draft.second_weight is not None,
        )

    # ---------------------------------------------------------------- reset

    def clear(self) -> None:
        """Start a fresh ticket.

        FR-608: Movement, Load/Unload and Payment mode reset to no selection
        rather than remembering the last ticket's choice -- a sticky
        Sales/Purchase flag silently mislabels transactions.

        The stability tracker is NOT reset: the platform's state has not
        changed just because the operator cleared the form.
        """
        self.draft = TicketDraft(ticket_type=TicketType.TWO_VISIT)
        self.stored_tare_kg = None
        self.stored_tare_captured_at = None
        self.pending_ticket_number = None
        self.manual_weight_authorised_by = None
        self.manual_weight_reason = None
        self.restored = None
        self._captured_unstable = False

    def load_pending(self, pending: PendingTicket) -> None:
        """Restore a pending ticket for its second weighment -- FR-400.

        The FULL saved ticket is restored, not three fields. The predecessor
        restored only the first weight, the party and the bill number,
        silently discarding the material, product, container and locations the
        operator had entered on the first visit -- so a completed ticket could
        disagree with the pending slip the driver was already holding.
        """
        self.pending_ticket_number = pending.ticket_number
        self.draft.ticket_type = TicketType.TWO_VISIT
        self.draft.first_weight = pending.first_weight_kg
        self.draft.second_weight = None
        self.draft.vehicle_number = pending.vehicle_number

        # Every descriptive field, not a chosen few. This method previously
        # restored the first weight, the vehicle and the payment mode while
        # its docstring claimed otherwise -- the predecessor's defect with a
        # comment denying it.
        self.draft.party = pending.party_name
        self.draft.product = pending.product
        self.draft.material = pending.material
        self.draft.container_no = pending.container_no
        self.draft.load_location = pending.load_location
        self.draft.unload_location = pending.unload_location
        self.draft.transporter = pending.transporter
        self.draft.driver_name = pending.driver_name
        self.draft.remarks = pending.remarks
        if pending.movement is not None:
            self.draft.movement = pending.movement
        if pending.load_unload is not None:
            self.draft.load_unload = pending.load_unload
        if pending.payment_mode is not None:
            self.draft.payment_mode = pending.payment_mode
        if pending.rate_per_tonne is not None:
            self.draft.rate_per_tonne = pending.rate_per_tonne
        if pending.weighment_charge is not None:
            self.draft.weighment_charge = pending.weighment_charge

        self.refresh_mandatory_fields()
        self.restored = pending
