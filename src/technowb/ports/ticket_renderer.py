"""The ticket-rendering port.

``TicketView`` is a flat view model, deliberately. The renderer must not
depend on the ORM: a slip is generated from stored data on demand (FR-814),
including for a ticket migrated from the predecessor whose fields do not map
cleanly onto the new entities.

Everything here is a plain value. No Decimal arithmetic, no database, no Qt --
the renderer formats what it is given and nothing more.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Protocol

__all__ = [
    "CompanyHeader",
    "PrintLayout",
    "PrinterType",
    "TicketRenderer",
    "TicketView",
]


class PrinterType(StrEnum):
    """docs/PRINT-LAYOUTS.md B1."""

    LASER = "LASER"
    THERMAL = "THERMAL"
    DOT = "DOT"


class PrintLayout(StrEnum):
    """The eight layouts.

    ``A5_SINGLE`` and ``A5_DOUBLE`` are misnomers kept for migration
    compatibility (FR-802): both use an A4 page. ``A5_SINGLE`` is an alias of
    ``A4_SINGLE`` -- the predecessor called the same renderer for both.
    """

    A4_SINGLE = "A4_SINGLE"
    A4_SINGLE_LARGE = "A4_SINGLE_LARGE"
    A4_2 = "A4_2"
    A4_3 = "A4_3"
    A5_SINGLE = "A5_SINGLE"
    A5_DOUBLE = "A5_DOUBLE"
    THERMAL = "THERMAL"
    DOT = "DOT"


@dataclass(frozen=True, slots=True)
class CompanyHeader:
    """Per-site branding -- section 13.2.

    ``owner`` is carried but never printed: the predecessor collected it in
    its settings dialog and no layout ever used it (AS-IS section A6). Kept so
    migration does not silently drop it.
    """

    name: str = ""
    address: str = ""
    gstin: str = ""
    phone: str = ""
    owner: str = ""


@dataclass(frozen=True, slots=True)
class TicketView:
    """Everything a slip can print.

    Weights are whole kilograms and already rounded (BR-415). Money is
    Decimal (FR-1603). Blank optional fields are omitted from the slip rather
    than printed as empty labels, matching the predecessor.
    """

    ticket_number: str
    issued_at: datetime

    vehicle_number: str
    party_name: str = ""
    party_gstin: str = ""
    party_address: str = ""
    product: str = ""
    material: str = ""
    container_no: str = ""
    load_location: str = ""
    unload_location: str = ""
    transporter: str = ""
    driver_name: str = ""

    first_weight_kg: int | None = None
    second_weight_kg: int | None = None
    net_weight_kg: int | None = None

    stored_tare_used: bool = False
    stored_tare_kg: int | None = None
    stored_tare_captured_at: datetime | None = None

    weighment_charge: Decimal | None = None
    gst_taxable: Decimal | None = None
    gst_amount: Decimal | None = None
    cgst_amount: Decimal | None = None
    sgst_amount: Decimal | None = None
    igst_amount: Decimal | None = None
    total_payable: Decimal | None = None

    rate_per_tonne: Decimal | None = None
    goods_value: Decimal | None = None

    operator_name: str = ""
    # Markings the predecessor had no concept of.
    is_cancelled: bool = False
    cancellation_reason: str = ""
    reprint_number: int = 0  # 0 = the original
    is_manual_weight: bool = False
    is_simulated: bool = False
    is_trial: bool = False

    photo_paths: tuple[Path, ...] = field(default_factory=tuple)

    @property
    def is_empty_movement(self) -> bool:
        """FR-909: the ``EMPTY`` product classifier, now driven by a flag on
        the product master rather than a string comparison. Retained here so
        the reprint chooser can still show the L/E marker operators expect."""
        return self.product.strip().upper() == "EMPTY"


class TicketRenderer(Protocol):
    """Renders a ticket to a PDF file.

    Implemented by the ReportLab adapter. A port so the weighment service can
    be tested without generating PDFs, and so FR-814's "regenerate from
    stored data" is a single call rather than a file lookup.
    """

    def render(
        self,
        ticket: TicketView,
        *,
        company: CompanyHeader,
        layout: PrintLayout,
        output_path: Path,
    ) -> Path:
        """Write the slip and return its path."""
        ...
