"""Adding master data -- FR-901's create path, and defect D32.

The product shipped with no way to add a party, a product or a material.
Auto-creation from the weighment screen is off by default for those three
(FR-902, so a mistyped name cannot become a permanent row) and the Masters
screen had Rename, Deactivate and Delete but no Add -- so a site could not
take on a new customer at all. FR-901 says "create, edit and deactivate" and
only two of the three existed.

The test that would have caught it is :class:`TestEveryMasterCanBeAdded`:
not "does create work" but "is there a way in for every master there is a
tab for". That is the same shape of miss as D31 -- every piece present and
nothing joining them -- so it is asserted as a join, over the list of
masters the screen actually offers.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.masters_repository import MastersRepository
from technowb.adapters.db.models import (
    AuditLog,
    Container,
    Location,
    Material,
    Party,
    Product,
    User,
    Vehicle,
)
from technowb.adapters.db.repositories import SqlAuditSink
from technowb.core.permissions import NotPermittedError, Role
from technowb.services.audit import AuditEvent, AuditTrail
from technowb.services.auth import Session, hash_password
from technowb.services.masters_service import MastersService, NewMaster

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
NOW = datetime(2026, 6, 1, 9, 0)


@pytest.fixture
def db(tmp_path: Path) -> Iterator[DbSession]:
    database_path = tmp_path / "masters.db"
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path}")
    command.upgrade(config, "head")
    engine = create_database_engine(database_path)
    session = create_session_factory(engine)()
    try:
        yield session
    finally:
        session.close()
        engine.dispose()


def _user(db: DbSession, username: str, role: Role) -> Session:
    user = User(
        username=username,
        full_name=username.title(),
        role=role.value,
        password_hash=hash_password("a-password-1"),
        active=True,
        must_change_password=False,
        failed_attempts=0,
        created_at=NOW,
    )
    db.add(user)
    db.flush()
    return Session(
        username=user.username,
        full_name=user.full_name,
        role=role,
        signed_in_at=NOW,
        user_id=user.id,
    )


@pytest.fixture
def supervisor(db: DbSession) -> Session:
    return _user(db, "meena", Role.SUPERVISOR)


@pytest.fixture
def operator(db: DbSession) -> Session:
    return _user(db, "ravi", Role.OPERATOR)


@pytest.fixture
def service(db: DbSession) -> MastersService:
    return MastersService(
        db=db,
        audit=AuditTrail(sink=SqlAuditSink(db), clock=lambda: NOW),
        clock=lambda: NOW,
    )


#: Every master the Masters screen has a tab for, and the primary value each
#: one is identified by. The reachability test walks this.
MASTERS = (
    (Vehicle, "TN 38 AB 1234"),
    (Party, "Sri Venkateswara Traders"),
    (Product, "M Sand"),
    (Material, "River Sand"),
    (Container, "CONT-01"),
    (Location, "North Yard"),
)


class TestEveryMasterCanBeAdded:
    """The join. D32 was six masters and four ways in."""

    @pytest.mark.parametrize(
        ("model", "value"),
        MASTERS,
        ids=[model.__name__.lower() for model, _ in MASTERS],
    )
    def test_each_master_the_screen_offers_can_be_created(
        self, service: MastersService, supervisor: Session, db: DbSession, model: type, value: str
    ) -> None:
        record = service.create(supervisor, model, NewMaster(name=value))

        assert record.id is not None
        assert db.get(model, record.id) is not None

    def test_the_tabs_and_the_creatable_masters_are_the_same_set(self) -> None:
        """Guards the next tab somebody adds without a create path."""
        from technowb.ui.masters_dialog import _TABS

        assert {tab.model for tab in _TABS} == {model for model, _ in MASTERS}


class TestWhatCreateWrites:
    def test_a_party_is_findable_by_the_name_the_weighment_screen_will_type(
        self, service: MastersService, supervisor: Session, db: DbSession
    ) -> None:
        """The point of FR-900. A party added here and a party typed on the
        cabin screen must be one row, or the ledger splits in two."""
        service.create(supervisor, Party, NewMaster(name="Sri Venkateswara Traders"))

        found = MastersRepository(db=db).find_party("  sri   venkateswara   traders  ")

        assert found is not None
        assert found.name == "Sri Venkateswara Traders"

    def test_a_vehicle_is_stored_uppercased_and_matched_without_separators(
        self, service: MastersService, supervisor: Session, db: DbSession
    ) -> None:
        service.create(supervisor, Vehicle, NewMaster(name="tn 38 ab 1234"))

        assert MastersRepository(db=db).find_vehicle("TN38AB1234") is not None

    def test_a_blank_code_is_derived(self, service: MastersService, supervisor: Session) -> None:
        record = service.create(supervisor, Material, NewMaster(name="River Sand"))

        assert record.code == "RIVERSAND"

    def test_a_given_code_is_kept(self, service: MastersService, supervisor: Session) -> None:
        record = service.create(supervisor, Material, NewMaster(name="River Sand", code="rs-1"))

        assert record.code == "RS-1"

    def test_two_names_that_derive_the_same_code_both_fit(
        self, service: MastersService, supervisor: Session
    ) -> None:
        """The unique column would otherwise fail the second insert."""
        first = service.create(supervisor, Party, NewMaster(name="Sri Venkateswara Traders"))
        second = service.create(supervisor, Party, NewMaster(name="Sri Venkateswara Transport"))

        assert first.code != second.code

    def test_a_product_carries_its_empty_movement_flag(
        self, service: MastersService, supervisor: Session
    ) -> None:
        """FR-909, which replaced the predecessor's match on the literal
        product name 'EMPTY' (defect D2)."""
        record = service.create(
            supervisor, Product, NewMaster(name="Empty Return", is_empty_movement=True)
        )

        assert record.is_empty_movement is True

    def test_a_rate_is_stored(self, service: MastersService, supervisor: Session) -> None:
        record = service.create(
            supervisor,
            Product,
            NewMaster(name="M Sand", default_rate_per_tonne=Decimal("450.00")),
        )

        assert record.default_rate_per_tonne == Decimal("450.00")

    def test_a_location_takes_its_kind(self, service: MastersService, supervisor: Session) -> None:
        record = service.create(
            supervisor, Location, NewMaster(name="North Yard", kind="UNLOADING")
        )

        assert record.kind == "UNLOADING"

    def test_the_same_location_may_exist_for_both_kinds(
        self, service: MastersService, supervisor: Session
    ) -> None:
        """FR-908's whole reason for one table with a discriminator: a site
        that loads and unloads at the same yard."""
        service.create(supervisor, Location, NewMaster(name="North Yard", kind="LOADING"))
        service.create(supervisor, Location, NewMaster(name="North Yard", kind="UNLOADING"))

    def test_it_is_audited_with_what_was_created(
        self, service: MastersService, supervisor: Session, db: DbSession
    ) -> None:
        service.create(supervisor, Party, NewMaster(name="Sri Venkateswara Traders"))

        entry = db.scalars(
            select(AuditLog).where(AuditLog.event_type == AuditEvent.MASTER_CREATED.value)
        ).one()
        assert entry.user_name == "Meena"
        assert "Sri Venkateswara Traders" in entry.description
        assert entry.entity_type == "party"


class TestWhatCreateRefuses:
    def test_an_operator_may_not(self, service: MastersService, operator: Session) -> None:
        """FR-302. A master list an Operator can extend is a master list
        that fills with typos."""
        with pytest.raises(NotPermittedError):
            service.create(operator, Party, NewMaster(name="Sri Venkateswara Traders"))

    def test_a_blank_name(self, service: MastersService, supervisor: Session) -> None:
        with pytest.raises(ValueError, match="name is required"):
            service.create(supervisor, Party, NewMaster(name="   "))

    def test_a_vehicle_number_with_no_letters_or_digits(
        self, service: MastersService, supervisor: Session
    ) -> None:
        with pytest.raises(ValueError, match="letters or digits"):
            service.create(supervisor, Vehicle, NewMaster(name="-- --"))

    @pytest.mark.parametrize(
        ("model", "value", "again"),
        [
            (Vehicle, "TN 38 AB 1234", "tn-38-ab-1234"),
            (Party, "Sri Venkateswara Traders", "  sri venkateswara traders "),
            (Product, "M Sand", "m sand"),
            (Material, "River Sand", "river sand"),
            (Container, "CONT-01", "cont-01"),
        ],
        ids=["vehicle", "party", "product", "material", "container"],
    )
    def test_a_duplicate_under_the_normalisation_the_cabin_screen_uses(
        self,
        service: MastersService,
        supervisor: Session,
        model: type,
        value: str,
        again: str,
    ) -> None:
        """Rejected as a message, not as an IntegrityError at flush time --
        which would abort the transaction and read as the application
        breaking to whoever typed the name."""
        service.create(supervisor, model, NewMaster(name=value))

        with pytest.raises(ValueError, match="already"):
            service.create(supervisor, model, NewMaster(name=again))

    def test_a_duplicate_location_of_the_same_kind(
        self, service: MastersService, supervisor: Session
    ) -> None:
        service.create(supervisor, Location, NewMaster(name="North Yard", kind="LOADING"))

        with pytest.raises(ValueError, match="already"):
            service.create(supervisor, Location, NewMaster(name="north yard", kind="LOADING"))

    def test_a_code_another_record_already_uses(
        self, service: MastersService, supervisor: Session
    ) -> None:
        service.create(supervisor, Material, NewMaster(name="River Sand", code="RS1"))

        with pytest.raises(ValueError, match="code"):
            service.create(supervisor, Material, NewMaster(name="Red Soil", code="rs1"))

    def test_credit_terms_without_a_limit(
        self, service: MastersService, supervisor: Session
    ) -> None:
        """FR-1009, and a CHECK constraint behind it. Caught here so the
        operator is told, rather than at flush time where they are not."""
        with pytest.raises(ValueError, match="credit limit"):
            service.create(
                supervisor,
                Party,
                NewMaster(name="Sri Venkateswara Traders", payment_terms="CREDIT"),
            )

    def test_credit_terms_with_a_limit_are_accepted(
        self, service: MastersService, supervisor: Session
    ) -> None:
        record = service.create(
            supervisor,
            Party,
            NewMaster(
                name="Sri Venkateswara Traders",
                payment_terms="CREDIT",
                credit_limit=Decimal("50000.00"),
            ),
        )

        assert record.payment_terms == "CREDIT"
        assert record.credit_limit == Decimal("50000.00")

    def test_a_limit_given_on_cash_terms_is_dropped(
        self, service: MastersService, supervisor: Session
    ) -> None:
        """The CHECK constraint permits it, but a limit on cash terms is a
        number nothing reads -- and one somebody would later rely on."""
        record = service.create(
            supervisor,
            Party,
            NewMaster(name="Cash Buyer", payment_terms="CASH", credit_limit=Decimal("500.00")),
        )

        assert record.credit_limit is None

    def test_nonsense_payment_terms(self, service: MastersService, supervisor: Session) -> None:
        with pytest.raises(ValueError, match="CASH or CREDIT"):
            service.create(supervisor, Party, NewMaster(name="Somebody", payment_terms="MAYBE"))

    def test_a_nonsense_location_kind(self, service: MastersService, supervisor: Session) -> None:
        with pytest.raises(ValueError, match="LOADING or UNLOADING"):
            service.create(supervisor, Location, NewMaster(name="North Yard", kind="SIDEWAYS"))

    def test_a_model_that_is_not_a_master(
        self, service: MastersService, supervisor: Session
    ) -> None:
        with pytest.raises(ValueError, match="not a master"):
            service.create(supervisor, User, NewMaster(name="somebody"))
