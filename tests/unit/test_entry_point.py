"""Application entry point.

`main()` takes argv, so the startup sequence is testable without launching
Qt. That sequence matters: paths before logging (the log lives under the data
root), logging before anything that can fail (so the failure is recorded),
and both before Qt (so a Qt startup failure is diagnosable).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from technowb import __version__, paths
from technowb.__main__ import main


class TestVersion:
    def test_version_prints_and_exits_zero(self, capsys: pytest.CaptureFixture[str]) -> None:
        """argparse's `action="version"` exits rather than returning."""
        with pytest.raises(SystemExit) as exit_info:
            main(["--version"])
        assert exit_info.value.code == 0
        assert __version__ in capsys.readouterr().out


class TestCheck:
    def test_check_succeeds_when_required_dependencies_are_present(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["--check", "--data-root", str(tmp_path)]) == 0
        output = capsys.readouterr().out
        assert "all required dependencies present" in output

    def test_check_reports_both_required_and_planned(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A planned dependency's absence is expected, not a failure -- see
        REQUIRED_DEPENDENCIES vs PLANNED_DEPENDENCIES in ui/main_window.py."""
        main(["--check", "--data-root", str(tmp_path)])
        output = capsys.readouterr().out
        assert "required (must be in the packaged build)" in output
        assert "planned (declared for later phases" in output

    def test_check_reports_whether_it_is_running_packaged_or_from_source(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """A packaged build is a different program from a development run, so
        the report must say which one produced it (defect D30)."""
        main(["--check", "--data-root", str(tmp_path)])
        assert "(source)" in capsys.readouterr().out


class TestDataRoot:
    def test_data_root_argument_redirects_all_state(self, tmp_path: Path) -> None:
        """FR-1300: nothing is written into the install directory (D13)."""
        target = tmp_path / "redirected"
        main(["--check", "--data-root", str(target)])
        assert paths.data_root() == target.resolve()
        assert (target / "logs").is_dir()

    def test_the_data_tree_is_created_before_anything_writes(self, tmp_path: Path) -> None:
        main(["--check", "--data-root", str(tmp_path)])
        for expected in ("photos", "tickets", "backups", "exports", "logs", "licence"):
            assert (tmp_path / expected).is_dir(), expected

    def test_an_unusable_data_root_fails_cleanly_to_stderr(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Nothing is logged yet -- the log lives in the tree that failed to
        be created -- so the message must reach stderr."""
        blocker = tmp_path / "not-a-directory"
        blocker.write_text("", encoding="utf-8")

        assert main(["--check", "--data-root", str(blocker / "child")]) == 2
        assert "cannot create the data directory" in capsys.readouterr().err

    def test_the_database_is_not_created_by_startup(self, tmp_path: Path) -> None:
        """Schema creation belongs to the repository, so a database failure is
        reported as a data problem with a restore option (FR-1606)."""
        main(["--check", "--data-root", str(tmp_path)])
        assert not paths.database_file().exists()
