"""Runtime data files, and whether the build ships them -- defect D31.

`open_context` runs `alembic upgrade head` on every start, so the migration
scripts are as much a runtime dependency as `import alembic` is. The build
shipped no data files at all. The result:

    alembic.util.exc.CommandError: Path doesn't exist:
    'C:\\Program Files\\technowb\\migrations'

A packaged build started, logged that, and exited -- no window, no crash, no
Event Viewer entry, and `--check` passing throughout, because `import
alembic` succeeds and `--check` returns before the database is opened. It was
built, signed off, installed on another machine, and reported as "the exe
does nothing".

Every layer was correct alone. `migrations_config` resolved a sensible path,
PyInstaller bundled every import it was asked for, and `--check` verified
exactly what it claimed to. Nothing joined the runtime's idea of where its
data lives to the build's idea of what to ship. These tests are that join.
"""

from __future__ import annotations

import ast
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from technowb import paths
from technowb.app_context import migrations_config

REPO_ROOT = Path(__file__).resolve().parents[2]


def _imported_modules(script: Path) -> set[str]:
    """Every module a script imports, as written.

    Parsed rather than executed: importing a migration runs it. Both forms
    matter -- `import logging.config` and `from logging.config import
    fileConfig` need the same module bundled, and only the second is what
    `env.py` actually writes.
    """
    found: set[str] = set()
    for node in ast.walk(ast.parse(script.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.add(node.module)
    return found


@pytest.fixture(scope="module")
def build_module() -> ModuleType:
    """`build_tools/build.py`, imported from its path.

    `build_tools` is not a package, and making it one to satisfy a test
    would be the test dictating the layout. Loading the file directly keeps
    the build script a script.
    """
    spec = importlib.util.spec_from_file_location(
        "technowb_build_script", REPO_ROOT / "build_tools" / "build.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestWhereShippedFilesLive:
    def test_a_frozen_build_resolves_into_the_pyinstaller_bundle(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """`sys._MEIPASS` is `_internal`, NOT the directory holding the exe.

        This is the whole defect. Resolving beside the executable looks
        right, builds fine, and finds nothing.
        """
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert paths.resource_root() == tmp_path

    def test_running_from_source_resolves_to_the_repository_root(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)
        assert paths.resource_root() == REPO_ROOT

    def test_the_repository_root_really_holds_the_migrations(self) -> None:
        """Guards the assumption the source-mode branch is built on."""
        assert (REPO_ROOT / "alembic.ini").is_file()
        assert (REPO_ROOT / "migrations" / "env.py").is_file()
        assert sorted((REPO_ROOT / "migrations" / "versions").glob("*.py"))


class TestTheAlembicConfiguration:
    def test_it_points_at_scripts_that_exist(self) -> None:
        """The assertion whose absence let D31 ship.

        Not "the path is composed correctly" -- the old path was composed
        correctly too. This asserts the directory is really there, with at
        least one revision in it, which is what alembic needs.
        """
        location = Path(migrations_config().get_main_option("script_location") or "")
        assert location.is_dir(), f"script_location does not exist: {location}"
        assert sorted((location / "versions").glob("*.py")), f"no revisions in {location}"

    def test_it_follows_the_bundle_when_frozen(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        config = migrations_config()
        assert config.get_main_option("script_location") == str(tmp_path / "migrations")

    def test_the_database_url_is_independent_of_the_bundle(self, tmp_path: Path) -> None:
        """Data is mutable and lives under ProgramData; scripts are shipped
        and live in the bundle. Resolving both from one root would put the
        database inside Program Files -- defect D13 again."""
        database = tmp_path / "wb.db"
        url = migrations_config(database).get_main_option("sqlalchemy.url")
        assert url == f"sqlite+pysqlite:///{database}"


class TestTheStartupSelfTest:
    """`--self-test` runs the start-up sequence short of the window.

    It exists because `--check` returns before the database is opened and so
    certified a build that could not start at all. The build script runs this
    as a gate; the suite runs it too, so breaking start-up fails in seconds
    rather than at the next release.
    """

    def test_it_completes_against_a_fresh_data_root(self, tmp_path: Path) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "technowb",
                "--self-test",
                "--data-root",
                str(tmp_path / "data"),
            ],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        assert result.returncode == 0, result.stdout + result.stderr
        assert "ok -- start-up completed" in result.stdout
        assert (tmp_path / "data" / "technowb.db").is_file()

    def test_it_reports_failure_rather_than_raising(self, tmp_path: Path) -> None:
        """A build that cannot start must say so and exit non-zero, because
        that exit code is what the build gate and the installer read."""
        blocked = tmp_path / "data"
        blocked.parent.mkdir(parents=True, exist_ok=True)
        blocked.write_text("not a directory", encoding="utf-8")

        result = subprocess.run(
            [sys.executable, "-m", "technowb", "--self-test", "--data-root", str(blocked)],
            capture_output=True,
            text=True,
            check=False,
            timeout=180,
        )
        assert result.returncode != 0
        assert "Traceback" not in result.stdout


class TestTheBuildShipsThem:
    """Reading `build.py` as data. Running it proves it builds; nothing
    proved it shipped what the application reads."""

    def test_the_migrations_are_declared_as_data(self, build_module: ModuleType) -> None:
        sources = {source for source, _ in build_module.DATA_FILES}
        assert "alembic.ini" in sources
        assert "migrations" in sources

    def test_every_declared_source_exists(self, build_module: ModuleType) -> None:
        """An `--add-data` entry for a path that is not there is silent:
        PyInstaller warns and the build succeeds."""
        for source, _ in build_module.DATA_FILES:
            assert (REPO_ROOT / source).exists(), f"declared but missing: {source}"

    def test_the_post_build_check_covers_the_scripts(self, build_module: ModuleType) -> None:
        required = set(build_module.REQUIRED_BUNDLED_DATA)
        assert "alembic.ini" in required
        assert "migrations/versions" in required

    def test_every_import_in_the_migrations_is_declared(self, build_module: ModuleType) -> None:
        """Read the migration scripts and require each import to be declared.

        PyInstaller analyses imports from the entry point. The migration
        scripts ship as *data*, and data is not analysed, so nothing they
        import is collected. `env.py` imports `logging.config`; the build
        that finally shipped the scripts then died on
        `ModuleNotFoundError: No module named 'logging.config'`.

        Declaring a module already collected elsewhere costs nothing, so the
        rule is absolute rather than a judgement call: anything imported in
        `migrations/` is listed. A new migration importing something new
        fails here, in a second, rather than on a cabin PC.
        """
        declared = set(build_module.HIDDEN_IMPORTS)
        scripts = [
            *(REPO_ROOT / "migrations").glob("*.py"),
            *(REPO_ROOT / "migrations" / "versions").glob("*.py"),
        ]
        assert scripts, "no migration scripts found -- the glob is wrong"

        undeclared: dict[str, set[str]] = {}
        for script in scripts:
            for module in _imported_modules(script):
                if module != "__future__" and module not in declared:
                    undeclared.setdefault(script.name, set()).add(module)

        assert not undeclared, (
            "imported by a migration script but not in HIDDEN_IMPORTS, so "
            f"PyInstaller will not bundle it: {undeclared}"
        )

    def test_what_the_runtime_resolves_is_what_the_build_ships(
        self, build_module: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """The join, stated once.

        Point `resource_root` at an empty directory, lay out only what
        `DATA_FILES` says the bundle will contain, and require that alembic's
        configured script_location lands inside it. If either side moves, this
        fails here rather than on a customer's machine.
        """
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        for _, destination in build_module.DATA_FILES:
            (tmp_path / destination).mkdir(parents=True, exist_ok=True)

        location = Path(migrations_config().get_main_option("script_location") or "")
        assert tmp_path in location.parents or location == tmp_path
        assert location.is_dir(), (
            f"the build ships {[d for _, d in build_module.DATA_FILES]} "
            f"but the runtime looks in {location}"
        )
