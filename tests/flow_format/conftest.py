"""Fixtures for the flow format's tests: a rendered sample flow and a copy of the discussion example."""

import shutil
from pathlib import Path

import pytest

from flow_samples import DISCUSS, build_sample


@pytest.fixture
def sample(tmp_path) -> Path:
    """A rendered flow directory without a profile that passes its check."""
    return build_sample(tmp_path)


@pytest.fixture
def discuss(tmp_path) -> Path:
    """The committed discussion flow directory (profile `discussion`), copied."""
    return Path(shutil.copytree(DISCUSS, tmp_path / "discuss"))
