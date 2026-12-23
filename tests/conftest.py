"""Shared pytest fixtures.

The autouse fixture here is the important one: it guarantees no test can
write into the machine's real data directory. A test suite that quietly
mutates `%PROGRAMDATA%\\technowb` would be destroying the operator's live
weighment records.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from technowb import paths


@pytest.fixture(autouse=True)
def isolated_data_root(tmp_path: Path) -> Iterator[Path]:
    """Point every path lookup at a per-test temporary directory.

    Autouse and unconditional. Tests that specifically exercise path
    resolution override this themselves -- see tests/unit/test_paths.py.
    """
    original = paths._data_root_override
    paths.set_data_root(tmp_path)
    try:
        yield tmp_path
    finally:
        paths._data_root_override = original


@pytest.fixture
def data_tree(isolated_data_root: Path) -> Path:
    """An isolated data root with the directory tree already created."""
    paths.ensure_data_tree()
    return isolated_data_root
