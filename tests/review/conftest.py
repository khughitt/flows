"""Isolated projects for reviews that exercise Git and the real tasks CLI."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from review_fixtures import CODEX_THREAD, FLOW_GATE, PLAN, REVIEW, SPEC, VERIFIED, fake_inbox, fake_relay


class Scratch:
    def __init__(self, root, executable):
        self.root = root
        self.executable = executable
        home = root / "home"
        home.mkdir()
        self.env = {
            "PATH": os.environ["PATH"],
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / "config"),
            "XDG_STATE_HOME": str(home / "state"),
            "XDG_DATA_HOME": str(home / "data"),
            "XDG_CACHE_HOME": str(home / "cache"),
            "USER": "fixture",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CEILING_DIRECTORIES": str(root.parent),
            "GIT_AUTHOR_NAME": "Fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "Fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
            "TASKS_SESSION": "review-fixture",
            "CODEX_THREAD_ID": "review-fixture",
            "TASKS_FORMAT": "json",
        }

    def run(self, cwd, *args, check=True, env=None):
        result = subprocess.run(args, cwd=cwd, env=self.env if env is None else env,
                                capture_output=True, text=True)
        if check:
            assert result.returncode == 0, result.stderr or result.stdout
        return result

    def git(self, checkout, *args):
        result = self.run(checkout, "git", "-c", "core.hooksPath=/dev/null", *args)
        return result.stdout.strip()

    def repository(self, name):
        checkout = self.root / name
        checkout.mkdir()
        assert self.run(checkout, "git", "rev-parse", "--git-dir", check=False).returncode != 0
        self.git(checkout, "init", "--quiet")
        assert Path(self.git(checkout, "rev-parse", "--show-toplevel")) == checkout
        git_dir = Path(self.git(checkout, "rev-parse", "--absolute-git-dir"))
        assert git_dir.resolve().is_relative_to(checkout)
        return checkout

    def commit(self, checkout):
        self.git(checkout, "add", "-A")
        self.git(checkout, "commit", "--allow-empty", "--quiet", "-m", "Fixture")
        return self.git(checkout, "rev-parse", "HEAD")

    def tasks(self, checkout, *args):
        return json.loads(self.run(checkout, self.executable, *args).stdout)

    def project(self, prefix, *, records=None):
        checkout = self.repository(prefix)
        self.commit(checkout)
        extra = ["--records", str(records)] if records is not None else []
        self.tasks(checkout, "init", "--prefix", prefix, *extra)
        task_id = self.tasks(checkout, "add", "Review fixture", "--process", "direct")["id"]
        return checkout, task_id

    def reviewer(self, session=CODEX_THREAD, answer=None, **relay):
        """The environment of a Codex reviewer whose relay answers with `answer`."""
        name = f"relay-{len(list(self.root.glob('relay-*')))}"
        answer = answer if answer is not None else {
            **VERIFIED, "source": {**VERIFIED["source"], "thread": session}}
        return {**self.env, "CODEX_THREAD_ID": session, "TASKS_SESSION": session,
                "FLOW_GATE_TASKS": self.executable,
                "FLOW_GATE_RELAY": str(fake_relay(self.root / name, answer, **relay))}

    def review(self, cwd, *args, env=None):
        return subprocess.run([sys.executable, REVIEW, *map(str, args)], cwd=cwd,
                              env=env or self.reviewer(), capture_output=True, text=True)

    def start_review(self, cwd, *args, env):
        return subprocess.Popen([sys.executable, REVIEW, *map(str, args)], cwd=cwd, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def inbox(self, entries):
        """The environment of a flow-gate run whose relay serves these gate entries."""
        state = self.root / f"inbox-{len(list(self.root.glob('inbox-*')))}.json"
        state.write_text(json.dumps({"entries": {entry["id"]: entry for entry in entries}}))
        relay = fake_inbox(self.root / f"{state.stem}-relay", state)
        return state, {**self.env, "FLOW_GATE_TASKS": self.executable, "FLOW_STATE_TASKS": self.executable,
                       "FLOW_GATE_RELAY": str(relay)}

    def gate(self, cwd, *args, env):
        return subprocess.run([sys.executable, FLOW_GATE, *map(str, args)], cwd=cwd, env=env,
                              capture_output=True, text=True)

    def start_gate(self, cwd, *args, env):
        return subprocess.Popen([sys.executable, FLOW_GATE, *map(str, args)], cwd=cwd, env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def lock_path(self, prefix):
        return Path(self.env["XDG_STATE_HOME"]) / "tasks" / "claims" / f"{prefix}.lock"

    @contextmanager
    def prefix_lock(self, prefix):
        """Hold the project's tasks mutation lock, as a concurrent writer would."""
        path = self.lock_path(prefix)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield path
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def show(self, checkout, task_id):
        return self.tasks(checkout, "show", task_id)


@pytest.fixture
def scratch(tmp_path):
    executable = shutil.which(os.environ.get("FLOW_GATE_TASKS", "tasks"))
    assert executable, "Install the pinned tasks test dependency or set FLOW_GATE_TASKS"
    return Scratch(tmp_path.resolve(), str(Path(executable).resolve()))


@pytest.fixture
def binding_environment(scratch, monkeypatch):
    # Production adapters inherit the caller's environment. Run them under the same
    # allowlist as the explicit fixture subprocesses.
    for name in tuple(os.environ):
        monkeypatch.delenv(name)
    for name, value in scratch.env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("FLOW_GATE_TASKS", scratch.executable)


@pytest.fixture
def project(scratch):
    records = scratch.repository("records")
    scratch.commit(records)
    checkout, task = scratch.project("fixture", records=records)
    docs = records / "fixture" / "docs"
    (docs / "specs").mkdir(parents=True, exist_ok=True)
    (docs / "plans").mkdir(exist_ok=True)
    (docs / "specs" / "design.md").write_bytes(SPEC)
    (docs / "plans" / "plan.md").write_bytes(PLAN)
    scratch.commit(records)
    return {"checkout": checkout, "records": records, "task": task,
            "spec": docs / "specs" / "design.md", "plan": docs / "plans" / "plan.md"}
