"""Master data -- vehicles, parties, products, materials, containers, locations.

FR-900 makes each of these a first-class entity rather than the predecessor's
bare string on the ticket. That is what makes a party summary (FR-1113), a
credit ledger (FR-1012) and a stored tare (BR-402) possible at all: you cannot
total by party when the party is a typo-prone free-text field, and the
predecessor's reports grouped by exact string equality for exactly that reason.

**Lookup is by normalised name, storage keeps what was typed.** An operator
with a truck waiting types `tn38ab1234`, `TN 38 AB 1234` and `TN38AB1234` on
three different days; those are one vehicle, and a store that disagrees
produces three rows in the vehicle summary and a stored tare that is never
found. The display form is whatever the master was created with, so a party's
name still appears on the slip the way the owner wrote it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import TypeVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.models import (
    Container,
    Location,
    Material,
    Party,
    Product,
    Vehicle,
)

__all__ = [
    "MasterNotFoundError",
    "MastersRepository",
    "normalise_name",
    "normalise_vehicle_number",
]

# Everything that is not a letter or a digit. Vehicle numbers are written
# with spaces, hyphens and occasionally dots, all of which are presentation.
_NON_ALNUM = re.compile(r"[^A-Za-z0-9]+")
_WHITESPACE = re.compile(r"\s+")

# Constrained rather than bound: mypy then knows the concrete class at each
# call site, so `model.name` and `model.code` are checked against the real
# columns instead of being `Any`.
_Named = TypeVar("_Named", Party, Product, Material)
_Coded = TypeVar("_Coded", Party, Product, Material, Location)


class MasterNotFoundError(LookupError):
    """A master was required and neither found nor permitted to be created."""


def normalise_vehicle_number(number: str) -> str:
    """The form a vehicle is matched on.

    Uppercased with every separator removed, so `TN 38 AB 1234`,
    `tn-38-ab-1234` and `TN38AB1234` are one vehicle. The predecessor matched
    on the raw string, so a stored tare saved against one spelling was
    invisible to the next -- and the operator, seeing no tare, weighed the
    truck twice.
    """
    return _NON_ALNUM.sub("", number).upper()


def normalise_name(name: str) -> str:
    """The form a named master is matched on.

    Case-folded with runs of whitespace collapsed. Deliberately *not*
    stripped of punctuation: `A.B. Traders` and `AB Traders` are plausibly
    two businesses, and silently merging two customers' ledgers is far worse
    than having two rows a Supervisor can merge deliberately.
    """
    return _WHITESPACE.sub(" ", name).strip().casefold()


@dataclass(frozen=True, slots=True)
class MastersRepository:
    """Find-or-create access to the master tables.

    ``allow_create`` is the FR-907 auto-create policy, resolved from settings
    by the caller. A cabin cannot stop to fill in a master form with a truck
    on the deck, but a site that wants its party list controlled must be able
    to say so -- and then an unknown party is an error the operator sees, not
    a new row nobody meant to make.
    """

    db: DbSession

    # ------------------------------------------------------------ vehicles

    def find_vehicle(self, number: str) -> Vehicle | None:
        wanted = normalise_vehicle_number(number)
        if not wanted:
            return None
        # Normalising in SQL rather than in Python so the lookup stays one
        # indexed query as the table grows (NFR-103).
        statement = select(Vehicle).where(
            func.upper(
                func.replace(
                    func.replace(func.replace(Vehicle.number, " ", ""), "-", ""),
                    ".",
                    "",
                )
            )
            == wanted
        )
        return self.db.scalars(statement).first()

    def resolve_vehicle(self, number: str, *, allow_create: bool) -> Vehicle:
        """The vehicle for this number, creating it if policy permits."""
        display = _WHITESPACE.sub(" ", number).strip().upper()
        if not normalise_vehicle_number(display):
            raise MasterNotFoundError("A vehicle number is required")

        existing = self.find_vehicle(display)
        if existing is not None:
            return existing
        if not allow_create:
            raise MasterNotFoundError(
                f"Vehicle {display} is not in the vehicle list, and automatic "
                "creation is switched off. Ask a Supervisor to add it."
            )
        vehicle = Vehicle(number=display, active=True)
        self.db.add(vehicle)
        self.db.flush()
        return vehicle

    # -------------------------------------------------------------- named

    def find_party(self, name: str) -> Party | None:
        return self._find_by_name(Party, name)

    def resolve_party(self, name: str, *, allow_create: bool) -> Party | None:
        return self._resolve_named(Party, name, allow_create=allow_create, label="Party")

    def find_product(self, name: str) -> Product | None:
        return self._find_by_name(Product, name)

    def resolve_product(self, name: str, *, allow_create: bool) -> Product | None:
        return self._resolve_named(Product, name, allow_create=allow_create, label="Product")

    def find_material(self, name: str) -> Material | None:
        return self._find_by_name(Material, name)

    def resolve_material(self, name: str, *, allow_create: bool) -> Material | None:
        return self._resolve_named(Material, name, allow_create=allow_create, label="Material")

    def resolve_container(self, code: str, *, allow_create: bool) -> Container | None:
        if not code.strip():
            return None
        wanted = normalise_name(code)
        statement = select(Container).where(func.lower(Container.code) == wanted)
        existing = self.db.scalars(statement).first()
        if existing is not None:
            return existing
        if not allow_create:
            raise MasterNotFoundError(f"Container {code.strip()} is not in the container list")
        container = Container(code=code.strip().upper(), active=True)
        self.db.add(container)
        self.db.flush()
        return container

    def resolve_location(self, name: str, *, kind: str, allow_create: bool) -> Location | None:
        """FR-908. One table with a ``kind`` discriminator.

        The predecessor kept two parallel string lists, so a site that loads
        and unloads at the same yard had to type it into both.
        """
        if not name.strip():
            return None
        wanted = normalise_name(name)
        statement = select(Location).where(
            func.lower(Location.name) == wanted, Location.kind == kind
        )
        existing = self.db.scalars(statement).first()
        if existing is not None:
            return existing
        if not allow_create:
            raise MasterNotFoundError(f"Location {name.strip()} is not in the location list")
        location = Location(
            code=self._unique_code(Location, name, kind=kind),
            name=name.strip(),
            kind=kind,
            active=True,
        )
        self.db.add(location)
        self.db.flush()
        return location

    # ------------------------------------------------------- stored tare

    def set_stored_tare(
        self,
        vehicle: Vehicle,
        *,
        tare_kg: int,
        captured_at: datetime,
        valid_until: object,
    ) -> None:
        """BR-402, FR-903. The tare and its provenance move together.

        A tare without its capture date cannot be judged stale, and FR-905
        refuses to offer an expired one -- which is why the schema's CHECK
        constraint requires both dates whenever a tare exists.
        """
        if tare_kg <= 0:
            raise ValueError(f"A stored tare must be positive, got {tare_kg}")
        vehicle.stored_tare_kg = tare_kg
        vehicle.tare_captured_at = captured_at
        vehicle.tare_valid_until = valid_until  # type: ignore[assignment]

    # ----------------------------------------------------------- helpers

    def derive_code(self, model: type[_Coded], name: str, *, kind: str | None = None) -> str:
        """A free code derived from ``name`` -- FR-901's create path.

        Public because a master added deliberately from the Masters screen
        must get its code the same way an auto-created one does. Two
        derivations would eventually disagree, and the column is unique, so
        the disagreement would surface as an IntegrityError mid-weighment.
        """
        return self._unique_code(model, name, kind=kind)

    def _unique_code(self, model: type[_Coded], name: str, *, kind: str | None = None) -> str:
        """A derived code that is not already taken.

        Two parties called "Sri Venkateswara Traders" and "Sri Venkateswara
        Transport" both collapse to the same 28 characters, and the column is
        unique -- so an unchecked derivation turns the second auto-create into
        an IntegrityError in the middle of a weighment. A numeric suffix is
        ugly and a Supervisor can rename it; a failed save with a truck on the
        deck is not something the operator can recover from.
        """
        base = _derive_code(name)
        for attempt in range(100):
            candidate = base if attempt == 0 else f"{base[: 28 - len(str(attempt))]}{attempt}"
            statement = select(model).where(model.code == candidate)
            if kind is not None:
                # `locations` is unique on (code, kind), so the same code may
                # legitimately exist for the other kind.
                statement = statement.where(Location.kind == kind)
            if self.db.scalars(statement).first() is None:
                return candidate
        raise MasterNotFoundError(
            f"Could not derive a free code for {name!r}; add the master manually."
        )

    def _find_by_name(self, model: type[_Named], name: str) -> _Named | None:
        wanted = normalise_name(name)
        if not wanted:
            return None
        return self.db.scalars(select(model).where(func.lower(model.name) == wanted)).first()

    def _resolve_named(
        self, model: type[_Named], name: str, *, allow_create: bool, label: str
    ) -> _Named | None:
        """Blank is not an error here -- most of these fields are optional.

        Whether a blank is acceptable is FR-600's mandatory-field policy,
        decided before the save reaches this layer. A repository that also
        enforced it would enforce it differently.
        """
        if not name.strip():
            return None
        existing = self._find_by_name(model, name)
        if existing is not None:
            return existing
        if not allow_create:
            raise MasterNotFoundError(
                f"{label} {name.strip()!r} is not in the {label.lower()} list, and "
                "automatic creation is switched off. Ask a Supervisor to add it."
            )
        record = model(code=self._unique_code(model, name), name=name.strip(), active=True)
        self.db.add(record)
        self.db.flush()
        return record


def _derive_code(name: str) -> str:
    """A short code for an auto-created master.

    The schema requires one and is unique on it, but an operator typing a
    party name mid-weighment has not got one to give. Derived from the name
    and truncated; a Supervisor can set a meaningful code later.
    """
    collapsed = _NON_ALNUM.sub("", name).upper()
    return collapsed[:28] or "MASTER"
