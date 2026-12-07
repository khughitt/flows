"""Derive a task's flow state from its record and the covered tree.

flow-state <id> [--json] [--no-git]    state of one task
flow-state fingerprint [--index|--head] covered-tree hash of the current repo
flow-state check [<id>] "<note>"       judge a note, with a state prediction when given the task ID

Exit codes: 0 consistent (check: a well-formed gate or outcome note), 1 error
(check: a deferred finding's owner could not be read), 2 usage, 3 the gate
record is broken (<id>: the task is inconsistent, its full result still printed;
check: the proposed gate cannot apply, the note is malformed, a verified gate lacks its tree or verdict, a
deferred finding names no open owner, or an outcome note does not match its
shape), 4 check: the note is neither a gate nor an outcome note.

The machine is docs/flow-machine.md; the gate
grammar is flow/gate-notes.md, with its corpus beside it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from flows import gate_state

__all__ = ["DirtySubmodule", "OwnerLookupError", "PLAN_BASE_HEAD", "WhereError",
           "check_note", "excluded", "fingerprint", "git", "main", "plan_base", "render", "state_of"]

EXCLUDED = ("tasks", "docs/specs", "docs/plans")
PLAN_BASE_HEAD = "plan base:"
PLAN_BASE_RE = re.compile(r"plan base: ([0-9a-f]{40})(?: (refs/heads/[^\s]+))?")
OPEN_STATUSES = ("idea", "todo", "blocked", "doing", "shelved")
NOT_FOUND_KINDS = ("task_not_found", "unresolvable_id")


def plan_base(text: str) -> tuple[str, str | None] | None:
    """Read the fork commit and integration branch. Older records supply only the fork."""
    t = text.strip()
    if not t.startswith(PLAN_BASE_HEAD):
        return None
    m = PLAN_BASE_RE.fullmatch(t)
    if m is None:
        raise gate_state.Malformed("plan base: expected fork commit and optional refs/heads/ branch")
    ref = m.group(2)
    if ref and subprocess.run(["git", "check-ref-format", ref], capture_output=True).returncode:
        raise gate_state.Malformed("plan base: invalid integration branch ref")
    return m.group(1), ref


class OwnerLookupError(Exception):
    """A deferred finding's owner could not be read: an operational error, never a pass."""


def _tasks_json(args: list[str], what: str) -> tuple[dict | None, str | None]:
    """(answer, None) from a `tasks` read through FLOW_STATE_TASKS, or (None, detail) when it
    answers task_not_found or unresolvable_id; any other failure raises OwnerLookupError naming
    `what`."""
    exe = os.environ.get("FLOW_STATE_TASKS", "tasks")
    try:
        r = subprocess.run([exe, *args], text=True, capture_output=True)
    except OSError as e:
        raise OwnerLookupError(f"{what} could not run ({exe}): {e}")
    raw = r.stdout.strip() or r.stderr.strip()
    try:
        answer = json.loads(raw)
    except ValueError:
        answer = None
    if r.returncode != 0:
        error = answer.get("error") if isinstance(answer, dict) else None
        if isinstance(error, dict) and error.get("kind") in NOT_FOUND_KINDS:
            return None, str(error.get("detail") or error["kind"])
        raise OwnerLookupError(f"{what} failed: {raw[:200]}")
    if not isinstance(answer, dict):
        raise OwnerLookupError(f"{what} gave an unreadable answer: {raw[:200]}")
    return answer, None


def _status_of(answer: dict, what: str) -> str:
    try:
        status = answer["task"]["status"]
        if not isinstance(status, str):
            raise TypeError(f"status is {status!r}")
    except (KeyError, TypeError) as e:
        raise OwnerLookupError(f"{what} gave an unreadable answer ({e}): {json.dumps(answer)[:200]}")
    return status


def task_status(task_id: str) -> tuple[str | None, str]:
    """(status, detail) of the owner, read with `tasks show` in the current checkout and in the
    registered checkout `tasks root` names: an in-tree project's task worktree holds its own
    copy of the records, which lacks a task filed on the main checkout after the branch was cut
    and can hold an old open copy of one closed there since. The status is the first copy's
    that is not open, else the first copy's. Status None when no copy is found (task_not_found
    or unresolvable_id, which also covers a project absent on this host), with `tasks`' own
    detail so the refusal names the cause."""
    here_what = f"tasks show {task_id}"
    here, missing = _tasks_json(["show", "--json", task_id], here_what)
    copies = [] if here is None else [_status_of(here, here_what)]
    located, _ = _tasks_json(["root", task_id], f"tasks root {task_id}")
    if located is not None:
        root = located.get("root")
        if not isinstance(root, str) or not root:
            raise OwnerLookupError(f"tasks root {task_id} gave an unreadable answer: {json.dumps(located)[:200]}")
        there_what = f"tasks show {task_id} (in {root})"
        there, _ = _tasks_json(["-C", root, "show", "--json", task_id], there_what)
        if there is not None:
            copies.append(_status_of(there, there_what))
        elif not copies:
            missing = f"{missing}, and no task in its registered checkout {root}"
    if not copies:
        return None, missing
    return next((s for s in copies if s not in OPEN_STATUSES), copies[0]), ""


