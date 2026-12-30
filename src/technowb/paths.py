"""Single, authoritative resolution of every filesystem location.

NFR-604: the predecessor reimplemented base-directory resolution four times
with inconsistent results -- one of them resolved to the ``utils`` subfolder
rather than the application root, which is why it was abandoned unused.
Everything in this application resolves paths through this module.

D13 / FR-1300: mutable data lives OUTSIDE the installation directory. The
predecessor shipped its live state inside ``_internal\\data``, which meant the
application needed write access under ``Program Files`` and the customer's
configuration was destroyed on every reinstall.

Layout::

    %PROGRAMDATA%\\technowb\\          machine-wide, survives reinstall
        technowb.db                     the database
        settings.json                   configuration (secrets via DPAPI)
        photos/                         camera captures
        tickets/                        generated slips
        backups/                        scheduled backups
        logs/                           rotating diagnostics log
        licence/                        licence file and activation state
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

__all__ = [
    "APP_NAME",
    "backups_dir",
    "data_root",
    "database_file",
    "exports_dir",
    "install_root",
    "is_frozen",
    "licence_dir",
    "logs_dir",
    "photos_dir",
    "resource_root",
    "resources_dir",
    "settings_file",
    "tickets_dir",
]

APP_NAME = "technowb"

# Set by the test suite and by `--data-root` to redirect all state. Keeping
# this overridable is what lets integration tests run against a temporary
# directory without touching the machine's real data.
_data_root_override: Path | None = None


def is_frozen() -> bool:
    """True when running from a Nuitka or PyInstaller build rather than source."""
    return getattr(sys, "frozen", False) or "__compiled__" in globals()


def install_root() -> Path:
    """Directory the application is installed in. READ-ONLY at runtime.

    Never write here. Under ``Program Files`` a standard user has no write
    permission, and anything written is lost on reinstall.
    """
    if is_frozen():
        return Path(sys.executable).parent
    # src/technowb/paths.py -> src/technowb -> src -> project root
    return Path(__file__).resolve().parent.parent.parent


def resource_root() -> Path:
    """Directory holding read-only files shipped *with* the program.

    Deliberately **not** :func:`install_root`. PyInstaller's one-directory
    layout puts bundled data beside the frozen modules in ``_internal``,
    not next to the executable, and exposes that directory as
    ``sys._MEIPASS``. Running from source there is no bundle, so the
    repository root -- which is where ``alembic.ini`` and ``migrations/``
    live -- is the equivalent.

    This is defect D31. ``migrations_config`` resolved the migration scripts
    two directories above the package: the repository root from source, the
    install directory when frozen. Both were defensible; neither was where
    the build put them, because the build shipped no data files at all. A
    packaged build therefore started, ran ``alembic upgrade head``, raised
    ``CommandError: Path doesn't exist`` and exited with no window and no
    crash -- while ``--check`` still passed, because ``import alembic``
    succeeds and ``--check`` returns before the database is opened.
    """
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle is not None:
        return Path(bundle)
    return install_root()


def resources_dir() -> Path:
    """Bundled read-only assets: icons, fonts, templates."""
    return Path(__file__).resolve().parent / "resources"


def set_data_root(path: Path | str) -> None:
    """Redirect all mutable state. For tests and the ``--data-root`` switch."""
    global _data_root_override
    _data_root_override = Path(path).expanduser().resolve()


def data_root() -> Path:
    """Root of all mutable application state.

    ``%PROGRAMDATA%\\technowb`` so that every operator account on the cabin PC
    shares one database -- a weighbridge is a shared workstation, and
    per-user state would silently split the ticket series.
    """
    if _data_root_override is not None:
        return _data_root_override

    program_data = os.environ.get("PROGRAMDATA")
    if program_data:
        return Path(program_data) / APP_NAME

    # Non-Windows (developer machines, CI containers) have no PROGRAMDATA.
    # The product itself is Windows-only (NFR-500); this keeps the test
    # suite runnable anywhere.
    return Path.home() / f".{APP_NAME}"


def _sub(name: str) -> Path:
    return data_root() / name


def database_file() -> Path:
    return data_root() / f"{APP_NAME}.db"


def settings_file() -> Path:
    return data_root() / "settings.json"


def photos_dir() -> Path:
    return _sub("photos")


def tickets_dir() -> Path:
    return _sub("tickets")


def backups_dir() -> Path:
    return _sub("backups")


def exports_dir() -> Path:
    return _sub("exports")


def logs_dir() -> Path:
    return _sub("logs")


def licence_dir() -> Path:
    return _sub("licence")


def ensure_data_tree() -> None:
    """Create the data directories. Safe to call repeatedly.

    Called once at startup, before anything tries to write. Deliberately does
    NOT create or migrate the database -- that is the repository's job, so a
    failure there is reported as a data problem rather than a path problem.
    """
    for directory in (
        data_root(),
        photos_dir(),
        tickets_dir(),
        backups_dir(),
        exports_dir(),
        logs_dir(),
        licence_dir(),
    ):
        directory.mkdir(parents=True, exist_ok=True)
