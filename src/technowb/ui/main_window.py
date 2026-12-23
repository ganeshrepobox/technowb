"""Phase 0 smoke-test window.

This exists to prove the packaged build works end to end -- Qt loads, its
platform plugin resolves inside the Nuitka bundle, the data tree is created
outside the install directory, and every pinned dependency imports.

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

# Every pinned runtime dependency, checked at startup rather than at the
# moment a user first opens the feature that needs it. Defect D30 was exactly
# this: a dependency missing from the bundle, so the Reports window failed
# while the rest of the application worked.
_RUNTIME_DEPENDENCIES: tuple[tuple[str, str], ...] = (
    ("PySide6", "UI"),
    ("sqlalchemy", "database"),
    ("alembic", "schema migrations"),
    ("reportlab", "ticket and report PDFs"),
    ("pypdfium2", "printing"),
    ("serial", "weight indicator"),
    ("cv2", "cameras"),
    ("openpyxl", "Excel export"),
    ("lxml", "Tally export"),
    ("cryptography", "licence verification"),
    ("argon2", "password hashing"),
    ("win32print", "printer selection"),
)


def check_dependencies() -> list[str]:
    """Import every runtime dependency. Returns one report line each."""
    lines: list[str] = []
    for module_name, purpose in _RUNTIME_DEPENDENCIES:
        try:
            module = import_module(module_name)
        except ImportError as exc:
            lines.append(f"  FAIL  {module_name:<14} ({purpose}) -- {exc}")
        else:
            version = getattr(module, "__version__", "") or getattr(module, "VERSION", "")
            lines.append(f"  ok    {module_name:<14} {version}")
    return lines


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
        *check_dependencies(),
    ]
    return "\n".join(lines)


class MainWindow(QMainWindow):
    """Placeholder shell. Replaced in phase 5 by the weighment screen."""

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(f"technowb {__version__}  --  Phase 0 build check")
        self.resize(820, 560)

        heading = QLabel("Build verification")
        heading.setStyleSheet("font-size: 20px; font-weight: 600; padding: 4px 0;")

        subheading = QLabel(
            "Phase 0 scaffold. Confirms Qt loads, paths resolve outside the "
            "install directory, and every pinned dependency imports."
        )
        subheading.setWordWrap(True)
        subheading.setStyleSheet("color: #555; padding-bottom: 8px;")

        report = QPlainTextEdit(_environment_report())
        report.setReadOnly(True)
        report.setStyleSheet("font-family: Consolas, monospace; font-size: 12px;")

        layout = QVBoxLayout()
        layout.setContentsMargins(16, 12, 16, 16)
        layout.addWidget(heading)
        layout.addWidget(subheading)
        layout.addWidget(report)

        container = QWidget()
        container.setLayout(layout)
        self.setCentralWidget(container)


def run() -> int:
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

    window = MainWindow()
    window.show()
    return app.exec()