def check_owners(verdict: gate_state.Verdict) -> tuple[int, str] | None:
    """A refusal for a deferred finding without an open owner, or None. Every finding's shape
    is judged before any task is read; each owner is read once, in order."""
    owners: list[str] = []
    for f in verdict.findings:
        if f.disposition != "deferred":
            continue
        owner, rest = gate_state.deferred_owner(f)
        if owner is None:
            return 3, "malformed: deferred finding without owner"
        if not rest:
            return 3, "malformed: empty finding text"
        owners.append(owner)
    for owner in dict.fromkeys(owners):
        status, detail = task_status(owner)
        if status is None:
            return 3, f"malformed: deferred finding owner not open: {owner} not found ({detail})"
        if status not in OPEN_STATUSES:
            return 3, f"malformed: deferred finding owner not open: {owner} {status}"
    return None


def check_note(text: str) -> tuple[int, str]:
    """Judge a note about to be written: (exit code, line). Stricter than the derivation,
    which still accepts older implementing and verified notes. A deferred finding's
    owner is read through FLOW_STATE_TASKS; a failed read raises OwnerLookupError."""
    p = gate_state.parse_note(text)
    if p.kind == "not-a-gate":
        try:
            if plan_base(text) is not None:
                return 0, "plan base"
        except gate_state.Malformed as e:
            return 3, f"malformed: {e}"
        o = gate_state.outcome_note(text)
        if o is None:
            return 4, "not a gate"
        shape, ok = o
        return (0, f"outcome {shape}") if ok else (3, f"malformed: outcome {shape}: does not match its shape")
    if p.kind == "malformed":
        return 3, f"malformed: {p.why}"
    if p.state == "implementing" and (not p.detail or p.detail.startswith(("—", "-"))):
        marker = gate_state.BACK_EDGE_RE.match(p.detail)
        if not marker or marker[1] != "reopened":
            return 3, "malformed: implementing gate requires a worktree first (gate: implementing <worktree>)"
    if p.state == "verified":
        lacks = ([] if p.tree else ["verified gate without tree:<hash>"]) + (
            [] if p.verdict else ["verified gate without a verdict (checks:, review:, reviewer:)"])
        if lacks:
            return 3, "malformed: " + "; ".join(lacks)
        refusal = check_owners(p.verdict)
        if refusal:
            return refusal
    return 0, f"gate {p.state}"


# --- covered tree -----------------------------------------------------------

class DirtySubmodule(Exception):
    def __init__(self, paths: list[str]):
        super().__init__("dirty submodule: " + ", ".join(paths))
        self.paths = paths


def git(repo: Path, *args: str, env: dict | None = None) -> str:
    return subprocess.run(["git", *args], cwd=repo, check=True, text=True,
                          capture_output=True, env=env).stdout.strip()


def dirty_submodules(repo: Path) -> list[str]:
    out = git(repo, "status", "--porcelain=2", "--ignore-submodules=none")
    dirty = []
    for line in out.splitlines():
        parts = line.split(" ")
        if parts[0] not in ("1", "2"):
            continue
        sub = parts[2]  # "N..." for a file, "S<c><m><u>" for a submodule
        if sub.startswith("S") and ("M" in sub[2:] or "U" in sub[2:]):
            dirty.append(parts[-1] if parts[0] == "1" else parts[-1].split("\t")[0])
    return dirty


class WhereError(Exception):
    pass


def excluded(repo: Path) -> tuple[str, ...]:
    """The bookkeeping paths the fingerprint leaves out: the task records and working
    documents an in-tree project keeps beside its code. A detached or linked project keeps
    them elsewhere, so whatever lives at those paths in its code tree is the repository's
    own content and is covered. `tasks where` names the project's kind; a path under no
    project keeps the exclusions, and its failure stops the fingerprint."""
    exe = os.environ.get("FLOW_STATE_TASKS", "tasks")
    try:
        r = subprocess.run([exe, "where", str(repo), "--json"], text=True, capture_output=True)
    except OSError as e:
        raise WhereError(f"tasks where could not run ({exe}): {e}")
    if r.returncode != 0:
        raise WhereError(f"tasks where {repo} failed: {r.stderr.strip() or r.stdout.strip()}")
    try:
        project = json.loads(r.stdout)["project"]
        kind = None if project is None else project["kind"]
        if kind not in (None, "in-tree", "detached", "linked"):
            raise TypeError(f"kind is {kind!r}, not in-tree, detached or linked")
    except (ValueError, KeyError, TypeError) as e:
        raise WhereError(f"tasks where {repo} gave an unreadable answer ({e}): {r.stdout.strip()[:200]}")
    return EXCLUDED if kind in (None, "in-tree") else ()


