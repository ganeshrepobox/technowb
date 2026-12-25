"""The dependency check, and the reason it does not live in the window.

`technowb.exe --check` is the gate against defect D30. It used to be served
by a function inside `ui.main_window`, which meant producing the report
required importing PySide6 and every dialog -- so the one failure it most
needed to describe, a broken or missing Qt, was the one that killed it with
an ImportError instead.

The first test here is the whole point of the move, and it is asserted in a
subprocess because once Qt is imported anywhere in a test session, importing
it again is free and proves nothing.
"""

from __future__ import annotations

import subprocess
import sys

from technowb.diagnostics import (
    PLANNED_DEPENDENCIES,
    REQUIRED_DEPENDENCIES,
    check_dependencies,
    environment_report,
)

_PROBE = (
    "import sys\n"
    "import technowb.diagnostics as d\n"
    "d.check_dependencies()\n"
    "qt = [name for name in sys.modules if name.startswith('PySide6')]\n"
    "print('QT:' + ','.join(sorted(qt)))\n"
)


class TestItNeedsNoQt:
    def test_the_dependency_check_runs_without_importing_qt(self) -> None:
        """So a build whose Qt is broken still produces a report.

        `check_dependencies` *probes* PySide6 by importing it, which is the
        point -- but it must do so as one line of a report it can finish,
        not as a precondition of starting.
        """
        result = subprocess.run(
            [sys.executable, "-c", _PROBE],
            capture_output=True,
            text=True,
            check=True,
        )
        line = next(line for line in result.stdout.splitlines() if line.startswith("QT:"))
        imported = [name for name in line[3:].split(",") if name]
        # PySide6 itself is imported by the probe. Qt's *widgets* must not be
        # -- that is the window, and the window is what we moved away from.
        assert "PySide6.QtWidgets" not in imported
        assert "PySide6.QtGui" not in imported


class TestTheReport:
    def test_it_names_every_required_dependency(self) -> None:
        lines, missing = check_dependencies()
        text = "\n".join(lines)
        for module_name, _purpose in REQUIRED_DEPENDENCIES:
            assert module_name in text
        assert missing == 0, "a required dependency is missing from this checkout"

    def test_a_planned_dependency_is_reported_but_never_fails(self) -> None:
        """Bundling a library before anything imports it cost 123.9 MB once.
        Its absence is the expected state, not a defect."""
        lines, missing = check_dependencies()
        text = "\n".join(lines)
        for module_name, _purpose in PLANNED_DEPENDENCIES:
            assert module_name in text
        assert missing == 0

    def test_nothing_is_in_both_lists(self) -> None:
        """`openpyxl` sat in the planned list for a fortnight after the Excel
        export shipped, so a packaged build could have omitted it with
        `--check` still passing. Moving an entry means *moving* it."""
        required = {name for name, _ in REQUIRED_DEPENDENCIES}
        planned = {name for name, _ in PLANNED_DEPENDENCIES}
        assert not (required & planned)

    def test_the_environment_report_says_which_program_produced_it(self) -> None:
        """A packaged build is a different program from a development run."""
        report = environment_report()
        assert "source checkout" in report or "frozen (packaged)" in report
        assert "Runtime dependencies" in report
