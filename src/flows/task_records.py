"""Read task records and publish review files through the tasks CLI."""

from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess

__all__ = ["TasksError", "append_note", "attach_round", "records_directory", "show", "write_revisions", "WriteRevisions"]


class TasksError(RuntimeError):
    """A tasks command failed; `kind` is tasks' typed error kind when it gave one."""

    def __init__(self, kind: str, detail: str):
        super().__init__(f"tasks {kind}: {detail}")
        self.kind = kind
        self.detail = detail


def _run(*args: str) -> dict:
    executable = os.environ.get("FLOW_GATE_TASKS", "tasks")
    try:
        result = subprocess.run([executable, *args, "--json"], capture_output=True, text=True,
                                stdin=subprocess.DEVNULL)
    except OSError as error:
        raise TasksError("unavailable", f"cannot run {executable}: {error.strerror}; "
                                        "set FLOW_GATE_TASKS to the executable") from error
    if result.returncode:
        try:
            error = json.loads(result.stderr or result.stdout)["error"]
            raise TasksError(str(error["kind"]), str(error.get("detail", "")))
        except (ValueError, KeyError, TypeError):
            pass
        detail = (result.stderr or result.stdout).strip() or f"exit status {result.returncode}"
        raise TasksError("failed", f"{args[0]}: {detail}")
    try:
        return json.loads(result.stdout)
    except ValueError as error:
        raise TasksError("unreadable", f"{args[0]} returned invalid JSON: {error}") from error


def show(task_id: str) -> dict:
    """One complete `tasks show` response, including the task's live files."""
    return _run("show", task_id)


def _revision(value: object) -> str:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise TasksError("unavailable", "designated review writes require a Tasks build with task_revision")
    return value


@dataclass(frozen=True)
class WriteRevisions:
    task: str
    children: str

    def flags(self) -> list[str]:
        return ["--expect-task-revision", self.task, "--expect-task-children-revision", self.children]


def write_revisions(show: dict, inputs: dict) -> WriteRevisions:
    """Guard the exact task and direct-child views the judge evaluated."""
    target = _revision(show.get("task_revision"))
    if _revision(inputs["task_revision"]) != target:
        raise TasksError("task_revision_mismatch", "task changed during evaluation; reevaluate before writing")
    children = inputs["child_revisions"]
    if set(children) != {child["id"] for child in show.get("children", [])}:
        raise TasksError("task_children_revision_mismatch", "direct children changed during evaluation")
    lines = [f"{task_id} {_revision(children[task_id])}\n" for task_id in sorted(children)]
    return WriteRevisions(target, sha256("".join(lines).encode("ascii")).hexdigest())


def attach_round(task_id: str, files: list[Path], notes: list[str], *, revisions: WriteRevisions | None = None) -> None:
    """Publish the files and the caller's notes in one atomic attach (tasks-604a06)."""
    args = ["attach", task_id, *map(str, files)]
    for note in notes:
        args += ["--note", note]
    if revisions is not None:
        args += revisions.flags()
    _run(*args, "--stamp")


def append_note(task_id: str, note: str, *, revisions: WriteRevisions, parent_revision: str | None = None) -> None:
    """Guard all task records the writer used to authorize this note."""
    flags = revisions.flags()
    if parent_revision is not None:
        flags.extend(["--expect-task-parent-revision", _revision(parent_revision)])
    _run("note", task_id, note, "--stamp", *flags)


def records_directory(task_id: str) -> Path:
    """Resolve the registered records directory of a task's project."""
    prefix = task_id.rsplit("-", 1)[0]
    rows = _run("resolve", prefix).get("results", [])
    if len(rows) != 1 or rows[0].get("status") != "resolved" or not rows[0].get("records"):
        raise TasksError("unresolved", f"cannot resolve the records directory for {task_id}")
    return Path(rows[0]["records"])
