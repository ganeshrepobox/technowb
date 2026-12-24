"""Ticket numbering and master resolution against a real database.

The centrepiece is defect D27. The predecessor read its next ticket number
from a JSON file and, if that read failed for any reason, **fell back to 1** --
which on an established site is a duplicate of the very first ticket, saved
without complaint because nothing enforced uniqueness (D26). Allocation here
has no fallback value, because every possible fallback is wrong.

The second concern is master resolution. An operator with a truck waiting
types the same vehicle three ways across three days; if the store treats
those as three vehicles, the vehicle summary is wrong and the stored tare is
never found.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.orm import Session as DbSession

from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.masters_repository import (
    MasterNotFoundError,
    MastersRepository,
    normalise_name,
    normalise_vehicle_number,
)
from technowb.adapters.db.models import Location, Party, Ticket, TicketSequence, User, Vehicle
from technowb.adapters.db.ticket_repository import AllocationError, TicketRepository
from technowb.core.numbering import TicketNumberFormat
from technowb.core.types import PaymentMode, TicketStatus, TicketType
from technowb.services.auth import hash_password

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
NOW = datetime(2026, 6, 1, 9, 0)
FORMAT = TicketNumberFormat(site_prefix="TSW")


@pytest.fixture
def db(tmp_path: Path) -> Iterator[DbSession]:
    database_path = tmp_path / "tickets.db"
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


def _operator(db: DbSession) -> User:
    """The one operator these fixtures use. Reused rather than recreated:
    `users.username` is unique, so a second call would fail the insert."""
    existing = db.scalars(select(User).where(User.username == "ravi")).first()
    if existing is not None:
        return existing
    user = User(
        username="ravi",
        full_name="Ravi Kumar",
        role="OPERATOR",
        password_hash=hash_password("operator-pass-1"),
        active=True,
        must_change_password=False,
        failed_attempts=0,
        created_at=NOW,
    )
    db.add(user)
    db.flush()
    return user


def _ticket(db: DbSession, number: str, *, status: str = TicketStatus.COMPLETED.value) -> Ticket:
    vehicle = MastersRepository(db).resolve_vehicle("TN38AB1234", allow_create=True)
    ticket = Ticket(
        ticket_number=number,
        ticket_type=TicketType.TWO_VISIT.value,
        status=status,
        vehicle_id=vehicle.id,
        weighment_charge=Decimal("150.00"),
        total_payable=Decimal("150.00"),
        payment_mode=PaymentMode.CASH.value,
        operator_id=_operator(db).id,
        created_at=NOW,
        updated_at=NOW,
    )
    db.add(ticket)
    db.flush()
    return ticket


# ------------------------------------------------------------ allocation


class TestAllocation:
    def test_the_first_number_is_one(self, db: DbSession) -> None:
        number = TicketRepository(db).allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        assert number == "TSW/26-27/000001"

    def test_numbers_increment(self, db: DbSession) -> None:
        repository = TicketRepository(db)
        issued = [
            repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW) for _ in range(3)
        ]
        assert issued == ["TSW/26-27/000001", "TSW/26-27/000002", "TSW/26-27/000003"]

    def test_each_financial_year_is_its_own_series(self, db: DbSession) -> None:
        """FR-700: the sequence resets to 1 in April."""
        repository = TicketRepository(db)
        repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        repository.allocate_number(FORMAT, on=date(2026, 6, 2), now=NOW)
        next_year = repository.allocate_number(FORMAT, on=date(2027, 4, 1), now=NOW)
        assert next_year == "TSW/27-28/000001"
        # And the old series carries on from where it was.
        assert repository.allocate_number(FORMAT, on=date(2027, 3, 31), now=NOW) == (
            "TSW/26-27/000003"
        )

    def test_the_counter_is_persisted(self, db: DbSession) -> None:
        TicketRepository(db).allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        db.commit()
        row = db.get(TicketSequence, "TSW:2026")
        assert row is not None
        assert row.last_allocated == 1

    def test_a_rolled_back_save_releases_the_number(self, db: DbSession) -> None:
        """The increment is in the caller's transaction (FR-1605).

        A burnt number would be acceptable; what matters is that the rollback
        does not leave the counter ahead of the tickets in a way that later
        reads as corruption.
        """
        repository = TicketRepository(db)
        repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        db.rollback()
        assert repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW) == (
            "TSW/26-27/000001"
        )

    def test_last_allocated_reports_the_high_water_mark(self, db: DbSession) -> None:
        """FR-707: the number audit needs to say what was issued."""
        repository = TicketRepository(db)
        assert repository.last_allocated(FORMAT, on=date(2026, 6, 1)) == 0
        for _ in range(4):
            repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        assert repository.last_allocated(FORMAT, on=date(2026, 6, 1)) == 4

    # ------------------------------------------------------------- D27

    def test_a_sequence_out_of_step_is_refused_not_duplicated(self, db: DbSession) -> None:
        """D27, directly.

        The predecessor's failure mode was a counter that had lost its place
        and reissued a number that already existed. Reproduced here by
        resetting the counter behind the tickets' backs, which is what a
        restore of a stale settings file did.
        """
        repository = TicketRepository(db)
        number = repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        _ticket(db, number)
        db.commit()

        row = db.get(TicketSequence, "TSW:2026")
        assert row is not None
        row.last_allocated = 0  # the counter forgets; the ticket does not
        db.flush()

        with pytest.raises(AllocationError, match="out of step"):
            repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)

    def test_the_refusal_never_silently_becomes_one(self, db: DbSession) -> None:
        """The specific thing that must not happen.

        A fallback of 1 is the predecessor's behaviour; here the save fails
        and the operator is told, because a duplicate ticket number is a
        legal document that refers to two different loads.
        """
        repository = TicketRepository(db)
        for _ in range(5):
            repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        _ticket(db, "TSW/26-27/000001")
        db.commit()

        row = db.get(TicketSequence, "TSW:2026")
        assert row is not None
        row.last_allocated = 0
        db.flush()

        with pytest.raises(AllocationError):
            repository.allocate_number(FORMAT, on=date(2026, 6, 1), now=NOW)
        assert (
            db.scalars(select(Ticket).where(Ticket.ticket_number == "TSW/26-27/000001")).all() != []
        ), "the original ticket must still be there, unharmed"

    def test_the_database_refuses_a_duplicate_number_as_well(self, db: DbSession) -> None:
        """FR-704: belt and braces. The repository checks; the UNIQUE
        constraint is what holds when a second code path is written."""
        from sqlalchemy.exc import IntegrityError

        _ticket(db, "TSW/26-27/000001")
        db.commit()
        # The helper flushes, so the constraint fires on the insert rather
        # than waiting for the commit -- which is the point: the database
        # refuses it, not the application.
        with pytest.raises(IntegrityError, match="UNIQUE"):
            _ticket(db, "TSW/26-27/000001")
        db.rollback()


# ---------------------------------------------------------------- lookup


class TestLookup:
    def test_find_by_number(self, db: DbSession) -> None:
        _ticket(db, "TSW/26-27/000007")
        found = TicketRepository(db).find_by_number("TSW/26-27/000007")
        assert found is not None
        assert found.status == TicketStatus.COMPLETED.value

    def test_an_unknown_number_is_none(self, db: DbSession) -> None:
        assert TicketRepository(db).find_by_number("TSW/26-27/999999") is None

    def test_the_legacy_number_is_searchable(self, db: DbSession) -> None:
        """FR-708: an old slip in a customer's file must still be findable."""
        ticket = _ticket(db, "TSW/26-27/000007")
        ticket.legacy_ticket_number = "1041"
        db.flush()
        assert TicketRepository(db).find_by_legacy_number("1041") is not None

    def test_the_open_ticket_for_a_vehicle_is_found(self, db: DbSession) -> None:
        """BR-400: a vehicle with an open ticket completes it rather than
        starting another."""
        pending = _ticket(db, "TSW/26-27/000001", status=TicketStatus.PENDING.value)
        found = TicketRepository(db).open_for_vehicle(pending.vehicle_id)
        assert found is not None
        assert found.ticket_number == "TSW/26-27/000001"

    def test_a_completed_ticket_is_not_an_open_one(self, db: DbSession) -> None:
        done = _ticket(db, "TSW/26-27/000001", status=TicketStatus.COMPLETED.value)
        assert TicketRepository(db).open_for_vehicle(done.vehicle_id) is None

    def test_pending_lists_oldest_first(self, db: DbSession) -> None:
        """FR-1116's ageing report reads this, and a truck that has been on
        site since yesterday is the one the owner needs to see first."""
        first = _ticket(db, "TSW/26-27/000001", status=TicketStatus.PENDING.value)
        first.created_at = datetime(2026, 6, 1, 7, 0)
        second = _ticket(db, "TSW/26-27/000002", status=TicketStatus.PENDING.value)
        second.created_at = datetime(2026, 6, 1, 11, 0)
        db.flush()
        assert [t.ticket_number for t in TicketRepository(db).pending()] == [
            "TSW/26-27/000001",
            "TSW/26-27/000002",
        ]

    def test_reprints_are_counted(self, db: DbSession) -> None:
        """FR-811/813: the watermark needs the count, and the reprint limit
        needs it without a second query on the print path."""
        ticket = _ticket(db, "TSW/26-27/000001")
        repository = TicketRepository(db)
        assert repository.record_reprint(ticket, now=NOW) == 1
        assert repository.record_reprint(ticket, now=NOW) == 2
        assert ticket.reprint_count == 2


