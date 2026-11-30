"""The sibling flow-state judge, run as a command so its parser stays authoritative."""

import json
import os
from pathlib import Path
import subprocess

from flows import task_records

__all__ = ["FLOW_STATE", "FlowStateError", "check_note", "fingerprint", "evaluated"]

FLOW_STATE = Path(__file__).resolve().parents[2] / "bin" / "flow-state"


class FlowStateError(RuntimeError):
    """flow-state could not judge the request."""


def _environment():
    env = dict(os.environ)
    if "FLOW_GATE_TASKS" in env:
        env.setdefault("FLOW_STATE_TASKS", env["FLOW_GATE_TASKS"])
    return env


def _run(cwd, *args):
    try:
        return subprocess.run([str(FLOW_STATE), *args], cwd=cwd, capture_output=True, text=True,
                              env=_environment(), stdin=subprocess.DEVNULL)
    except OSError as error:
        raise FlowStateError(f"cannot run {FLOW_STATE}: {error.strerror}") from error


def fingerprint(checkout: Path) -> str:
    """The covered-tree hash of the checkout's working tree."""
    result = _run(checkout, "fingerprint")
    if result.returncode:
        raise FlowStateError(f"flow-state fingerprint in {checkout}: {result.stderr.strip()}")
    return result.stdout.strip()


def check_note(text: str) -> tuple[int, str]:
    """flow-state's judgement of a note before it is written: (exit status, answer line)."""
    result = _run(None, "check", text)
    if result.returncode == 1:
        raise FlowStateError(f"flow-state check could not judge the note: {result.stderr.strip()}")
    return result.returncode, result.stdout.strip()

def evaluated(show: dict) -> tuple[dict, task_records.WriteRevisions]:
    """The gate state and guarded write inputs, from one derivation."""
    task_id = show["task"]["id"]
    result = _run(None, task_id, "--json", "--no-git", "--write-inputs")
    if result.returncode not in (0, 3):
        raise FlowStateError(f"flow-state {task_id}: {result.stderr.strip()}")
    try:
        state = json.loads(result.stdout)
        inputs = state["write_inputs"]
    except (ValueError, KeyError) as error:
        raise FlowStateError(f"flow-state {task_id} returned invalid JSON") from error
    return state, task_records.write_revisions(show, inputs)
