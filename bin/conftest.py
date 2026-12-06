import os
from pathlib import Path
import subprocess

import pytest


@pytest.fixture
def isolated_process_env(tmp_path, monkeypatch):
    """Only opted-in modules use this environment, including in-process tool calls."""
    home = tmp_path / "process-home"
    home.mkdir()
    env = {
        "PATH": os.environ["PATH"], "HOME": str(home),
        "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        "RELAY_INSTALL_ROOT": os.environ.get("RELAY_INSTALL_ROOT", str(Path.home() / ".local/share/relay")),
    }
    monkeypatch.setattr(os, "environ", env)
    original_run = subprocess.run

    def run(*args, **kwargs):
        # pytest adds its own keys after fixture setup; forward only tool inputs.
        child_env = {key: os.environ[key] for key in (
            "PATH", "HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM", "RELAY_INSTALL_ROOT",
            "USER", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "TASKS_SESSION", "TASKS_SESSION_PID",
            "TASKS_FORMAT", "GIT_CEILING_DIRECTORIES",
            "FAKE_STATE", "FLOW_GATE_TASKS", "FLOW_STATE_TASKS", "FLOW_GATE_RELAY", "FLOW_GATE_AGENT",
            "CLAUDE_CODE_SESSION_ID", "CODEX_THREAD_ID",
        ) if key in os.environ}
        if kwargs.get("env") is None:
            kwargs["env"] = child_env
        if "input" not in kwargs:   # a call that feeds input owns its stdin
            kwargs.setdefault("stdin", subprocess.DEVNULL)
        kwargs.setdefault("capture_output", True)
        kwargs.setdefault("text", True)
        kwargs.setdefault("timeout", 10)
        return original_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    return env


@pytest.fixture
def check_git_checkout(isolated_process_env):
    """A submodule owns a worktree but keeps its Git directory in the parent fixture."""
    def check(path, owner):
        def resolve(flag):
            result = subprocess.run(["git", "rev-parse", flag], cwd=path, check=True)
            return Path(result.stdout.strip()).resolve()

        assert resolve("--show-toplevel") == path.resolve()
        assert resolve("--absolute-git-dir").is_relative_to(owner.resolve())

    return check


@pytest.fixture
def init_git_repo(tmp_path, isolated_process_env, check_git_checkout):
    """Create a new fixture checkout and verify its boundaries before configuring it."""
    isolated_process_env.update(USER="fixture", GIT_CEILING_DIRECTORIES=str(tmp_path))

    def init(path):
        assert path.resolve().is_relative_to(tmp_path.resolve())
        path.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=path, check=True)
        check_git_checkout(path, path)
        for key, value in (("user.name", "fixture"), ("user.email", "fixture@example.invalid")):
            subprocess.run(["git", "config", "--local", key, value], cwd=path, check=True)
        return path

    return init