# --------------------------------------------------------------- masters


class TestVehicleResolution:
    @pytest.mark.parametrize(
        "typed",
        ["TN38AB1234", "tn38ab1234", "TN 38 AB 1234", "TN-38-AB-1234", "  tn 38 ab 1234  "],
    )
    def test_one_vehicle_however_it_is_typed(self, db: DbSession, typed: str) -> None:
        """The predecessor matched the raw string, so a stored tare saved
        against one spelling was invisible to the next -- and the operator,
        seeing no tare, weighed the truck twice."""
        repository = MastersRepository(db)
        created = repository.resolve_vehicle("TN38AB1234", allow_create=True)
        db.flush()
        assert repository.resolve_vehicle(typed, allow_create=False).id == created.id

    def test_resolving_creates_only_once(self, db: DbSession) -> None:
        repository = MastersRepository(db)
        repository.resolve_vehicle("TN38AB1234", allow_create=True)
        repository.resolve_vehicle("tn 38 ab 1234", allow_create=True)
        db.flush()
        assert len(db.scalars(select(Vehicle)).all()) == 1

    def test_the_display_form_is_kept(self, db: DbSession) -> None:
        """Normalisation is for matching; the slip shows what was typed."""
        vehicle = MastersRepository(db).resolve_vehicle("tn 38 ab 1234", allow_create=True)
        assert vehicle.number == "TN 38 AB 1234"

    def test_an_unknown_vehicle_is_refused_when_policy_says_so(self, db: DbSession) -> None:
        """FR-907: a site that wants its vehicle list controlled gets an
        error the operator can act on, not a row nobody meant to create."""
        with pytest.raises(MasterNotFoundError, match="not in the vehicle list"):
            MastersRepository(db).resolve_vehicle("TN38AB1234", allow_create=False)

    def test_a_blank_vehicle_is_always_refused(self, db: DbSession) -> None:
        with pytest.raises(MasterNotFoundError, match="required"):
            MastersRepository(db).resolve_vehicle("   ", allow_create=True)