def fingerprint(repo: Path, mode: str = "worktree") -> str:
    if mode not in ("worktree", "index", "head"):
        raise ValueError(mode)
    if mode != "head":
        dirty = dirty_submodules(repo)
        if dirty:
            raise DirtySubmodule(dirty)
    git_dir = Path(git(repo, "rev-parse", "--git-dir"))
    if not git_dir.is_absolute():
        git_dir = repo / git_dir
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        if mode == "head":
            git(repo, "read-tree", "HEAD", env=env)
        else:
            shutil.copy(git_dir / "index", index)
            if mode == "worktree":
                git(repo, "add", "-A", env=env)
        paths = excluded(repo)
        if paths:
            git(repo, "rm", "-r", "-q", "-f", "--cached", "--ignore-unmatch", "--", *paths, env=env)
        return git(repo, "write-tree", env=env)


# --- CLI --------------------------------------------------------------------

def tasks_show(task_id: str) -> dict:
    exe = os.environ.get("FLOW_STATE_TASKS", "tasks")
    try:
        r = subprocess.run([exe, "show", "--json", task_id], text=True, capture_output=True)
        if r.returncode != 0:
            detail = r.stdout.strip() or r.stderr.strip()
            raise SystemExit(f"flow-state: tasks show {task_id} failed: {detail}")
        show = json.loads(r.stdout)
        gate_state.snapshot_record(show, task_id)
        return show
    except (OSError, ValueError) as error:
        raise SystemExit(f"flow-state: tasks show {task_id}: {error}") from error


def repo_root(cwd: Path) -> Path | None:
    r = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, text=True, capture_output=True)
    return Path(r.stdout.strip()) if r.returncode == 0 else None


def state_of(task_id: str, use_git: bool, *, write_inputs: bool = False) -> dict:
    show = tasks_show(task_id)
    child_shows = {c["id"]: tasks_show(c["id"]) for c in show.get("children") or []}
    children = [child["task"] for child in child_shows.values()]
    d = gate_state.derive(show, children)
    covered = None
    root = repo_root(Path.cwd()) if use_git else None
    if root is not None and d.state == "verified":
        try:
            covered = fingerprint(root)
        except (DirtySubmodule, WhereError) as e:
            raise SystemExit(f"flow-state: {e}")
        d = gate_state.apply_worktree(d, covered)
    result = {
        "id": task_id, "state": d.state, "inconsistent": d.inconsistent,
        "note": d.note, "verified_tree": d.verified_tree, "covered_tree": covered,
        "verdict": d.verdict, "malformed": list(d.malformed),
        "passed_scoped": gate_state.passed_scoped(show["task"]),
    }
    if write_inputs:
        if show["task"]["id"] != task_id or any(child["task"]["id"] != id for id, child in child_shows.items()):
            raise SystemExit("flow-state: write inputs must use canonical task ids")
        result["write_inputs"] = {
            "task_revision": show.get("task_revision"),
            "child_revisions": {id: child.get("task_revision") for id, child in child_shows.items()},
            "child_closure_problems": gate_state.child_closure_problems(children),
        }
    return result


def render(result: dict) -> str:
    extras = [x for x in (
        result["note"],
        result.get("verdict"),
        f"inconsistent: {result['inconsistent']}" if result["inconsistent"] else None,
    ) if x]
    return result["state"] + (f" ({'; '.join(extras)})" if extras else "")


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0
    if argv[0] == "fingerprint":
        rest = argv[1:]
        if not rest:
            mode = "worktree"
        elif len(rest) == 1 and rest[0] in ("--index", "--head"):
            mode = "index" if rest[0] == "--index" else "head"
        else:
            print("flow-state: usage: flow-state fingerprint [--index|--head]", file=sys.stderr)
            return 2
        root = repo_root(Path.cwd())
        if root is None:
            print("flow-state: not inside a git repository", file=sys.stderr)
            return 1
        try:
            print(fingerprint(root, mode))
        except (DirtySubmodule, WhereError) as e:
            print(f"flow-state: {e}", file=sys.stderr)
            return 1
        return 0
    if argv[0] == "check":
        if len(argv) not in (2, 3):
            print('flow-state: usage: flow-state check [<id>] "<note>"', file=sys.stderr)
            return 2
        try:
            code, line = check_note(argv[-1])
            if code == 0 and len(argv) == 3 and gate_state.parse_note(argv[-1]).kind == "gate":
                show = tasks_show(argv[1])
                children = [tasks_show(child_id)["task"] for child_id in gate_state.child_ids(show)]
                prediction = gate_state.project_gate(show, children, [argv[-1]])
                if prediction.inconsistent:
                    code, line = 3, f"{show['task']['id']}: {prediction.inconsistent}"
                else:
                    line = prediction.state
        except SystemExit as e:
            print(e, file=sys.stderr)
            return 1
        except (OwnerLookupError, ValueError) as e:
            print(f"flow-state: {e}", file=sys.stderr)
            return 1
        print(line)
        return code
    ids = [a for a in argv if not a.startswith("--")]
    if not ids:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    task_id = ids[0]
    as_json = "--json" in argv
    use_git = "--no-git" not in argv
    try:
        result = state_of(task_id, use_git, write_inputs="--write-inputs" in argv)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(result) if as_json else render(result))
    return 3 if result["inconsistent"] else 0
