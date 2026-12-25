"""What this build is, and whether it can run -- NFR-700, NFR-701, defect D30.

Two things live here, and neither may import Qt.

`check_dependencies` is the gate behind `technowb.exe --check`. The
predecessor shipped a build whose Reports window failed while the rest of
the application worked, because a dependency was missing from the bundle and
nothing checked (defect D30). A packaged build is a different program from a
development run, and this is what proves it.

It used to live in `ui/main_window`, which meant `--check` could only run by
importing PySide6 and every dialog -- so the one situation it most needed to
report (a broken or missing Qt) was the one that crashed it with an
ImportError instead of a report. Here it has no Qt dependency at all and
reports Qt's absence like any other.

`environment_report` is the human-readable version of the same thing, used
by the build-check window and by the diagnostics bundle (NFR-700).
"""

from __future__ import annotations

import platform
import sys
from importlib import import_module, metadata

from technowb import __version__, paths

__all__ = [
    "PLANNED_DEPENDENCIES",
    "REQUIRED_DEPENDENCIES",
    "check_dependencies",
    "environment_report",
]


# Dependencies the code genuinely imports today, and which MUST therefore be
# present in a packaged build. `--check` fails if any is missing.
#
# This list grows one item at a time, in step with the build script. When
# an adapter lands and imports its library for real, it moves from
# PLANNED_DEPENDENCIES to here -- and the move is easy to forget, which is
# how `openpyxl` stayed listed as planned for a fortnight after the Excel
# export shipped.
#
# Keeping the two honest is what makes `technowb.exe --check` a real gate
# against defect D30 -- the predecessor shipped a build whose Reports window
# failed while everything else worked, because a dependency was missing from
# the bundle and nothing checked.
REQUIRED_DEPENDENCIES: tuple[tuple[str, str], ...] = (
    ("PySide6", "UI"),
    # Phase 2. Imported by adapters/db/*, which app_context wires at start-up.
    ("sqlalchemy", "database"),
    # Phase 2. `open_context` runs `alembic upgrade head` before opening the
    # database, so a build without it cannot start at all.
    ("alembic", "schema migrations"),
    # Phase 3. Imported by adapters/reportlab_tickets/*.
    ("reportlab", "ticket and report PDFs"),
    # Phase 4. Imported *inside a function* in adapters/serial_indicator, so
    # static analysis can miss it -- which is the exact shape of defect D30.
    ("serial", "weight indicator"),
    # Phase 6. Imported by services/auth for Argon2id hashing.
    ("argon2", "password hashing"),
    # v1.0 item 1.3. adapters/win32_printing rasterises the slip onto the
    # printer device context; all three are imported on the print path.
    ("pypdfium2", "rendering the slip for printing"),
    ("win32print", "printer selection"),
    ("PIL", "blitting the slip onto the printer"),
    # v1.0 item 2.2. adapters/report_exports imports it *inside* the Excel
    # export function, so it was still listed as planned long after the
    # export shipped -- a packaged build with no openpyxl would have failed
    # at the Export button and `--check` would have passed. Defect D30's
    # exact shape, caught the second time by the same list.
    ("openpyxl", "Excel export"),
    # v1.0 item 2.4. Imported lazily by adapters/opencv_camera, for the same
    # reason: a site with no cameras should not pay for loading it.
    ("cv2", "cameras"),
)

# Declared in pyproject.toml for phases still to come. Reported for
# visibility, but their absence from a packaged build is expected and is not
# a failure -- no code imports them yet, so PyInstaller correctly leaves them out.
#
# Bundling these before anything uses them cost 123.9 MB of compiled Python
# and took the bundle from 65.3 MB to 356.8 MB. Measured, not theorised.
PLANNED_DEPENDENCIES: tuple[tuple[str, str], ...] = (
    # Both out of v1.0 scope (docs/V1-SCOPE.md), so neither is imported yet.
    ("lxml", "Tally export -- out of v1.0 scope"),
    ("cryptography", "licence verification -- out of v1.0 scope"),
)


# Import name -> distribution name, where they differ. The version is read
# from the installed metadata rather than from a `__version__` attribute:
# argon2-cffi has deprecated its attribute, several of these never had one,
# and the attribute is the module's opinion while the metadata is what pip
# actually installed -- which is the question `--check` is asking.
_DISTRIBUTIONS: dict[str, str] = {
    # PySide6 installs as PySide6-Essentials (+ PySide6-Addons, which the
    # build excludes); there is no distribution called plain "PySide6".
    "PySide6": "PySide6-Essentials",
    "cv2": "opencv-python-headless",
    "serial": "pyserial",
    "win32print": "pywin32",
    "argon2": "argon2-cffi",
    "PIL": "pillow",
    "lxml": "lxml",
}


def _probe(module_name: str) -> tuple[bool, str]:
    """Import one module. Returns (present, version-or-error)."""
    try:
        import_module(module_name)
    except ImportError as exc:
        return False, str(exc)

    distribution = _DISTRIBUTIONS.get(module_name, module_name)
    try:
        return True, metadata.version(distribution)
    except metadata.PackageNotFoundError:
        # A frozen build may carry the module without its .dist-info. The
        # module imported, which is what the D30 gate is really testing.
        return True, "(version unavailable)"


def check_dependencies() -> tuple[list[str], int]:
    """Probe every dependency.

    Returns the report lines and the number of REQUIRED dependencies that are
    missing. A PLANNED dependency being absent from a packaged build is
    expected -- no code imports it yet -- so it is reported but never counted
    as a failure.
    """
    lines: list[str] = []
    missing_required = 0

    lines.append("  required (must be in the packaged build):")
    for module_name, purpose in REQUIRED_DEPENDENCIES:
        present, detail = _probe(module_name)
        if present:
            lines.append(f"    ok    {module_name:<14} {detail}")
        else:
            missing_required += 1
            lines.append(f"    FAIL  {module_name:<14} ({purpose}) -- {detail}")

    lines.append("")
    lines.append("  planned (declared for later phases, absence expected):")
    for module_name, purpose in PLANNED_DEPENDENCIES:
        present, detail = _probe(module_name)
        marker = "present" if present else "not yet bundled"
        lines.append(f"    {marker:<16} {module_name:<14} {purpose}")

    return lines, missing_required


def environment_report() -> str:
    frozen = "frozen (packaged)" if paths.is_frozen() else "source checkout"
    lines = [
        f"technowb {__version__}  --  {frozen}",
        "",
        f"Python        {sys.version.split()[0]}",
        f"Platform      {platform.platform()}",
        "",
        "Paths",
        f"  install     {paths.install_root()}",
        f"  data root   {paths.data_root()}",
        f"  database    {paths.database_file()}",
        f"  logs        {paths.logs_dir()}",
        "",
        "Runtime dependencies",
        *check_dependencies()[0],
    ]
    return "\n".join(lines)
