"""Building the five v1.0 reports -- §11.

**Every report runs against the ticket store directly** (FR-1100). The
predecessor re-opened every ticket's Excel file, twice per generate, so a
report was slow, invisible to tickets whose PDF had failed, and silently
dropped any ticket whose date string would not parse (defects D5, D6, D8).

**Aggregation happens in SQL** (CLAUDE.md, defects D5 and D7). A GROUP BY
over 100,000 rows is what makes NFR-103's five-second target reachable;
pulling them into Python to add up is what made the predecessor's reports
unusable.

**The data set is rebuilt on every generate** (FR-1108). The predecessor
loaded it once at window construction and never refreshed, and its report
type selector had no change binding at all -- so choosing a type left the
value list stale.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Protocol

from sqlalchemy import ColumnElement, Select, func, select
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.models import AuditLog, Material, Party, Product, Ticket, User, Vehicle
from technowb.core.reporting import (
    Column,
    ColumnKind,
    ReportFilter,
    ReportResult,
    ReportType,
    compute_totals,
)
from technowb.core.types import TicketStatus

__all__ = ["ReportService"]

log = logging.getLogger(__name__)


class _Clock(Protocol):
    def __call__(self) -> datetime: ...


#: A column `_sum` can add up. Spelled out rather than `ColumnElement[Any]`
#: so passing a text column is a type error rather than a SQL one.
_SummableColumn = (
    InstrumentedAttribute[int | None]
    | InstrumentedAttribute[Decimal]
    | InstrumentedAttribute[Decimal | None]
)


# --------------------------------------------------------------- columns

REGISTER_COLUMNS: tuple[Column, ...] = (
    Column("ticket_number", "Ticket", width=18),
    Column("date", "Date", ColumnKind.DATETIME, width=18),
    Column("vehicle", "Vehicle", width=14),
    Column("party", "Party", width=24),
    Column("material", "Material", width=16),
    Column("product", "Product", width=14),
    Column("first_weight_kg", "First", ColumnKind.WEIGHT, width=10),
    Column("second_weight_kg", "Second", ColumnKind.WEIGHT, width=10),
    Column("net_weight_kg", "Net", ColumnKind.WEIGHT, total=True, width=10),
    Column("weighment_charge", "Charge", ColumnKind.MONEY, total=True, width=12),
    Column("gst_amount", "GST", ColumnKind.MONEY, total=True, width=10),
    Column("total_payable", "Total", ColumnKind.MONEY, total=True, width=12),
    Column("payment_mode", "Payment", width=10),
    Column("operator", "Operator", width=16),
    Column("status", "Status", width=12),
)

OPEN_TICKET_COLUMNS: tuple[Column, ...] = (
    Column("ticket_number", "Ticket", width=18),
    Column("date", "First weight at", ColumnKind.DATETIME, width=18),
    Column("vehicle", "Vehicle", width=14),
    Column("party", "Party", width=24),
    Column("material", "Material", width=16),
    Column("first_weight_kg", "First weight", ColumnKind.WEIGHT, width=12),
    Column("age_hours", "Age (h)", ColumnKind.INTEGER, width=9),
    Column("bucket", "Bucket", width=12),
    Column("stale", "Stale", width=8),
    Column("status", "Status", width=10),
)

PARTY_SUMMARY_COLUMNS: tuple[Column, ...] = (
    Column("party", "Party", width=30),
    Column("tickets", "Tickets", ColumnKind.INTEGER, total=True, width=10),
    Column("net_weight_kg", "Net weight", ColumnKind.WEIGHT, total=True, width=14),
    Column("weighment_charge", "Charges", ColumnKind.MONEY, total=True, width=14),
    Column("goods_value", "Goods value", ColumnKind.MONEY, total=True, width=14),
)

AUDIT_COLUMNS: tuple[Column, ...] = (
    Column("occurred_at", "When", ColumnKind.DATETIME, width=18),
    Column("user_name", "Who", width=18),
    Column("user_role", "Role", width=12),
    Column("event_type", "Event", width=22),
    Column("entity", "Entity", width=18),
    Column("description", "What", width=40),
    Column("reason", "Reason", width=28),
    Column("change", "Old to new", width=30),
)

DAY_END_COLUMNS: tuple[Column, ...] = (
    Column("measure", "Measure", width=34),
    Column("value", "Value", width=20),
)

#: FR-1116's buckets, in order. The boundaries are the requirement's.
AGE_BUCKETS: tuple[tuple[str, int], ...] = (
    ("under 4 h", 4),
    ("4-12 h", 12),
    ("12-24 h", 24),
    ("over 24 h", 10_000),
)


@dataclass
class ReportService:
    """Builds a `ReportResult` for each of the five v1.0 reports."""

    db: DbSession
    clock: _Clock
    #: FR-406: an open ticket older than this is flagged stale.
    stale_after_hours: int = 24

    def build(self, report_type: ReportType, criteria: ReportFilter) -> ReportResult:
        builders = {
            ReportType.REGISTER: self._register,
            ReportType.DAY_END: self._day_end,
            ReportType.OPEN_TICKETS: self._open_tickets,
            ReportType.PARTY_SUMMARY: self._party_summary,
            ReportType.AUDIT: self._audit,
        }
        return builders[report_type](criteria)

    # -------------------------------------------------------- filtering

    def _ticket_query(self, criteria: ReportFilter) -> Select[tuple[Ticket]]:
        """Apply every filter together -- FR-1101.

        The predecessor offered eight single-field equality filters that did
        not combine, so "this party, last week" was two separate searches
        and a manual intersection.
        """
        statement = select(Ticket)
        for condition in self._conditions(criteria):
            statement = statement.where(condition)
        return statement

    def _conditions(self, criteria: ReportFilter) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = []
        if criteria.date_from:
            conditions.append(Ticket.created_at >= datetime.combine(criteria.date_from, time.min))
        if criteria.date_to:
            conditions.append(Ticket.created_at <= datetime.combine(criteria.date_to, time.max))
        if criteria.statuses:
            conditions.append(Ticket.status.in_(sorted(criteria.statuses)))

        # FR-1102: contains, not equals. An operator who cannot recall the
        # exact spelling of a party must still be able to find their tickets.
        if criteria.party.strip():
            conditions.append(
                Ticket.party_id.in_(
                    select(Party.id).where(Party.name.ilike(f"%{criteria.party.strip()}%"))
                )
            )
        if criteria.vehicle.strip():
            conditions.append(
                Ticket.vehicle_id.in_(
                    select(Vehicle.id).where(Vehicle.number.ilike(f"%{criteria.vehicle.strip()}%"))
                )
            )
        if criteria.product.strip():
            conditions.append(
                Ticket.product_id.in_(
                    select(Product.id).where(Product.name.ilike(f"%{criteria.product.strip()}%"))
                )
            )
        if criteria.material.strip():
            conditions.append(
                Ticket.material_id.in_(
                    select(Material.id).where(Material.name.ilike(f"%{criteria.material.strip()}%"))
                )
            )
        if criteria.operator.strip():
            conditions.append(
                Ticket.operator_id.in_(
                    select(User.id).where(User.full_name.ilike(f"%{criteria.operator.strip()}%"))
                )
            )
        for value, column in (
            (criteria.movement, Ticket.movement),
            (criteria.load_unload, Ticket.load_unload),
            (criteria.payment_mode, Ticket.payment_mode),
            (criteria.ticket_type, Ticket.ticket_type),
        ):
            if value.strip():
                conditions.append(column == value.strip())
        return conditions

    # --------------------------------------------------------- register

    def _register(self, criteria: ReportFilter) -> ReportResult:
        """FR-1111. Every ticket in range, one row each."""
        tickets = self.db.scalars(
            self._ticket_query(criteria).order_by(Ticket.created_at.desc())
        ).all()
        rows = tuple(self._register_row(ticket) for ticket in tickets)
        return self._result(ReportType.REGISTER, REGISTER_COLUMNS, rows, criteria)

    def _register_row(self, ticket: Ticket) -> dict[str, object]:
        return {
            "ticket_number": ticket.ticket_number,
            # FR-1110, defect D8: a real datetime, so the Time column shows a
            # time. The predecessor's was permanently blank because its
            # writer never emitted one.
            "date": ticket.created_at,
            "vehicle": ticket.vehicle.number if ticket.vehicle else "",
            "party": ticket.party.name if ticket.party else "",
            "material": ticket.material.name if ticket.material else "",
            "product": ticket.product.name if ticket.product else "",
            "first_weight_kg": ticket.first_weight_kg,
            "second_weight_kg": ticket.second_weight_kg,
            "net_weight_kg": ticket.net_weight_kg,
            "weighment_charge": ticket.weighment_charge,
            "gst_amount": ticket.gst_amount,
            "total_payable": ticket.total_payable,
            "payment_mode": ticket.payment_mode,
            "operator": ticket.operator.full_name if ticket.operator else "",
            "status": ticket.status,
        }

    # ------------------------------------------------------ open tickets

    def _open_tickets(self, criteria: ReportFilter) -> ReportResult:
        """FR-1116, FR-405, FR-406: what is still on site, and for how long."""
        now = self.clock()
        statement = (
            select(Ticket)
            .where(Ticket.status == TicketStatus.PENDING.value)
            .order_by(Ticket.created_at)
        )
        if criteria.date_from:
            statement = statement.where(
                Ticket.created_at >= datetime.combine(criteria.date_from, time.min)
            )
        if criteria.vehicle.strip():
            statement = statement.where(
                Ticket.vehicle_id.in_(
                    select(Vehicle.id).where(Vehicle.number.ilike(f"%{criteria.vehicle.strip()}%"))
                )
            )

        rows: list[dict[str, object]] = []
        for ticket in self.db.scalars(statement):
            captured = ticket.first_weight_at or ticket.created_at
            age = now - captured
            hours = int(age.total_seconds() // 3600)
            rows.append(
                {
                    "ticket_number": ticket.ticket_number,
                    "date": captured,
                    "vehicle": ticket.vehicle.number if ticket.vehicle else "",
                    "party": ticket.party.name if ticket.party else "",
                    "material": ticket.material.name if ticket.material else "",
                    "first_weight_kg": ticket.first_weight_kg,
                    "age_hours": hours,
                    "bucket": _bucket(age),
                    "stale": "STALE" if hours >= self.stale_after_hours else "",
                    "status": ticket.status,
                }
            )
        return self._result(ReportType.OPEN_TICKETS, OPEN_TICKET_COLUMNS, tuple(rows), criteria)

    # ----------------------------------------------------- party summary

    def _party_summary(self, criteria: ReportFilter) -> ReportResult:
        """FR-1113. Grouped in SQL, with a grand total.

        Cancelled and voided tickets are excluded in the query rather than
        after it: a summary row is already an aggregate, so there is no
        individual row left to show-but-not-count (FR-1105).
        """
        conditions = [
            condition for condition in self._conditions(criteria) if condition is not None
        ]
        statement = (
            select(
                func.coalesce(Party.name, "(no party)").label("party"),
                func.count(Ticket.id).label("tickets"),
                func.coalesce(func.sum(Ticket.net_weight_kg), 0).label("net_weight_kg"),
                func.coalesce(func.sum(Ticket.weighment_charge), 0).label("weighment_charge"),
                func.coalesce(func.sum(Ticket.goods_value), 0).label("goods_value"),
            )
            .select_from(Ticket)
            .outerjoin(Party, Ticket.party_id == Party.id)
            .where(Ticket.status.notin_(sorted(_EXCLUDED)))
            .group_by("party")
            .order_by(func.coalesce(Party.name, "(no party)"))
        )
        for condition in conditions:
            statement = statement.where(condition)

        rows = tuple(
            {
                "party": row.party,
                "tickets": int(row.tickets),
                "net_weight_kg": int(row.net_weight_kg or 0),
                "weighment_charge": _money(row.weighment_charge),
                "goods_value": _money(row.goods_value),
                # No status column on a summary row, so nothing is excluded
                # a second time when the grand total is computed.
                "status": TicketStatus.COMPLETED.value,
            }
            for row in self.db.execute(statement)
        )
        return self._result(ReportType.PARTY_SUMMARY, PARTY_SUMMARY_COLUMNS, rows, criteria)

    # --------------------------------------------------------- day-end

    def _day_end(self, criteria: ReportFilter) -> ReportResult:
        """FR-1112. What the owner reconciles cash against.

        A list of measures rather than a grid of tickets, because that is
        what it is used for: counting the money in the drawer against what
        the software says was taken.
        """
        base = self._conditions(criteria)
        rows: list[dict[str, object]] = []

        def add(measure: str, value: object) -> None:
            rows.append({"measure": measure, "value": value, "status": "SUMMARY"})

        add("Vehicle count", self._count(base))
        add("Total net tonnage (kg)", int(self._sum(base, Ticket.net_weight_kg)))
        add("Total weighment charges", self._sum(base, Ticket.weighment_charge))
        add("GST", self._sum(base, Ticket.gst_amount))
        add("Total payable", self._sum(base, Ticket.total_payable))

        for mode in ("CASH", "CREDIT", "UPI", "CARD"):
            add(
                f"  of which {mode.title()}",
                self._sum(base, Ticket.total_payable, extra=Ticket.payment_mode == mode),
            )

        for ticket_type in ("TWO_VISIT", "STORED_TARE", "SINGLE_VISIT", "WEIGH_ONLY"):
            label = ticket_type.replace("_", " ").title()
            add(f"  {label} tickets", self._count(base, extra=Ticket.ticket_type == ticket_type))

        # The exception counts: the numbers an owner reads to decide whether
        # to ask somebody a question. Cancelled and voided are counted here
        # precisely because they are excluded everywhere else (FR-1105) --
        # if nothing reported them, nobody would know they had happened.
        add(
            "Cancelled tickets",
            self._count(base, extra=Ticket.status == TicketStatus.CANCELLED.value, live=False),
        )
        add(
            "Voided tickets",
            self._count(base, extra=Ticket.status == TicketStatus.VOIDED.value, live=False),
        )
        add("Manual weight overrides", self._count(base, extra=Ticket.manual_weight.is_(True)))
        add("Unstable captures", self._count(base, extra=Ticket.unstable_capture.is_(True)))

        add("Opening ticket number", self._edge_number(base, first=True))
        add("Closing ticket number", self._edge_number(base, first=False))

        for name, count in self._per_operator(base):
            add(f"  {name}", count)

        return self._result(ReportType.DAY_END, DAY_END_COLUMNS, tuple(rows), criteria)

    def _count(
        self,
        base: Sequence[ColumnElement[bool]],
        *,
        extra: ColumnElement[bool] | None = None,
        live: bool = True,
    ) -> int:
        """How many tickets match, excluding cancelled and voided by default.

        ``live=False`` is for the exception counts, which are *about* the
        excluded ones. Their own status filter replaces the default rather
        than fighting it.
        """
        statement = select(func.count()).select_from(Ticket)
        for condition in base:
            statement = statement.where(condition)
        if live:
            statement = statement.where(Ticket.status.notin_(sorted(_EXCLUDED)))
        if extra is not None:
            statement = statement.where(extra)
        return int(self.db.scalar(statement) or 0)

    def _sum(
        self,
        base: Sequence[ColumnElement[bool]],
        column: InstrumentedAttribute[int | None]
        | InstrumentedAttribute[Decimal]
        | InstrumentedAttribute[Decimal | None],
        *,
        extra: ColumnElement[bool] | None = None,
    ) -> Decimal:
        """Summed in SQL. FR-1105 excludes cancelled and voided."""
        statement = select(func.coalesce(func.sum(column), 0)).select_from(Ticket)
        for condition in base:
            statement = statement.where(condition)
        statement = statement.where(Ticket.status.notin_(sorted(_EXCLUDED)))
        if extra is not None:
            statement = statement.where(extra)
        return _money(self.db.scalar(statement))

    def _edge_number(self, base: Sequence[ColumnElement[bool]], *, first: bool) -> str:
        """FR-1112: the opening and closing ticket numbers for the shift.

        What makes a day-end reconcilable: the owner can see the range of
        numbers issued and check none is missing from the register.
        """
        statement = select(Ticket.ticket_number).select_from(Ticket)
        for condition in base:
            statement = statement.where(condition)
        statement = statement.order_by(
            Ticket.created_at.asc() if first else Ticket.created_at.desc()
        ).limit(1)
        return str(self.db.scalar(statement) or "—")

    def _per_operator(self, base: Sequence[ColumnElement[bool]]) -> list[tuple[str, int]]:
        """FR-1112's per-operator breakdown, which the shift handover uses."""
        statement = (
            select(User.full_name, func.count(Ticket.id))
            .select_from(Ticket)
            .join(User, Ticket.operator_id == User.id)
            .where(Ticket.status.notin_(sorted(_EXCLUDED)))
            .group_by(User.full_name)
            .order_by(User.full_name)
        )
        for condition in base:
            statement = statement.where(condition)
        return [(str(name), int(count)) for name, count in self.db.execute(statement)]

    # ------------------------------------------------------------ audit

    def _audit(self, criteria: ReportFilter) -> ReportResult:
        """FR-1117. Who did what, when, why, and from what to what."""
        statement = select(AuditLog).order_by(AuditLog.occurred_at.desc())
        if criteria.date_from:
            statement = statement.where(
                AuditLog.occurred_at >= datetime.combine(criteria.date_from, time.min)
            )
        if criteria.date_to:
            statement = statement.where(
                AuditLog.occurred_at <= datetime.combine(criteria.date_to, time.max)
            )
        if criteria.event_type.strip():
            statement = statement.where(
                AuditLog.event_type.ilike(f"%{criteria.event_type.strip()}%")
            )
        if criteria.operator.strip():
            statement = statement.where(AuditLog.user_name.ilike(f"%{criteria.operator.strip()}%"))

        rows = tuple(
            {
                "occurred_at": entry.occurred_at,
                "user_name": entry.user_name,
                "user_role": entry.user_role,
                "event_type": entry.event_type,
                "entity": f"{entry.entity_type or ''} {entry.entity_id or ''}".strip() or "—",
                "description": entry.description,
                "reason": entry.reason or "",
                "change": _change(entry),
                "status": "AUDIT",
            }
            for entry in self.db.scalars(statement)
        )
        return self._result(ReportType.AUDIT, AUDIT_COLUMNS, rows, criteria)

    # ---------------------------------------------------------- helpers

    def _result(
        self,
        report_type: ReportType,
        columns: tuple[Column, ...],
        rows: tuple[dict[str, object], ...],
        criteria: ReportFilter,
    ) -> ReportResult:
        return ReportResult(
            report_type=report_type,
            columns=columns,
            rows=rows,
            totals=compute_totals(columns, rows),
            criteria=criteria.describe(),
            generated_at=self.clock(),
        )


_EXCLUDED = {TicketStatus.CANCELLED.value, TicketStatus.VOIDED.value}


def _bucket(age: timedelta) -> str:
    hours = age.total_seconds() / 3600
    for label, ceiling in AGE_BUCKETS:
        if hours < ceiling:
            return label
    return AGE_BUCKETS[-1][0]


def _money(value: object) -> Decimal:
    if value is None:
        return Decimal("0.00")
    return Decimal(str(value))


def _change(entry: AuditLog) -> str:
    """Old to new, where the entry records one -- FR-1210."""
    if entry.old_value is None and entry.new_value is None:
        return ""
    return f"{entry.old_value or '—'} → {entry.new_value or '—'}"
