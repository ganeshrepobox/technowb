"""Enumerations and value objects shared across the business rules.

Pure definitions only -- no behaviour that belongs elsewhere, and nothing
imported from outside `core/`.

Terminology follows the glossary in docs/REQUIREMENTS.md section 2, which
exists because the predecessor conflated three unrelated money concepts into
`fare`, `amount` and `rate_per_ton` and nobody could tell them apart.
"""

from __future__ import annotations

from decimal import Decimal
from enum import StrEnum

__all__ = [
    "GrossTareIdentity",
    "GstTreatment",
    "LoadUnload",
    "Movement",
    "PaymentMode",
    "Rupees",
    "TicketStatus",
    "TicketType",
    "Weight",
]

# Kilograms, always a whole number once rounded (BR-414, BR-415).
Weight = int

# Money. Decimal, never float -- FR-1603 requires exact decimals, and
# binary floating point cannot represent 0.01.
Rupees = Decimal


class TicketStatus(StrEnum):
    """Lifecycle states -- docs/REQUIREMENTS.md section 4.1.

    DRAFT is not persisted. CANCELLED and VOIDED are terminal: BR-400 allows
    no un-cancel, and a corrected ticket is a NEW ticket referencing the
    cancelled one.
    """

    DRAFT = "DRAFT"
    PENDING = "PENDING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    VOIDED = "VOIDED"


class TicketType(StrEnum):
    """The four weighment modes -- docs/REQUIREMENTS.md sections 4.2 to 4.5.

    SINGLE_VISIT was impossible in the predecessor: the save routine refused
    any ticket carrying a second weight unless a pending session had been
    selected, and only the second-weight button set that token (defect D3).
    """

    TWO_VISIT = "TWO_VISIT"
    STORED_TARE = "STORED_TARE"
    SINGLE_VISIT = "SINGLE_VISIT"
    WEIGH_ONLY = "WEIGH_ONLY"


class Movement(StrEnum):
    """Goods leaving (sale) or arriving (purchase).

    Distinct from LoadUnload. Both existed in the predecessor's data model
    and on its printed ticket, and neither had an input control -- so both
    were permanently blank (defect D2).
    """

    SALES = "SALES"
    PURCHASE = "PURCHASE"


class LoadUnload(StrEnum):
    """Whether the vehicle is loaded or unloaded at this site."""

    LOAD = "LOAD"
    UNLOAD = "UNLOAD"


class PaymentMode(StrEnum):
    """FR-1007: mandatory on every ticket."""

    CASH = "CASH"
    CREDIT = "CREDIT"
    UPI = "UPI"
    CARD = "CARD"


class GstTreatment(StrEnum):
    """Whether the entered charge includes GST -- FR-1003."""

    EXCLUSIVE = "EXCLUSIVE"
    INCLUSIVE = "INCLUSIVE"


class GrossTareIdentity(StrEnum):
    """Which captured weight was the loaded one -- FR-401.

    The predecessor stored only `abs(second - first)` and had no gross/tare
    semantics at all, so it could not answer "what did this truck carry in?".
    UNKNOWN exists for migrated historical tickets where the answer cannot
    be reconstructed (FR-1807).
    """

    FIRST_IS_GROSS = "FIRST_IS_GROSS"
    SECOND_IS_GROSS = "SECOND_IS_GROSS"
    UNKNOWN = "UNKNOWN"
