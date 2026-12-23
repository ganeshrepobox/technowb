"""Ticket number formatting and financial-year derivation.

docs/REQUIREMENTS.md section 7. Replaces the predecessor's bare incrementing
integer, which was operator-editable, not uniqueness-checked, reset to 1 on
any data reset, and silently reset to 1 if the increment write failed
(defects D26, D27).

This module formats and parses. It does NOT allocate -- allocation must be
atomic against the data store (FR-705), which is the repository's job. Keeping
them apart is what lets every rule here be tested without a database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

__all__ = [
    "NumberingError",
    "TicketNumberFormat",
    "financial_year",
    "financial_year_label",
]

_PREFIX_PATTERN = re.compile(r"^[A-Z0-9]{2,6}$")


class NumberingError(ValueError):
    """A ticket number could not be formatted or parsed."""


def financial_year(on: date, *, start_month: int = 4) -> int:
    """The financial year a date falls in, identified by its starting year.

    FR-701: the start month is configurable; April is the Indian default
    (OQ-4). A date in January 2027 with an April start belongs to the
    2026-27 year, so this returns 2026.
    """
    if not 1 <= start_month <= 12:
        raise NumberingError(f"Financial year start month must be 1-12, got {start_month}")
    return on.year if on.month >= start_month else on.year - 1


def financial_year_label(on: date, *, start_month: int = 4) -> str:
    """The financial year as it appears in a ticket number, e.g. ``26-27``.

    A January-start financial year is a single calendar year, so it is
    labelled with one pair rather than pretending to span two.
    """
    start = financial_year(on, start_month=start_month)
    if start_month == 1:
        return f"{start % 100:02d}-{start % 100:02d}"
    return f"{start % 100:02d}-{(start + 1) % 100:02d}"


@dataclass(frozen=True, slots=True)
class TicketNumberFormat:
    """Per-site ticket number configuration -- FR-700, FR-701.

    Default produces ``TSW/26-27/000147``. A site wanting plain sequential
    numbers sets ``include_financial_year=False`` and gets ``TSW/000147``.
    """

    site_prefix: str
    separator: str = "/"
    include_financial_year: bool = True
    financial_year_start_month: int = 4
    sequence_width: int = 6

    def __post_init__(self) -> None:
        if not _PREFIX_PATTERN.match(self.site_prefix):
            raise NumberingError(
                f"Site prefix must be 2-6 uppercase letters or digits, got {self.site_prefix!r}"
            )
        if not self.separator:
            raise NumberingError("Separator cannot be empty")
        if self.separator.isalnum():
            # An alphanumeric separator makes the number ambiguous to parse
            # and impossible to read aloud over the phone to support.
            raise NumberingError(f"Separator must not be alphanumeric, got {self.separator!r}")
        if not 1 <= self.sequence_width <= 12:
            raise NumberingError(f"Sequence width must be 1-12, got {self.sequence_width}")
        if not 1 <= self.financial_year_start_month <= 12:
            raise NumberingError(
                f"Financial year start month must be 1-12, got {self.financial_year_start_month}"
            )

    def format(self, sequence: int, *, on: date) -> str:
        """Render a ticket number.

        A sequence exceeding the configured width widens rather than
        truncating or wrapping. A site that outgrows six digits gets a longer
        number, never a duplicate one -- FR-704 makes uniqueness a hard
        constraint, and silently wrapping would violate it.
        """
        if sequence < 1:
            raise NumberingError(f"Sequence must be 1 or greater, got {sequence}")

        parts = [self.site_prefix]
        if self.include_financial_year:
            parts.append(financial_year_label(on, start_month=self.financial_year_start_month))
        parts.append(str(sequence).zfill(self.sequence_width))
        return self.separator.join(parts)

    def series_key(self, on: date) -> str:
        """Identifies the sequence this date draws from.

        FR-700: the sequence resets to 1 at the start of each financial year,
        so each year is a separate series. Without the financial-year
        component there is one perpetual series.
        """
        if not self.include_financial_year:
            return self.site_prefix
        year = financial_year(on, start_month=self.financial_year_start_month)
        return f"{self.site_prefix}:{year}"

    def parse_sequence(self, ticket_number: str) -> int:
        """Extract the sequence from a formatted ticket number.

        For the number-audit view of FR-707, which reports the last allocated
        number and any gaps.
        """
        parts = ticket_number.split(self.separator)
        expected = 3 if self.include_financial_year else 2
        if len(parts) != expected or parts[0] != self.site_prefix:
            raise NumberingError(
                f"{ticket_number!r} is not a ticket number for site {self.site_prefix}"
            )
        try:
            return int(parts[-1])
        except ValueError as exc:
            raise NumberingError(f"{ticket_number!r} has a non-numeric sequence") from exc
