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
