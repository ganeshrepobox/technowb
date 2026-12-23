"""Database engine and session factory.

Two SQLite defaults are actively dangerous for this application, and both are
corrected here for every connection:

**Foreign keys are OFF by default.** SQLite parses ``REFERENCES`` clauses and
then ignores them unless ``PRAGMA foreign_keys=ON`` is issued per connection.
FR-1601 requires referential integrity to be enforced by the database, so
without this pragma a ticket could reference a deleted party and nothing
would complain until a report crashed.

**Rollback journal rather than WAL.** WAL gives better concurrency and
survives a power loss mid-write more gracefully, which matters because
NFR-202 requires that a power cut leaves the store consistent -- a weighbridge
cabin in India is not a data centre.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from technowb import paths

__all__ = ["create_database_engine", "session_scope", "sqlite_url"]


def sqlite_url(database_path: Path | None = None) -> str:
    """Connection URL for the configured database file."""
    target = database_path or paths.database_file()
    return f"sqlite+pysqlite:///{target}"


def _configure_connection(dbapi_connection: Any, _record: Any) -> None:
    """Apply the pragmas that SQLite does not default to.

    Runs on every new connection, not once at startup -- SQLite applies
    `foreign_keys` per connection, so a pooled connection opened later would
    otherwise have integrity checking silently off.
    """
    cursor = dbapi_connection.cursor()
    try:
        # FR-1601. Without this, REFERENCES clauses are decorative.
        cursor.execute("PRAGMA foreign_keys=ON")
        # NFR-202: better crash behaviour than the rollback journal.
        cursor.execute("PRAGMA journal_mode=WAL")
        # Flush to disk at transaction boundaries rather than every write.
        # FULL would be safer still but is markedly slower; NORMAL under WAL
        # loses at most the last transaction on a power cut, and a weighment
        # is saved in one transaction (FR-1605).
        cursor.execute("PRAGMA synchronous=NORMAL")
        # Wait rather than failing instantly if another connection holds a
        # write lock -- the backup job and the UI can overlap.
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def create_database_engine(
    database_path: Path | None = None,
    *,
    echo: bool = False,
) -> Engine:
    """Build an engine with the required pragmas attached.

    ``database_path`` is for tests and the ``--data-root`` switch; production
    resolves through ``technowb.paths`` so nothing writes into the install
    directory (FR-1300, defect D13).
    """
    engine = create_engine(
        sqlite_url(database_path),
        echo=echo,
        # One process, one user. A pool adds nothing and complicates the
        # pragma handling.
        pool_pre_ping=True,
    )
    event.listen(engine, "connect", _configure_connection)
    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Session factory. ``expire_on_commit=False`` so returned objects stay
    usable after the transaction closes -- the UI reads them after the save."""
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional scope -- FR-1605.

    A ticket, its photographs, its ledger effect and its audit entry commit
    together or not at all. Any exception rolls the whole thing back, so a
    half-saved weighment cannot exist.
    """
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
