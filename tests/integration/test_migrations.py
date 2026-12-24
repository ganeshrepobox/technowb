"""Alembic migrations against a real database.

NFR-502: upgrading an installation must preserve all data. The product is
installed at many sites running different versions, each holding weighment
records that are their legal document -- a schema change without a tested
migration is a support incident that destroys them.

These tests migrate against a database **with rows in it**. Most migration
bugs are invisible on an empty schema, which is precisely how they reach
customers (see the `add-migration` skill).
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text

from technowb.adapters.db.engine import create_database_engine, create_session_factory
from technowb.adapters.db.models import Ticket, User, Vehicle
from technowb.core.types import PaymentMode, TicketStatus, TicketType

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
NOW = datetime(2026, 12, 23, 14, 0, 0)


def alembic_config(database_path: Path) -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(PROJECT_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite+pysqlite:///{database_path}")
    return config


@pytest.fixture
def migrated_db(tmp_path: Path) -> Iterator[Path]:
    """A database at head, built by the migrations rather than metadata."""
    database_path = tmp_path / "migrated.db"
    command.upgrade(alembic_config(database_path), "head")
    yield database_path


class TestBaseline:
    def test_upgrade_creates_every_table(self, migrated_db: Path) -> None:
        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            tables = {
                row[0]
                for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
            }
        engine.dispose()

        expected = {
            "users",
            "audit_log",
            "parties",
            "vehicles",
            "products",
            "materials",
            "containers",
            "locations",
            "tickets",
            "ticket_photos",
            "payments",
            "settings",
            "ticket_sequences",
            "licence_state",
        }
        assert expected <= tables

    def test_the_revision_is_recorded(self, migrated_db: Path) -> None:
        """If alembic_version is empty the migration would re-run on the next
        startup and fail. This caught a real bug: executing a PRAGMA on the
        connection opened an implicit transaction, which made Alembic's own
        begin_transaction() a no-op -- the DDL applied (SQLite DDL is
        non-transactional) while every INSERT silently rolled back.
        """
        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            version = conn.execute(text("SELECT version_num FROM alembic_version")).scalar()
        engine.dispose()
        assert version is not None

    def test_licence_state_is_seeded(self, migrated_db: Path) -> None:
        """A single row, so the licensing code never chooses between insert
        and update."""
        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT COUNT(*) FROM licence_state")).scalar()
        engine.dispose()
        assert rows == 1

    def test_the_append_only_triggers_exist(self, migrated_db: Path) -> None:
        """FR-1209 is enforced by trigger, which lives in the migration rather
        than the ORM metadata."""
        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            triggers = {
                row[0]
                for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'"))
            }
        engine.dispose()
        assert {"audit_log_no_update", "audit_log_no_delete"} <= triggers

    def test_the_report_indices_exist(self, migrated_db: Path) -> None:
        """FR-1602. Without these, NFR-103's 100,000-ticket five-second
        target is unreachable."""
        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            indices = {
                row[0]
                for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='index'"))
            }
        engine.dispose()
        assert {
            "ix_tickets_created_status",
            "ix_tickets_vehicle_status",
            "ix_tickets_party_created",
        } <= indices


class TestRoundTrip:
    """upgrade -> downgrade -> upgrade, which the add-migration skill requires."""

    def _seed(self, database_path: Path) -> int:
        """Insert representative data and return the ticket id."""
        engine = create_database_engine(database_path)
        factory = create_session_factory(engine)
        with factory() as session:
            user = User(
                username="operator1",
                full_name="R Kumar",
                role="OPERATOR",
                password_hash="$argon2id$dummy",
                created_at=NOW,
            )
            vehicle = Vehicle(number="TN01AB1234")
            session.add_all([user, vehicle])
            session.flush()

            ticket = Ticket(
                ticket_number="TSW/26-27/000001",
                ticket_type=TicketType.TWO_VISIT.value,
                status=TicketStatus.COMPLETED.value,
                vehicle_id=vehicle.id,
                first_weight_kg=10_000,
                second_weight_kg=25_400,
                net_weight_kg=15_400,
                weighment_charge=Decimal("200.00"),
                total_payable=Decimal("236.00"),
                payment_mode=PaymentMode.CASH.value,
                operator_id=user.id,
                created_at=NOW,
                updated_at=NOW,
            )
            session.add(ticket)
            session.commit()
            ticket_id = ticket.id
        engine.dispose()
        return ticket_id

    def test_downgrade_then_upgrade_rebuilds_the_schema(self, migrated_db: Path) -> None:
        self._seed(migrated_db)
        config = alembic_config(migrated_db)

        command.downgrade(config, "base")
        command.upgrade(config, "head")

        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            tables = {
                row[0]
                for row in conn.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))
            }
        engine.dispose()
        assert "tickets" in tables

    def test_data_survives_an_upgrade_from_head_to_head(self, migrated_db: Path) -> None:
        """Re-running upgrade on an already-current database is a no-op and
        must not disturb a single row. This is what an installer does on a
        reinstall of the same version (NFR-502)."""
        ticket_id = self._seed(migrated_db)

        command.upgrade(alembic_config(migrated_db), "head")

        engine = create_database_engine(migrated_db)
        factory = create_session_factory(engine)
        with factory() as session:
            ticket = session.get(Ticket, ticket_id)
            assert ticket is not None
            assert ticket.ticket_number == "TSW/26-27/000001"
            assert ticket.net_weight_kg == 15_400
            # FR-1603: exact after a migration, not merely close.
            assert ticket.weighment_charge == Decimal("200.00")
            assert ticket.total_payable == Decimal("236.00")
        engine.dispose()

    def test_downgrade_removes_the_triggers_before_the_tables(self, migrated_db: Path) -> None:
        """A trigger outliving its table blocks the next upgrade."""
        config = alembic_config(migrated_db)
        command.downgrade(config, "base")

        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            triggers = list(
                conn.execute(text("SELECT name FROM sqlite_master WHERE type='trigger'"))
            )
        engine.dispose()
        assert triggers == []


class TestMetadataMatchesMigrations:
    def test_no_drift_between_the_models_and_the_migrations(self, migrated_db: Path) -> None:
        """A migrated database must match what the ORM expects.

        Drift here is the failure mode where development works against
        metadata-created tables while customers run migration-created ones.
        """
        from alembic.autogenerate import compare_metadata
        from alembic.migration import MigrationContext

        from technowb.adapters.db.models import Base

        engine = create_database_engine(migrated_db)
        with engine.connect() as conn:
            context = MigrationContext.configure(conn)
            diff = compare_metadata(context, Base.metadata)
        engine.dispose()

        assert diff == [], f"schema drift between models and migrations: {diff}"


def test_migrating_does_not_silence_the_application_loggers(tmp_path: Path) -> None:
    """Alembic's env.py must not disable the loggers the app already made.

    `logging.config.fileConfig` defaults to `disable_existing_loggers=True`.
    The application configures logging and then runs pending migrations at
    start-up (the installer upgrade path does the same), so the default would
    disable every `technowb.*` logger for the life of the process -- and
    nothing would look wrong, because the migration itself succeeds while
    every later warning and traceback goes nowhere. That is defect D21.
    """
    import logging

    log = logging.getLogger("technowb.canary")
    assert log.disabled is False

    command.upgrade(alembic_config(tmp_path / "logging.db"), "head")

    assert log.disabled is False, (
        "running a migration disabled an existing application logger -- "
        "env.py needs disable_existing_loggers=False"
    )
