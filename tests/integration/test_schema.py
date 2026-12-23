"""Schema integrity against a real SQLite database.

These are integration tests deliberately: the point is that the DATABASE
enforces these rules, not the application. FR-704 and FR-1209 both say so
explicitly, and a rule living only in Python is one the next code path can
bypass.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError, OperationalError, StatementError
from sqlalchemy.orm import Session

from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.models import (
    AuditLog,
    Base,
    Party,
    Ticket,
    TicketPhoto,
    User,
    Vehicle,
)
from technowb.core.types import PaymentMode, TicketStatus, TicketType

NOW = datetime(2026, 12, 23, 14, 0, 0, tzinfo=UTC).replace(tzinfo=None)


@pytest.fixture
def engine(tmp_path: Path) -> Iterator[Engine]:
    eng = create_database_engine(tmp_path / "test.db")
    Base.metadata.create_all(eng)
    # The append-only triggers live in the migration, not the metadata, so
    # they are created explicitly here. test_migrations.py covers the
    # migration path itself.
    with eng.begin() as conn:
        for action in ("UPDATE", "DELETE"):
            conn.execute(
                text(
                    f"CREATE TRIGGER audit_log_no_{action.lower()} "
                    f"BEFORE {action} ON audit_log BEGIN "
                    "SELECT RAISE(ABORT, 'audit_log is append-only (FR-1209)'); END"
                )
            )
    yield eng
    eng.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    factory = create_session_factory(engine)
    with factory() as s:
        yield s


def make_user(session: Session, username: str = "operator1") -> User:
    """Reuse an existing user rather than colliding on the unique username --
    make_ticket() creates one by default, so a test wanting its own reference
    to the operator would otherwise insert a duplicate."""
    existing = session.query(User).filter_by(username=username).one_or_none()
    if existing is not None:
        return existing

    user = User(
        username=username,
        full_name="R Kumar",
        role="OPERATOR",
        password_hash="$argon2id$dummy",
        created_at=NOW,
    )
    session.add(user)
    session.flush()
    return user


def make_vehicle(session: Session, **kwargs: object) -> Vehicle:
    vehicle = Vehicle(number=kwargs.pop("number", "TN01AB1234"), **kwargs)  # type: ignore[arg-type]
    session.add(vehicle)
    session.flush()
    return vehicle


def make_ticket(session: Session, **overrides: object) -> Ticket:
    defaults: dict[str, object] = {
        "ticket_number": "TSW/26-27/000001",
        "ticket_type": TicketType.TWO_VISIT.value,
        "status": TicketStatus.COMPLETED.value,
        "vehicle_id": make_vehicle(session).id,
        "first_weight_kg": 10_000,
        "second_weight_kg": 25_400,
        "net_weight_kg": 15_400,
        "weighment_charge": Decimal("200.00"),
        "total_payable": Decimal("236.00"),
        "payment_mode": PaymentMode.CASH.value,
        "operator_id": make_user(session).id,
        "created_at": NOW,
        "updated_at": NOW,
    }
    defaults.update(overrides)
    ticket = Ticket(**defaults)  # type: ignore[arg-type]
    session.add(ticket)
    session.flush()
    return ticket


class TestPragmas:
    def test_foreign_keys_are_enforced(self, engine: Engine) -> None:
        """FR-1601. SQLite parses REFERENCES then IGNORES it unless this
        pragma is set per connection -- so without it the clauses are
        decorative and a ticket could reference a deleted party."""
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1

    def test_journal_mode_is_wal(self, engine: Engine) -> None:
        """NFR-202: better behaviour than the rollback journal on a power cut."""
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar() == "wal"


class TestReferentialIntegrity:
    def test_a_ticket_cannot_reference_a_missing_vehicle(self, session: Session) -> None:
        with pytest.raises(IntegrityError):
            make_ticket(session, vehicle_id=99999)

    def test_deleting_a_referenced_party_is_refused(self, session: Session) -> None:
        """FR-901: masters are deactivated, not deleted, while referenced."""
        party = Party(code="ACME", name="ACME STEEL", payment_terms="CASH")
        session.add(party)
        session.flush()
        make_ticket(session, party_id=party.id)
        session.commit()

        session.delete(party)
        with pytest.raises(IntegrityError):
            session.commit()


class TestTicketNumberUniqueness:
    def test_duplicate_ticket_numbers_are_refused(self, session: Session) -> None:
        """FR-704: enforced by the store, not by application logic. The
        predecessor enforced it nowhere and let the operator overtype the
        field (defect D26)."""
        make_ticket(session)
        session.commit()
        with pytest.raises(IntegrityError):
            make_ticket(
                session,
                ticket_number="TSW/26-27/000001",
                vehicle_id=make_vehicle(session, number="TN02CD5678").id,
            )
            session.commit()


class TestAuditLogAppendOnly:
    """FR-1209."""

    def test_insert_is_permitted(self, session: Session) -> None:
        session.add(
            AuditLog(
                occurred_at=NOW,
                user_name="R Kumar",
                user_role="OPERATOR",
                event_type="TICKET_COMPLETED",
                description="Ticket TSW/26-27/000001 completed",
            )
        )
        session.commit()
        assert session.query(AuditLog).count() == 1

    def test_update_is_blocked_by_the_database(self, session: Session) -> None:
        session.add(
            AuditLog(
                occurred_at=NOW,
                user_name="R Kumar",
                user_role="OPERATOR",
                event_type="LOGIN",
                description="signed in",
            )
        )
        session.commit()

        with pytest.raises((IntegrityError, OperationalError), match="append-only"):
            session.execute(text("UPDATE audit_log SET description='tampered'"))
            session.commit()

    def test_delete_is_blocked_by_the_database(self, session: Session) -> None:
        session.add(
            AuditLog(
                occurred_at=NOW,
                user_name="R Kumar",
                user_role="OPERATOR",
                event_type="LOGIN",
                description="signed in",
            )
        )
        session.commit()

        with pytest.raises((IntegrityError, OperationalError), match="append-only"):
            session.execute(text("DELETE FROM audit_log"))
            session.commit()


class TestMoneyColumns:
    """FR-1603: money is exact, stored as integer paise."""

    def test_decimal_round_trips_exactly(self, session: Session) -> None:
        ticket = make_ticket(session, weighment_charge=Decimal("1234.56"))
        session.commit()
        session.expunge_all()

        reloaded = session.get(Ticket, ticket.id)
        assert reloaded is not None
        assert reloaded.weighment_charge == Decimal("1234.56")
        assert isinstance(reloaded.weighment_charge, Decimal)

    def test_stored_as_integer_paise(self, session: Session) -> None:
        """Exact by construction rather than by careful float handling."""
        make_ticket(session, weighment_charge=Decimal("1234.56"))
        session.commit()
        raw = session.execute(text("SELECT weighment_charge FROM tickets")).scalar()
        assert raw == 123456

    def test_sum_in_sql_is_exact_over_many_rows(self, session: Session) -> None:
        """TECH-STACK 3.2 requires aggregation in SQL. Ten thousand tickets at
        0.07 must total exactly 700.00, not 700.0000000001."""
        vehicle_id = make_vehicle(session).id
        operator_id = make_user(session).id
        session.bulk_save_objects(
            [
                Ticket(
                    ticket_number=f"TSW/26-27/{i:06d}",
                    ticket_type=TicketType.WEIGH_ONLY.value,
                    status=TicketStatus.COMPLETED.value,
                    vehicle_id=vehicle_id,
                    first_weight_kg=10_000,
                    weighment_charge=Decimal("0.07"),
                    total_payable=Decimal("0.07"),
                    payment_mode=PaymentMode.CASH.value,
                    operator_id=operator_id,
                    created_at=NOW,
                    updated_at=NOW,
                )
                for i in range(1, 10_001)
            ]
        )
        session.commit()

        total_paise = session.execute(text("SELECT SUM(weighment_charge) FROM tickets")).scalar()
        assert Decimal(int(total_paise)) / 100 == Decimal("700.00")

    def test_a_float_is_refused_rather_than_silently_converted(self, session: Session) -> None:
        """A float reaching a money column means FR-1603 was violated
        upstream; converting it here would hide that.

        SQLAlchemy wraps a bind-parameter failure in StatementError, so the
        TypeError arrives as the __cause__.
        """
        with pytest.raises(StatementError) as exc_info:
            make_ticket(session, weighment_charge=200.0)
            session.flush()
        assert isinstance(exc_info.value.orig, TypeError)
        assert "never pass a float" in str(exc_info.value.orig)


class TestCheckConstraints:
    def test_cancellation_requires_a_reason(self, session: Session) -> None:
        """FR-1201, enforced in the database so no code path can cancel
        silently."""
        with pytest.raises(IntegrityError):
            make_ticket(session, status=TicketStatus.CANCELLED.value)
            session.commit()

    def test_cancellation_with_full_provenance_is_accepted(self, session: Session) -> None:
        user = make_user(session)
        make_ticket(
            session,
            status=TicketStatus.CANCELLED.value,
            cancelled_at=NOW,
            cancelled_by_id=user.id,
            cancellation_reason="Wrong party selected",
        )
        session.commit()

    def test_manual_weight_requires_a_reason(self, session: Session) -> None:
        """FR-515."""
        with pytest.raises(IntegrityError):
            make_ticket(session, manual_weight=True)
            session.commit()

    def test_negative_net_weight_is_refused(self, session: Session) -> None:
        """BR-412: net is an absolute difference and cannot be negative."""
        with pytest.raises(IntegrityError):
            make_ticket(session, net_weight_kg=-1)
            session.commit()

    def test_an_invalid_status_is_refused(self, session: Session) -> None:
        with pytest.raises(IntegrityError):
            make_ticket(session, status="HALF_DONE")
            session.commit()

    def test_a_stored_tare_requires_its_dates(self, session: Session) -> None:
        """FR-903: a tare without provenance cannot be judged stale."""
        with pytest.raises(IntegrityError):
            make_vehicle(session, number="TN09XY9999", stored_tare_kg=10_000)
            session.commit()

    def test_a_stored_tare_with_dates_is_accepted(self, session: Session) -> None:
        make_vehicle(
            session,
            number="TN09XY9999",
            stored_tare_kg=10_000,
            tare_captured_at=NOW,
            tare_valid_until=date(2027, 3, 31),
        )
        session.commit()

    def test_credit_terms_require_a_limit(self, session: Session) -> None:
        """FR-1009."""
        session.add(Party(code="NOLIMIT", name="NO LIMIT LTD", payment_terms="CREDIT"))
        with pytest.raises(IntegrityError):
            session.commit()


class TestPhotoPaths:
    def test_a_relative_path_is_accepted(self, session: Session) -> None:
        ticket = make_ticket(session)
        session.add(
            TicketPhoto(
                ticket_id=ticket.id,
                camera_no=1,
                file_path="photos/2026-12/TSW-26-27-000001_cam1.jpg",
                captured_at=NOW,
            )
        )
        session.commit()

    @pytest.mark.parametrize(
        "bad_path",
        ["/var/data/photo.jpg", "C:/data/photo.jpg", "D:/technowb/photo.jpg"],
    )
    def test_an_absolute_path_is_refused(self, session: Session, bad_path: str) -> None:
        """FR-1607. The predecessor stored absolute paths, so moving the data
        folder orphaned every historical ticket (defect D10)."""
        ticket = make_ticket(session)
        session.add(
            TicketPhoto(ticket_id=ticket.id, camera_no=1, file_path=bad_path, captured_at=NOW)
        )
        with pytest.raises(IntegrityError):
            session.commit()

    def test_one_photo_per_camera_per_ticket(self, session: Session) -> None:
        ticket = make_ticket(session)
        session.add(
            TicketPhoto(ticket_id=ticket.id, camera_no=1, file_path="a.jpg", captured_at=NOW)
        )
        session.commit()
        session.add(
            TicketPhoto(ticket_id=ticket.id, camera_no=1, file_path="b.jpg", captured_at=NOW)
        )
        with pytest.raises(IntegrityError):
            session.commit()

    def test_photos_are_removed_with_their_ticket(self, session: Session) -> None:
        ticket = make_ticket(session)
        session.add(
            TicketPhoto(ticket_id=ticket.id, camera_no=1, file_path="a.jpg", captured_at=NOW)
        )
        session.commit()

        session.delete(ticket)
        session.commit()
        assert session.query(TicketPhoto).count() == 0
