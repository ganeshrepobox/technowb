"""The data tree, and the installer that has to grant access to it.

Three things have to agree about where this application writes, and they are
written in three different languages:

* `paths.ensure_data_tree` creates the directories at start-up,
* `build_tools/installer.iss` grants the operators write access to them by
  name, and
* every caller that opens a file has to use one of them.

When they disagree the failure is invisible in development and total on a
customer's machine. Running from a checkout, everything is under the
developer's own profile and writable; under a per-machine install the data
tree is in ProgramData, where a standard user may write only to the
directories the installer named. A folder invented at a call site is
therefore created happily on this machine and refused on theirs.

That is not hypothetical. `main_window` passed `data_root() / "slips"` as
the slip folder while `paths` declared `tickets/` and the installer granted
`tickets/`. On a real install a standard operator would have saved a ticket
and never received a slip. Found by writing this file.
"""

from __future__ import annotations

import re
from pathlib import Path

from technowb import paths

ISS = Path(__file__).resolve().parents[2] / "build_tools" / "installer.iss"

#: The directories the application writes to, by their name under the data
#: root. `licence` is here even though licensing is out of v1.0 scope: the
#: installer grants it, so this list must account for it or the comparison
#: below is one-sided.
EXPECTED = {"photos", "tickets", "backups", "exports", "logs", "licence"}


def _installer_dirs() -> dict[str, str]:
    """The `[Dirs]` section, as {name under the data root: flags}."""
    text = ISS.read_text(encoding="utf-8")
    section = text.split("[Dirs]", 1)[1].split("[Icons]", 1)[0]
    found: dict[str, str] = {}
    for line in section.splitlines():
        match = re.search(r'Name:\s*"\{commonappdata\}\\\{#MyAppName\}(?:\\([^"]+))?"', line)
        if match:
            found[match.group(1) or ""] = line
    return found


class TestTheTreeIsCreated:
    def test_every_declared_directory_exists_after_setup(self, tmp_path: Path) -> None:
        paths.set_data_root(tmp_path)
        paths.ensure_data_tree()
        for name in EXPECTED:
            assert (tmp_path / name).is_dir(), f"{name} was not created"

    def test_calling_it_twice_is_harmless(self, tmp_path: Path) -> None:
        """It runs on every start, including the second one."""
        paths.set_data_root(tmp_path)
        paths.ensure_data_tree()
        paths.ensure_data_tree()
        assert paths.logs_dir().is_dir()

    def test_the_accessors_and_the_tree_agree(self, tmp_path: Path) -> None:
        """A `*_dir()` accessor nothing creates is a path that works in
        development and fails on a customer's machine."""
        paths.set_data_root(tmp_path)
        paths.ensure_data_tree()
        accessors = {
            paths.photos_dir(),
            paths.tickets_dir(),
            paths.backups_dir(),
            paths.exports_dir(),
            paths.logs_dir(),
            paths.licence_dir(),
        }
        for directory in accessors:
            assert directory.is_dir(), f"{directory.name} has an accessor but is not created"


class TestTheInstallerGrantsThem:
    def test_the_installer_names_every_directory(self) -> None:
        """FR-1300. Without the grant a standard user cannot save a ticket --
        and the predecessor's answer to that was to live inside Program Files
        and demand admin (defect D13)."""
        granted = set(_installer_dirs()) - {""}
        assert granted == EXPECTED, (
            "installer.iss and the data tree disagree. Granted but not created: "
            f"{sorted(granted - EXPECTED)}; created but not granted: "
            f"{sorted(EXPECTED - granted)}"
        )

    def test_each_one_is_writable_by_the_operators(self) -> None:
        for name, line in _installer_dirs().items():
            assert "users-modify" in line, f"{name or 'the data root'} is not operator-writable"

    def test_the_data_root_itself_is_granted(self) -> None:
        """The database and settings.json sit directly in it."""
        assert "" in _installer_dirs()


class TestNothingWritesOutsideTheTree:
    def test_the_slip_folder_is_one_the_installer_granted(self) -> None:
        """The specific defect this file was written for.

        Asserted against the string in the window rather than against
        behaviour, because the behaviour only differs under a per-machine
        install with a standard user -- which is every customer and no
        developer.
        """
        window = (
            Path(__file__).resolve().parents[2] / "src" / "technowb" / "ui" / "main_window.py"
        ).read_text(encoding="utf-8")
        assert "slips_dir=paths.tickets_dir()" in window
        assert 'data_root() / "slips"' not in window

    def test_the_diagnostics_bundle_is_written_where_exports_go(self) -> None:
        """NFR-700's bundle has to be somewhere the operator can reach it and
        a standard user can write to."""
        source = (
            Path(__file__).resolve().parents[2] / "src" / "technowb" / "app_context.py"
        ).read_text(encoding="utf-8")
        assert "output_dir=paths.exports_dir()" in source