class TestNamedMasters:
    def test_a_party_is_matched_case_insensitively(self, db: DbSession) -> None:
        repository = MastersRepository(db)
        created = repository.resolve_party("Sri Venkateswara Traders", allow_create=True)
        db.flush()
        assert created is not None
        found = repository.resolve_party("  sri   venkateswara   traders ", allow_create=False)
        assert found is not None and found.id == created.id

    def test_punctuation_is_not_ignored(self, db: DbSession) -> None:
        """`A.B. Traders` and `AB Traders` are plausibly two businesses, and
        silently merging two customers' ledgers is worse than two rows a
        Supervisor can merge deliberately."""
        repository = MastersRepository(db)
        repository.resolve_party("A.B. Traders", allow_create=True)
        repository.resolve_party("AB Traders", allow_create=True)
        db.flush()
        assert len(db.scalars(select(Party)).all()) == 2

    def test_a_blank_optional_master_is_not_an_error(self, db: DbSession) -> None:
        """Mandatory-field policy is FR-600's, decided before the save gets
        here; a repository enforcing it too would enforce it differently."""
        assert MastersRepository(db).resolve_party("", allow_create=False) is None

    def test_an_unknown_party_is_refused_when_policy_says_so(self, db: DbSession) -> None:
        with pytest.raises(MasterNotFoundError, match="not in the party list"):
            MastersRepository(db).resolve_party("Nobody Ltd", allow_create=False)

    def test_colliding_derived_codes_get_distinct_ones(self, db: DbSession) -> None:
        """Both of these collapse to the same 28 characters, and the column
        is unique -- an unchecked derivation turns the second auto-create
        into an IntegrityError in the middle of a weighment."""
        repository = MastersRepository(db)
        first = repository.resolve_party("Sri Venkateswara Traders Private", allow_create=True)
        second = repository.resolve_party("Sri Venkateswara Traders Public", allow_create=True)
        db.commit()
        assert first is not None and second is not None
        assert first.code != second.code


class TestLocations:
    def test_loading_and_unloading_are_separate(self, db: DbSession) -> None:
        """FR-908: one table with a discriminator. The predecessor kept two
        parallel lists, so a yard used for both had to be typed into each."""
        repository = MastersRepository(db)
        loading = repository.resolve_location("Korattur Yard", kind="LOADING", allow_create=True)
        unloading = repository.resolve_location(
            "Korattur Yard", kind="UNLOADING", allow_create=True
        )
        db.commit()
        assert loading is not None and unloading is not None
        assert loading.id != unloading.id
        assert len(db.scalars(select(Location)).all()) == 2

    def test_the_same_location_resolves_once_per_kind(self, db: DbSession) -> None:
        repository = MastersRepository(db)
        first = repository.resolve_location("Korattur Yard", kind="LOADING", allow_create=True)
        db.flush()
        again = repository.resolve_location("korattur yard", kind="LOADING", allow_create=False)
        assert first is not None and again is not None
        assert first.id == again.id


class TestNormalisation:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("TN 38 AB 1234", "TN38AB1234"),
            ("tn-38-ab-1234", "TN38AB1234"),
            ("TN.38.AB.1234", "TN38AB1234"),
            ("", ""),
        ],
    )
    def test_vehicle_normalisation(self, raw: str, expected: str) -> None:
        assert normalise_vehicle_number(raw) == expected

    def test_name_normalisation_collapses_whitespace(self) -> None:
        assert normalise_name("  Sri   Venkateswara  Traders ") == "sri venkateswara traders"

    def test_name_normalisation_keeps_punctuation(self) -> None:
        assert normalise_name("A.B. Traders") == "a.b. traders"
