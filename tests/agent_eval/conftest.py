"""Shared fixtures for agent-eval tests.

pytest's basetemp is `.pytest_tmp` inside the repository (pyproject addopts), but the live tools refuse to write
records, logs and results inside the repository. `tmp_path` here is a fresh folder in the system temp directory,
so those tools can be tested as they run.
"""

import shutil
import tempfile
from pathlib import Path

import pytest


@pytest.fixture
def tmp_path():
    path = Path(tempfile.mkdtemp(prefix="aether-test-")).resolve()
    yield path
    shutil.rmtree(path, ignore_errors=True)
