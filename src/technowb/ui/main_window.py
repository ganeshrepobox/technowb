"""Phase 0 smoke-test window.

This exists to prove the packaged build works end to end -- Qt loads, its
platform plugin resolves inside the Nuitka bundle, the data tree is created
outside the install directory, and the dependencies the code actually
uses are present.

It is NOT the application. Phase 5 replaces it with the real weighment
screen. Until then it is the thing `build_tools/build.py` and the `release`
skill smoke-test against, because a packaged build is a different program
from a development run -- which is how defect D30 shipped.
"""

from __future__ import annotations

import platform
import sys
from importlib import import_module

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from technowb import __version__, paths
from technowb.services.weighment_service import WeighmentService
from technowb.ui.weighment_screen import WeighmentScreen

# Dependencies the code genuinely imports today, and which MUST therefore be
# present in a packaged build. `--check` fails if any is missing.
#
# This list grows one phase at a time, in step with INCLUDED_PACKAGES in
# build_tools/build.py. When an adapter lands and imports its library for
# real, it moves from PLANNED_DEPENDENCIES to here.
#
# Keeping the two honest is what makes `technowb.exe --check` a real gate
# against defect D30 -- the predecessor shipped a build whose Reports window
# failed while everything else worked, because a dependency was missing from
# the bundle and nothing checked.
REQUIRED_DEPENDENCIES: tuple[tuple[str, str], ...] = (("PySide6", "UI"),)

# Declared in pyproject.toml for phases still to come. Reported for
# visibility, but their absence from a packaged build is expected and is not
# a failure -- no code imports them yet, so Nuitka correctly leaves them out.
#
# Bundling these before anything uses them cost 123.9 MB of compiled Python
# and took the bundle from 65.3 MB to 356.8 MB. Measured, not theorised.
PLANNED_DEPENDENCIES: tuple[tuple[str, str], ...] = (
    ("sqlalchemy", "database -- phase 2"),
    ("alembic", "schema migrations -- phase 2"),
    ("reportlab", "ticket and report PDFs -- phase 3"),
    ("serial", "weight indicator -- phase 4"),
    ("cv2", "cameras -- phase 9"),
    ("pypdfium2", "printing -- phase 9"),
    ("win32print", "printer selection -- phase 9"),
    ("openpyxl", "Excel export -- phase 7"),
    ("lxml", "Tally export -- phase 8"),
    ("cryptography", "licence verification -- phase 10"),
    ("argon2", "password hashing -- phase 6"),
)


def _probe(module_name: str) -> tuple[bool, str]:
    """Import one module. Returns (present, version-or-error)."""
    try:
        module = import_module(module_name)
    except ImportError as exc:
        return False, str(exc)
    version = getattr(module, "__version__", "") or getattr(module, "VERSION", "")
    return True, str(version)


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


def _environment_report() -> str:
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


class MainWindow(QMainWindow):
    """The application window. Hosts the weighment screen."""

    def __init__(self, *, simulated: bool = False) -> None:
        super().__init__()
        self.setWindowTitle(f"technowb {__version__}")
        # NFR-304: must work at 1366x768 and above, so the window asks for a
        # size that fits one rather than assuming a large monitor.
        self.resize(1280, 760)
        self.setMinimumSize(1100, 700)

        indicator: object
        if simulated:
            from technowb.adapters.fake_indicator import (
                SimulatedWeightIndicator,
                weighment_cycle,
            )

            indicator = SimulatedWeightIndicator(script=weighment_cycle(), loop=True)
        else:
            from technowb.adapters.serial_indicator import SerialWeightIndicator

            indicator = SerialWeightIndicator()

        self._indicator = indicator
        self._service = WeighmentService(indicator=indicator)  # type: ignore[arg-type]
        # NOT `self.screen` -- QWidget.screen() already exists and returns a
        # QScreen, so assigning over it shadows a Qt method.
        self.weighment = WeighmentScreen(self._service)
        self.setCentralWidget(self.weighment)

        indicator.start()  # type: ignore[attr-defined]

    def closeEvent(self, event: object) -> None:  # noqa: N802 -- Qt's name
        """Release the indicator and the timers.

        NFR-200 requires a 30-day unattended run with no leaks, and defect D1
        was precisely a reader that was never reaped -- so shutdown is
        explicit rather than left to the garbage collector.
        """
        self.weighment.stop()
        self._indicator.stop()  # type: ignore[attr-defined]
        super().closeEvent(event)  # type: ignore[arg-type]


class BuildCheckWindow(QMainWindow):
    """The phase-0 environment report, still reachable via ``--check``.

    Kept because it is what the installer and CI run against a packaged build
    to catch defect D30 -- a dependency missing from the bundle.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"technowb {__version__}  --  build check")
        self.resize(820, 560)

        heading = QLabel("Build verification")
        heading.setStyleSheet("font-size: 20px; font-weight: 600; padding: 4px 0;")

        report = QPlainTextEdit(_environment_report())
        report.setReadOnly(True)
        report.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 12, 16, 16)
        layout.addWidget(heading)
        layout.addWidget(report)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)


def run(*, simulated: bool = False) -> int:
    """Start the Qt application. Returns the process exit code."""
    # NFR-304: Qt 6 handles per-monitor DPI natively. The predecessor computed
    # one scale factor at startup and never recomputed it, as a workaround for
    # Tkinter's weak high-DPI support.
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("technowb")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("Techno Scale Weighing Solutions")

    window = MainWindow(simulated=simulated)
    window.show()
    return app.exec()
