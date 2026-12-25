"""The Inno Setup script, read as data -- NFR-501, NFR-502.

The installer is the least-tested part of any desktop product and the only
part every customer runs. Compiling it proves the syntax; nothing proves the
decisions. These assertions are the decisions.

The one that prompted the file: the script shipped `..\\docs\\*` into the
install directory. `docs/` is the engineering specification -- requirements,
defect register, tech-stack rationale -- and `AS-IS-BEHAVIOUR.md` quotes the
predecessor's live configuration verbatim, camera password included. Every
customer's install would have carried another site's RTSP credentials in a
text file under Program Files. The installer compiled perfectly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ISS = Path(__file__).resolve().parents[2] / "build_tools" / "installer.iss"


@pytest.fixture(scope="module")
def script() -> str:
    return ISS.read_text(encoding="utf-8")


def _directives(script: str) -> list[str]:
    """Only the lines that do something -- comments start with `;`."""
    return [
        line.strip()
        for line in script.splitlines()
        if line.strip() and not line.strip().startswith(";")
    ]


class TestNothingInternalIsShipped:
    def test_the_engineering_docs_are_not_installed(self, script: str) -> None:
        """The leak this file exists for. A customer gets software, not the
        specification -- and certainly not another site's camera password."""
        for line in _directives(script):
            assert "docs" not in line.lower(), f"docs are being shipped again: {line}"

    def test_the_source_tree_is_not_installed(self, script: str) -> None:
        """Only the built bundle ships. `src\\` would put the licence check's
        own source beside the executable."""
        for line in _directives(script):
            if line.startswith("Source:"):
                assert "dist" in line, f"a Source outside dist\\: {line}"


class TestDataSurvives:
    def test_customer_data_lives_outside_the_install_directory(self, script: str) -> None:
        """FR-1300, defect D13. The predecessor kept its live state inside
        its install folder, so it needed write access under Program Files and
        destroyed the configuration on every reinstall."""
        assert "{commonappdata}" in script
        for line in _directives(script):
            if line.startswith("Name:") and "Permissions:" in line:
                assert "{commonappdata}" in line

    def test_uninstall_does_not_remove_the_data(self, script: str) -> None:
        """NFR-502 and the law: a weighment register is a legal record for
        seven years (FR-1212). Removing the software must never remove it."""
        assert "[UninstallDelete]" not in script
        for line in _directives(script):
            assert "commonappdata" not in line or not line.startswith("Type:")

    def test_an_upgrade_is_recognised_rather_than_assumed(self, script: str) -> None:
        assert "InitializeSetup" in script
        assert "DisplayVersion" in script


class TestItVerifiesItself:
    def test_the_dependency_check_runs_during_installation(self, script: str) -> None:
        """Defect D30: the predecessor shipped a build whose Reports window
        failed because a dependency was missing and nothing checked. Running
        `--check` at install time means a bad bundle is caught on the
        customer's machine before they ever press Save."""
        assert "--check" in script, "the installer does not run --check"
        assert "procedure VerifyInstallation" in script
        assert "ssPostInstall" in script

    def test_the_check_result_is_acted_on(self, script: str) -> None:
        """The reason it is in [Code] and not in [Run].

        A [Run] entry waits for the process and then discards its exit code.
        It looked like a gate for weeks and could not have reported a single
        failure."""
        assert "ResultCode <> 0" in script, "the exit code is not examined"
        assert "mbCriticalError" in script, "a failure is not reported to the installer"
        for line in _directives(script):
            if line.startswith("Filename:"):
                assert (
                    "--check" not in line
                ), "--check is back in [Run], where its result is thrown away"


class TestItIsAPerMachineInstall:
    def test_it_requires_admin(self, script: str) -> None:
        """A weighbridge cabin is a shared workstation. A per-user install
        would silently split the ticket series between operator logins."""
        assert "PrivilegesRequired=admin" in script

    def test_it_installs_into_program_files(self, script: str) -> None:
        assert "DefaultDirName={autopf}" in script

    def test_the_app_id_is_fixed(self, script: str) -> None:
        """Inno Setup identifies an upgrade by AppId. Change it and every
        customer gets a second, parallel installation."""
        assert "AppId={{8E3C1F42-6B5A-4D21-9F7C-TECHNOWB0001}" in script

    def test_the_version_comes_from_the_build(self, script: str) -> None:
        """`build.py` passes /DMyAppVersion from pyproject.toml, so the
        installer cannot claim a version the bundle does not have."""
        assert "#ifndef MyAppVersion" in script
        assert "OutputBaseFilename=technowb-setup-{#MyAppVersion}" in script
