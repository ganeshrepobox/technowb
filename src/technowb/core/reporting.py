"""Report shapes, filters and totals -- docs/REQUIREMENTS.md §11.

Pure: no database, no Qt, no file access. What a report *is* -- its columns,
which of them total, and how a row is excluded from those totals -- is
decided here, so the same definition drives the grid, the Excel sheet, the
CSV and the PDF. One definition is what makes FR-1123's "totals in every
output" true by construction rather than by three code paths agreeing.

**Totals are keyed by column, never by position.** That is defect D7: the
predecessor wrote its totals to hard-coded column indices, so the charges
total landed in the Net Weight column. A total that cannot name its column
cannot be checked.

**Cancelled and voided rows are shown and not counted.** FR-1105. They stay
visible (FR-1202) because a ticket that was cancelled is evidence; they are
excluded from every total because the load never happened.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from technowb.core.types import TicketStatus

__all__ = [
    "Align",
    "Column",
    "ColumnKind",
    "ReportFilter",
    "ReportResult",
    "ReportType",
    "compute_totals",
]


class ReportType(StrEnum):
    """The five v1.0 reports -- docs/V1-SCOPE.md.

    §11 catalogues nine. These five are the ones that close a shift and
    settle a dispute; the other four are the same query with a different
    GROUP BY and are deferred without rework.
    """

    REGISTER = "Ticket register"
    DAY_END = "Day-end summary"
    OPEN_TICKETS = "Open tickets and ageing"
    PARTY_SUMMARY = "Party summary"
    AUDIT = "Audit and exceptions"


class ColumnKind(StrEnum):
    """How a value is formatted and whether it can be summed."""

    TEXT = "TEXT"
    INTEGER = "INTEGER"
    WEIGHT = "WEIGHT"
    MONEY = "MONEY"
    DATETIME = "DATETIME"
    DURATION = "DURATION"


class Align(StrEnum):
    LEFT = "LEFT"
    RIGHT = "RIGHT"


@dataclass(frozen=True, slots=True)
class Column:
    """One column, in every output format."""

    key: str
    title: str
    kind: ColumnKind = ColumnKind.TEXT
    total: bool = False
    width: int = 14

    @property
    def align(self) -> Align:
        return (
            Align.RIGHT
            if self.kind in (ColumnKind.INTEGER, ColumnKind.WEIGHT, ColumnKind.MONEY)
            else Align.LEFT
        )


#: Statuses excluded from every total -- FR-1105.
EXCLUDED_FROM_TOTALS: frozenset[str] = frozenset(
    {TicketStatus.CANCELLED.value, TicketStatus.VOIDED.value}
)

#: What an operational report shows unless the operator asks otherwise --
#: FR-1103. The predecessor had no status filter at all, so a cancelled
#: ticket sat in the register looking like a live one.
DEFAULT_STATUSES: frozenset[str] = frozenset(
    {TicketStatus.PENDING.value, TicketStatus.COMPLETED.value}
)


@dataclass(frozen=True, slots=True)
class ReportFilter:
    """FR-1101: every filter applies together, not one dimension at a time.

    Text filters are **contains** matches (FR-1102). The predecessor offered
    only exact equality, so an operator who could not recall a party's exact
    spelling could not find their tickets.
    """

    date_from: date | None = None
    date_to: date | None = None
    party: str = ""
    vehicle: str = ""
    product: str = ""
    material: str = ""
    operator: str = ""
    movement: str = ""
    load_unload: str = ""
    payment_mode: str = ""
    ticket_type: str = ""
    statuses: frozenset[str] = field(default_factory=lambda: DEFAULT_STATUSES)
    event_type: str = ""

    def describe(self) -> tuple[str, ...]:
        """The criteria, for the PDF header -- FR-1122.

        A report that does not say what it was filtered by is a page of
        numbers nobody can reproduce. The predecessor's PDF carried only a
        title and a date range.
        """
        parts: list[str] = []
        if self.date_from or self.date_to:
            start = f"{self.date_from:%d-%m-%Y}" if self.date_from else "the beginning"
            end = f"{self.date_to:%d-%m-%Y}" if self.date_to else "today"
            parts.append(f"Dates: {start} to {end}")
        for label, value in (
            ("Party", self.party),
            ("Vehicle", self.vehicle),
            ("Product", self.product),
            ("Material", self.material),
            ("Operator", self.operator),
            ("Movement", self.movement),
            ("Load/unload", self.load_unload),
            ("Payment", self.payment_mode),
            ("Ticket type", self.ticket_type),
            ("Event", self.event_type),
        ):
            if value.strip():
                parts.append(f"{label}: {value.strip()}")
        if self.statuses:
            parts.append(f"Status: {', '.join(sorted(self.statuses))}")
        else:
            parts.append("Status: all, including cancelled and voided")
        return tuple(parts)


@dataclass(frozen=True, slots=True)
class ReportResult:
    """A rendered report: columns, rows, totals and how it was filtered."""

    report_type: ReportType
    columns: tuple[Column, ...]
    rows: tuple[dict[str, object], ...]
    totals: dict[str, Decimal | int]
    criteria: tuple[str, ...]
    generated_at: datetime

    @property
    def title(self) -> str:
        return self.report_type.value

    @property
    def record_count(self) -> int:
        """FR-1104: shown on screen, not only in an export."""
        return len(self.rows)

    def value(self, row: dict[str, object], column: Column) -> object:
        return row.get(column.key)

    def total_for(self, column: Column) -> Decimal | int | None:
        """The total for a column, by **key**.

        Defect D7: the predecessor wrote totals to hard-coded column
        indices, so the charges total landed under Net Weight. Looking a
        total up by the column it belongs to makes that impossible.
        """
        return self.totals.get(column.key) if column.total else None


def compute_totals(
    columns: Sequence[Column],
    rows: Iterable[dict[str, object]],
    *,
    status_key: str = "status",
) -> dict[str, Decimal | int]:
    """Sum the totalling columns, skipping cancelled and voided rows.

    FR-1105. The excluded rows are still **in** ``rows`` -- they are shown,
    marked, and simply not counted. Filtering them out before totalling
    would make FR-1202's "remains visible" and FR-1105's "excluded from
    every total" fight each other.
    """
    totals: dict[str, Decimal | int] = {}
    for column in columns:
        if not column.total:
            continue
        totals[column.key] = Decimal("0") if column.kind is ColumnKind.MONEY else 0

    for row in rows:
        if str(row.get(status_key, "")) in EXCLUDED_FROM_TOTALS:
            continue
        for column in columns:
            if not column.total:
                continue
            value = row.get(column.key)
            if value is None:
                continue
            if column.kind is ColumnKind.MONEY:
                totals[column.key] = Decimal(totals[column.key]) + Decimal(str(value))
            else:
                # str() first: a value arriving from SQLite may be a str, and
                # int("12") works where int(object) does not.
                totals[column.key] = int(totals[column.key]) + int(str(value))
    return totals
