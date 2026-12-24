"""Managing master data -- FR-901 to FR-909.

Two rules carry the weight here.

**FR-901: deactivate, never delete, while a ticket references it.** A hard
delete orphans historical tickets, which is what the predecessor did. A
master nobody has used can be removed outright; one that appears on a ticket
is switched off so it stops being offered and keeps meaning what it meant.

**FR-904: a stored tare is Supervisor authority and is audited.** It directly
determines what a customer is charged -- a tare 500 kg too high bills every
load of that vehicle 500 kg light, silently, for as long as nobody notices.
Old and new values are recorded, with who changed them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Protocol, TypeVar

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.models import (
    Container,
    Location,
    Material,
    Party,
    Product,
    Ticket,
    Vehicle,
)
from technowb.core.permissions import Capability
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import Session

__all__ = ["MasterInUseError", "MastersService", "StoredTare"]

log = logging.getLogger(__name__)

# Constrained rather than bound, so mypy knows the concrete class at each
# call site and checks `record.active`, `record.name` and the rest against
# the real columns instead of treating them as Any.
_Master = TypeVar("_Master", Vehicle, Party, Product, Material, Container, Location)
_Rated = TypeVar("_Rated", Product, Material)


class MasterInUseError(Exception):
    """A master could not be deleted because tickets reference it."""


@dataclass(frozen=True, slots=True)
class StoredTare:
    """A vehicle's tare and its provenance -- BR-403.

    The capture date travels with the value because a tare without it cannot
    be judged stale, and FR-905 refuses to offer an expired one.
    """

    kilograms: int
    captured_at: datetime
    valid_until: date

    def is_valid_on(self, day: date) -> bool:
        return day <= self.valid_until


class _Clock(Protocol):
    def __call__(self) -> datetime: ...


@dataclass
class MastersService:
    """Create, edit, deactivate and re-tare."""

    db: DbSession
    audit: AuditTrail
    clock: _Clock
    #: FR-906. Applied when a tare is captured; 90 days by default.
    tare_validity_days: int = 90

    # ------------------------------------------------------------ listing

    def vehicles(self, *, include_inactive: bool = True) -> list[Vehicle]:
        return self._listing(Vehicle, Vehicle.number, include_inactive)

    def parties(self, *, include_inactive: bool = True) -> list[Party]:
        return self._listing(Party, Party.name, include_inactive)

    def products(self, *, include_inactive: bool = True) -> list[Product]:
        return self._listing(Product, Product.name, include_inactive)

    def materials(self, *, include_inactive: bool = True) -> list[Material]:
        return self._listing(Material, Material.name, include_inactive)

    def containers(self, *, include_inactive: bool = True) -> list[Container]:
        return self._listing(Container, Container.code, include_inactive)

    def locations(self, *, include_inactive: bool = True) -> list[Location]:
        return self._listing(Location, Location.name, include_inactive)

    def _listing(
        self, model: type[_Master], order_by: object, include_inactive: bool
    ) -> list[_Master]:
        statement = select(model).order_by(order_by)  # type: ignore[arg-type]
        if not include_inactive:
            statement = statement.where(model.active.is_(True))
        return list(self.db.scalars(statement))

    # ------------------------------------------------------- deactivating

    def set_active(
        self, session: Session, model: type[_Master], master_id: int, *, active: bool
    ) -> None:
        """FR-901. Switching a master off stops it being offered.

        It stays on every ticket that already names it, which is the whole
        point: a party deactivated this year must still appear on last
        year's tickets and in last year's totals.
        """
        session.require(Capability.EDIT_MASTERS)
        record = self.db.get(model, master_id)
        if record is None:
            raise LookupError(f"{model.__name__} {master_id} no longer exists")
        if record.active == active:
            return

        record.active = active
        self.audit.record(
            session,
            AuditEvent.MASTER_DEACTIVATED if not active else AuditEvent.MASTER_EDITED,
            f"{'Deactivated' if not active else 'Reactivated'} "
            f"{model.__name__.lower()} {_label(record)}",
            entity_type=model.__name__.lower(),
            entity_id=str(master_id),
            old_value={"active": not active},
            new_value={"active": active},
        )

    def delete(self, session: Session, model: type[_Master], master_id: int) -> None:
        """Remove a master -- only if no ticket references it (FR-901).

        Offered because a genuine typo created five seconds ago should not
        have to live forever as a deactivated row cluttering the list. The
        moment a ticket names it, that stops being true.
        """
        session.require(Capability.EDIT_MASTERS)
        record = self.db.get(model, master_id)
        if record is None:
            return
        uses = self._ticket_uses(model, master_id)
        if uses:
            raise MasterInUseError(
                f"{_label(record)} is named on {uses} ticket(s) and cannot be deleted. "
                "Deactivate it instead -- it will stop being offered and stay on "
                "the tickets that already use it."
            )

        self.audit.record(
            session,
            AuditEvent.MASTER_DEACTIVATED,
            f"Deleted unused {model.__name__.lower()} {_label(record)}",
            entity_type=model.__name__.lower(),
            entity_id=str(master_id),
            old_value={"name": _label(record)},
        )
        self.db.delete(record)

    def _ticket_uses(self, model: type[_Master], master_id: int) -> int:
        """How many tickets name this master.

        Keyed by class name rather than by the class, because a dict keyed
        on `type` defeats the TypeVar and puts us back to `Any`.
        """
        condition: ColumnElement[bool]
        if model is Location:
            # Referenced twice -- a yard can be both the loading and the
            # unloading location, so both columns count.
            condition = (Ticket.load_location_id == master_id) | (
                Ticket.unload_location_id == master_id
            )
        else:
            columns = {
                "Vehicle": Ticket.vehicle_id,
                "Party": Ticket.party_id,
                "Product": Ticket.product_id,
                "Material": Ticket.material_id,
                "Container": Ticket.container_id,
            }
            column = columns.get(model.__name__)
            if column is None:  # pragma: no cover - every master is listed above
                return 0
            condition = column == master_id
        return int(self.db.scalar(select(func.count()).select_from(Ticket).where(condition)) or 0)

    # --------------------------------------------------------- stored tare

    def stored_tare(self, vehicle: Vehicle) -> StoredTare | None:
        """The vehicle's tare, if it has one with its provenance."""
        if (
            vehicle.stored_tare_kg is None
            or vehicle.tare_captured_at is None
            or vehicle.tare_valid_until is None
        ):
            return None
        return StoredTare(
            kilograms=vehicle.stored_tare_kg,
            captured_at=vehicle.tare_captured_at,
            valid_until=vehicle.tare_valid_until,  # type: ignore[arg-type]
        )

    def offer_stored_tare(self, vehicle: Vehicle, *, on: date) -> StoredTare | None:
        """FR-905: an expired tare is **not** offered.

        Returning it with a warning would leave the decision to whoever is
        in a hurry, and the whole point of a validity date is that a tare
        goes stale without anybody noticing.
        """
        tare = self.stored_tare(vehicle)
        if tare is None or not tare.is_valid_on(on):
            return None
        return tare

    def set_stored_tare(
        self,
        session: Session,
        vehicle: Vehicle,
        *,
        kilograms: int,
        validity_days: int | None = None,
    ) -> StoredTare:
        """FR-904: Supervisor authority, audited, old and new values recorded.

        A stored tare decides what the customer is charged. One set 500 kg
        too high bills every load of that vehicle 500 kg light, silently,
        until somebody compares it against a two-visit weighment.
        """
        session.require(Capability.SET_STORED_TARE)
        if kilograms <= 0:
            raise ValueError(f"A stored tare must be greater than zero, got {kilograms}")

        now = self.clock()
        days = validity_days if validity_days is not None else self.tare_validity_days
        previous = self.stored_tare(vehicle)

        vehicle.stored_tare_kg = kilograms
        vehicle.tare_captured_at = now
        vehicle.tare_valid_until = (now + timedelta(days=days)).date()  # type: ignore[assignment]

        self.audit.record_change(
            session,
            AuditEvent.STORED_TARE_CHANGED,
            entity_type="vehicle",
            entity_id=vehicle.number,
            field="stored_tare_kg",
            before=previous.kilograms if previous else None,
            after=kilograms,
        )
        return StoredTare(
            kilograms=kilograms,
            captured_at=now,
            valid_until=vehicle.tare_valid_until,  # type: ignore[arg-type]
        )

    def clear_stored_tare(self, session: Session, vehicle: Vehicle) -> None:
        """Remove a tare that is wrong, so mode B stops offering it."""
        session.require(Capability.SET_STORED_TARE)
        previous = self.stored_tare(vehicle)
        if previous is None:
            return
        vehicle.stored_tare_kg = None
        vehicle.tare_captured_at = None
        vehicle.tare_valid_until = None
        self.audit.record_change(
            session,
            AuditEvent.STORED_TARE_CHANGED,
            entity_type="vehicle",
            entity_id=vehicle.number,
            field="stored_tare_kg",
            before=previous.kilograms,
            after=None,
        )

    # --------------------------------------------------------- editing

    def rename(self, session: Session, model: type[_Master], master_id: int, name: str) -> None:
        """Correct a master's name -- FR-901.

        Every ticket that references it follows, because tickets hold the
        foreign key rather than a copy of the text. That is the point of
        FR-900 making these first-class.
        """
        session.require(Capability.EDIT_MASTERS)
        record = self.db.get(model, master_id)
        if record is None:
            raise LookupError(f"{model.__name__} {master_id} no longer exists")
        new_name = name.strip()
        if not new_name:
            raise ValueError("A name is required")

        attribute = "number" if model is Vehicle else "name" if hasattr(record, "name") else "code"
        before = getattr(record, attribute)
        if before == new_name:
            return
        setattr(record, attribute, new_name)
        self.audit.record_change(
            session,
            AuditEvent.MASTER_EDITED,
            entity_type=model.__name__.lower(),
            entity_id=str(master_id),
            field=attribute,
            before=before,
            after=new_name,
        )

    def set_default_rate(
        self, session: Session, model: type[_Rated], master_id: int, rate: Decimal | None
    ) -> None:
        """FR-908: product and material may carry a default rate per tonne."""
        session.require(Capability.EDIT_MASTERS)
        record = self.db.get(model, master_id)
        if record is None:
            raise LookupError(f"{model.__name__} {master_id} no longer exists")
        before = record.default_rate_per_tonne
        if before == rate:
            return
        record.default_rate_per_tonne = rate
        self.audit.record_change(
            session,
            AuditEvent.MASTER_EDITED,
            entity_type=model.__name__.lower(),
            entity_id=str(master_id),
            field="default_rate_per_tonne",
            before=before,
            after=rate,
        )


def _label(record: object) -> str:
    """How a master is named in a message and in the audit log."""
    for attribute in ("number", "name", "code"):
        value = getattr(record, attribute, None)
        if value:
            return str(value)
    return "(unnamed)"
