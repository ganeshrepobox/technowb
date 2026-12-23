"""Enforce the layering rule CLAUDE.md declares.

``core/`` holds the business rules and must stay pure: no Qt, no I/O, no
database, no network. That purity is the whole reason every calculation rule
in REQUIREMENTS.md section 4.9 and 10.3 can be tested without hardware, which
is what NFR-602 demands.

The predecessor mixed UI, business logic and hardware I/O in one 125 KB
module, which is why nothing in it could be tested. This test is what stops
that happening again -- it is cheap to satisfy now and expensive to
retrofit once the dependency has crept in.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent.parent / "src" / "technowb"

# core/ may not import these, at all, ever.
FORBIDDEN_IN_CORE = (
    "technowb.adapters",
    "technowb.services",
    "technowb.ui",
    "PySide6",
    "sqlalchemy",
    "alembic",
    "serial",
    "cv2",
    "reportlab",
    "openpyxl",
    "lxml",
    "win32print",
    "win32api",
    "win32crypt",
    "pypdfium2",
    "requests",
    "socket",
    "sqlite3",
)

# ports/ defines interfaces. It may reference types for annotations but must
# not depend on a concrete implementation either.
FORBIDDEN_IN_PORTS = ("technowb.adapters", "technowb.services", "technowb.ui", "PySide6")


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.add(node.module)
    return found


def _python_files(package: str) -> list[Path]:
    directory = SRC / package
    if not directory.exists():
        return []
    return sorted(p for p in directory.rglob("*.py") if p.name != "__init__.py")


def _offenders(path: Path, forbidden: tuple[str, ...]) -> list[str]:
    return sorted(
        imported
        for imported in _imported_modules(path)
        for banned in forbidden
        if imported == banned or imported.startswith(f"{banned}.")
    )


@pytest.mark.parametrize("source_file", _python_files("core"), ids=lambda p: p.name)
def test_core_has_no_outward_dependencies(source_file: Path) -> None:
    """core/ imports nothing from the outer layers or any I/O library."""
    offenders = _offenders(source_file, FORBIDDEN_IN_CORE)
    assert not offenders, (
        f"{source_file.relative_to(SRC)} imports {offenders}. "
        "core/ holds pure business rules -- move this behind a port. See CLAUDE.md."
    )


@pytest.mark.parametrize("source_file", _python_files("ports"), ids=lambda p: p.name)
def test_ports_depend_on_no_implementation(source_file: Path) -> None:
    """ports/ declares interfaces; it must not reach for a concrete adapter."""
    offenders = _offenders(source_file, FORBIDDEN_IN_PORTS)
    assert not offenders, (
        f"{source_file.relative_to(SRC)} imports {offenders}. "
        "ports/ declares interfaces only. See CLAUDE.md."
    )


def test_no_thread_stop_attribute_shadowing() -> None:
    """D1 / FR-525: never name a thread's stop flag ``_stop``.

    On a class deriving from threading.Thread or QThread this shadows
    ``Thread._stop()``, so every ``join()`` raises
    ``TypeError: 'Event' object is not callable``. In the predecessor this
    single bug produced 98.5% of all log volume -- a watchdog restarting the
    serial reader every six seconds and never reaping the old thread, 1,533
    times in one log file.
    """
    offenders: list[str] = []
    for source_file in SRC.rglob("*.py"):
        tree = ast.parse(source_file.read_text(encoding="utf-8"), filename=str(source_file))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "_stop"
                and isinstance(node.ctx, ast.Store)
            ):
                offenders.append(f"{source_file.relative_to(SRC)}:{node.lineno}")
    assert not offenders, (
        f"assignment to `_stop` at {offenders}. This shadows Thread._stop() and breaks "
        "join(). Use `_stop_event` or similar. See CLAUDE.md and defect D1."
    )


def test_pandas_is_not_imported() -> None:
    """TECH-STACK.md 3.3 / defects D5, D7: aggregate in SQL, not in Python."""
    offenders = [
        str(source_file.relative_to(SRC))
        for source_file in SRC.rglob("*.py")
        if any(m == "pandas" or m.startswith("pandas.") for m in _imported_modules(source_file))
    ]
    assert not offenders, f"pandas imported in {offenders}. Aggregate in SQL. See CLAUDE.md."
