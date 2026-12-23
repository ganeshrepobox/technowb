"""Path resolution -- the fix for defect D13.

FR-1300 requires that all mutable data lives outside the installation
directory. The predecessor shipped its live state inside ``_internal\\data``,
so the application needed write access under ``Program Files`` and the
customer's configuration was destroyed on every reinstall.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from technowb import paths


@pytest.fixture(autouse=True)
def _restore_data_root() -> object:
    """Keep one test's override from leaking into the next."""
    original = paths._data_root_override
    yield
    paths._data_root_override = original


def test_data_root_is_not_inside_the_install_directory() -> None:
    """FR-1300 / D13: the two trees must never overlap."""
    paths._data_root_override = None
    data = paths.data_root().resolve()
    install = paths.install_root().resolve()

    assert not data.is_relative_to(install), (
        f"data root {data} is inside the install directory {install}. "
        "Mutable state must live under %PROGRAMDATA%. See defect D13."
    )


def test_data_root_uses_programdata_when_available(monkeypatch: pytest.MonkeyPatch) -> None:
    """Machine-wide, not per-user: a weighbridge cabin is a shared workstation."""
    paths._data_root_override = None
    monkeypatch.setenv("PROGRAMDATA", r"C:\TestProgramData")

    assert paths.data_root() == Path(r"C:\TestProgramData") / "technowb"


def test_data_root_falls_back_without_programdata(monkeypatch: pytest.MonkeyPatch) -> None:
    """CI containers and developer machines have no PROGRAMDATA."""
    paths._data_root_override = None
    monkeypatch.delenv("PROGRAMDATA", raising=False)

    assert paths.data_root() == Path.home() / ".technowb"


def test_set_data_root_redirects_every_derived_path(tmp_path: Path) -> None:
    """One override must move all of it, or tests leak into real data."""
    paths.set_data_root(tmp_path)

    for derived in (
        paths.database_file(),
        paths.settings_file(),
        paths.photos_dir(),
        paths.tickets_dir(),
        paths.backups_dir(),
        paths.exports_dir(),
        paths.logs_dir(),
        paths.licence_dir(),
    ):
        assert derived.is_relative_to(tmp_path), f"{derived} ignored the data-root override"


def test_ensure_data_tree_is_idempotent(tmp_path: Path) -> None:
    """Called on every startup; must not fail on the second run."""
    paths.set_data_root(tmp_path)

    paths.ensure_data_tree()
    paths.ensure_data_tree()

    assert paths.photos_dir().is_dir()
    assert paths.logs_dir().is_dir()
    assert paths.licence_dir().is_dir()


def test_ensure_data_tree_does_not_create_the_database(tmp_path: Path) -> None:
    """Schema creation belongs to the repository.

    Keeping it there means a database failure is reported as a data problem
    with a restore option (FR-1606), not swallowed as a path problem.
    """
    paths.set_data_root(tmp_path)
    paths.ensure_data_tree()

    assert not paths.database_file().exists()
