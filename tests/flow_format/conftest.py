"""Fixtures for the flow format's tests: a rendered sample and copies of the shipped flow directories."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from flow_samples import DISCUSS, ROOT, build_sample


def git_env(ceiling: Path) -> dict[str, str]:
    """Isolated environment for fixture git calls: no inherited GIT_* or host config."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CEILING_DIRECTORIES": str(ceiling.resolve()),
        "GIT_AUTHOR_NAME": "fixture",
        "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
        "GIT_COMMITTER_NAME": "fixture",
        "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
    })
    return env


def run_git(repo: Path, *args: str, ceiling: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo,
        env=git_env(ceiling),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=True,
    )


def init_flow_repo(repo: Path, ceiling: Path) -> Path:
    """Initialize a fixture git repository and assert its boundary before any write."""
    repo.mkdir(parents=True, exist_ok=True)
    run_git(repo, "init", "-q", "-b", "main", ceiling=ceiling)
    toplevel = Path(run_git(repo, "rev-parse", "--show-toplevel", ceiling=ceiling).stdout.strip()).resolve()
    git_dir = Path(run_git(repo, "rev-parse", "--absolute-git-dir", ceiling=ceiling).stdout.strip()).resolve()
    assert toplevel == repo.resolve()
    assert git_dir.is_relative_to(repo.resolve())
    return repo


@pytest.fixture
def sample(tmp_path) -> Path:
    """A rendered flow directory without a profile that passes its check."""
    return build_sample(tmp_path)


@pytest.fixture
def discuss(tmp_path) -> Path:
    """The committed discussion flow directory (profile `discussion`), copied outside git."""
    return Path(shutil.copytree(DISCUSS, tmp_path / "discuss"))


@pytest.fixture
def discuss_repo(tmp_path) -> Path:
    """The committed discussion flow directory inside an isolated git fixture with HEAD committed."""
    repo = init_flow_repo(tmp_path / "repo", tmp_path)
    flow_dir = Path(shutil.copytree(DISCUSS, repo / "discuss"))
    run_git(repo, "add", "discuss", ceiling=tmp_path)
    run_git(repo, "commit", "-q", "-m", "initial discuss flow", ceiling=tmp_path)
    return flow_dir


@pytest.fixture
def task_flow(tmp_path) -> Path:
    """The committed task flow directory, copied for mutation."""
    return shutil.copytree(ROOT / "skills" / "flow", tmp_path / "flow")
