"""Fixtures shared by the review tests: fake executables, lock observation and submissions."""

from hashlib import sha256
import json
from pathlib import Path
import sys
import time


REPO = Path(__file__).resolve().parents[2]
REVIEW = REPO / "bin" / "review"
FLOW_STATE = REPO / "bin" / "flow-state"
FLOW_GATE = REPO / "bin" / "flow-gate"
CODEX_THREAD = "019a0000-0000-7000-8000-00000000000a"
VERIFIED = {
    "verified": True, "agent": "codex/gpt-6.2-astra@xhigh", "harness": "codex",
    "model": "gpt-6.2-astra", "effort": "xhigh", "effortReason": None, "reason": None,
    "source": {"thread": CODEX_THREAD, "nearest": "codex", "rollout": "/rollout.jsonl"},
}


def executable(path, text):
    path.write_text(text)
    path.chmod(0o755)
    return path


def fake_relay(path, answer, *, delay=0.0, code=0):
    """A relay whose `model` answer, delay and exit status the test chooses."""
    return executable(path, f"""#!{sys.executable}
import json, sys, time
time.sleep({delay!r})
if {code!r}:
    print(json.dumps({{"error": {{"kind": "model_failed", "detail": "fixture failure"}}}}), file=sys.stderr)
    sys.exit({code!r})
print(json.dumps({answer!r}))
""")


def fake_inbox(path, state):
    """A relay inbox serving `show` and `take` for the gate entries saved in `state`."""
    return executable(path, f"""#!{sys.executable}
import json, sys
from pathlib import Path
state = Path({str(state)!r})
args = [a for a in sys.argv[1:] if a != "--json"]
data = json.loads(state.read_text())
entry = data["entries"].get(args[2]) if args[:1] == ["inbox"] and len(args) > 2 else None
if entry is None:
    print(json.dumps({{"error": {{"kind": "inbox_failed", "detail": "NOT_FOUND: no entry"}}}}), file=sys.stderr)
    sys.exit(1)
if args[1] == "take" and entry["state"] in ("answered", "undeliverable"):
    entry["state"] = "consumed"
    state.write_text(json.dumps(data))
elif args[1] not in ("show", "take"):
    print(json.dumps({{"error": {{"kind": "inbox_failed", "detail": "USAGE: show or take"}}}}), file=sys.stderr)
    sys.exit(2)
print(json.dumps({{"entry": entry}}))
""")


def gate_entry(task, qid, artifact, revision, cwd, *, gate="designed", decision="accept", reason="",
               surface="phone"):
    """An answered relay entry for a typed gate question, as flow-gate take reads it."""
    question = {
        "schema": 1, "id": qid, "kind": "question", "correlationId": qid,
        "from": {"kind": "agent", "agentId": "codex:asker"}, "to": {"kind": "user"}, "createdAt": 1000,
        "context": {"project": task.split("-")[0], "taskId": task, "cwd": str(cwd)},
        "body": {"class": "artifact-review", "expiresAt": 2000, "native": None,
                 "artifact": {"ref": str(artifact), "revision": revision}, "supersedes": None,
                 "items": [{"id": "decision", "header": gate}, {"id": "reason", "header": "reason"}]},
    }
    answer = {"schema": 1, "kind": "answer", "correlationId": qid, "createdAt": 1500,
              "body": {"surface": surface, "outcome": "answered", "artifactRevision": revision,
                       "values": {"decision": {"type": "choice", "optionIds": [decision]},
                                  "reason": {"type": "text", "text": reason}}}}
    return {"schema": 1, "id": qid, "kind": "question", "question": question, "state": "answered",
            "answer": answer}


def proc_lock_waiters(path):
    """Process ids blocked in flock on the file at path, read from /proc/locks."""
    inode = path.stat().st_ino
    waiters = set()
    for line in Path("/proc/locks").read_text().splitlines():
        fields = line.split()
        if "->" in fields and fields[-3].rsplit(":", 1)[-1] == str(inode):
            waiters.add(int(fields[-4]))
    return waiters


def wait_until(predicate, what, timeout=30.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {timeout} s waiting for {what}")
        time.sleep(0.05)


def review_notes(show, kind=None):
    head = f"review: {kind} " if kind else "review: "
    return [note["text"] for note in show["task"]["notes"] if note["text"].startswith(head)]


def attached(show, name):
    path, = (Path(item["path"]) for item in show["files"] if item["name"] == name)
    return path.read_bytes()


def pointer_of(stdout):
    line, = (line for line in stdout.splitlines() if line.startswith("files:review-"))
    return line


# --- review submissions -----------------------------------------------------------------

SPEC = b"# Design\n\nThe reviewed draft.\n"
PLAN = b"# Plan\n\n### Task 1: Build\n"
ROUTES_FILE = "pin the reviewed revision by commit, or review the current revision"
ROUTES_PINNED = "correct the pinned commit and path so they name the"
ROUTES_TREE = "rerun from a checkout whose flow-state fingerprint matches the reviewed tree"
ROUTES_DECIDED_TREE = ("record the decisions from a checkout whose flow-state fingerprint matches that tree, or "
                       "omit `revision` when the event names no correction in the tree")
ROUTES_SECONDARY = "name a commit that is present in that project's registered code repository"


def session(n):
    return f"019a0000-0000-7000-8000-{n:012x}"


def findings():
    return [
        {"id": "N1", "severity": "important", "kind": "defect", "title": "Retry loses a round",
         "location": ["§3"], "body": "A lost response, with a comma; and a semicolon.",
         "reason": "The second call would publish again."},
        {"id": "N2", "severity": "important", "kind": "decision", "title": "When to freeze names?",
         "body": "The deadline affects **planning**.",
         "decision": {"decider": "user", "question": "When must names be settled?",
                      "options": [{"id": "A", "text": "Before planning"},
                                  {"id": "B", "text": "Before the base freeze"}],
                      "recommendation": {"option": "B", "reason": "The mapping holds names only."}}},
        {"id": "M1", "severity": "minor", "kind": "defect", "title": "Typo", "body": "Spelling."},
    ]


def submission(task, kind, ref, **fields):
    return {
        "schema": 1, "kind": "review-record", "task": task,
        "artifact": {"kind": kind, "ref": ref},
        "basis": [{"label": "code read", "repo": "fixture", "commit": "a" * 40}],
        "verdict": "revise", "summary": "Read the whole draft.\n\nRan no tests.",
        "findings": findings(),
        "prior": [{"ref": "1/C1", "status": "resolved", "method": "read"},
                  {"ref": "1/C2", "status": "open", "method": "executed", "note": "Still fails."}],
        "prior_scope": "both checked",
        "consequences": ["Planning can start."], "limits": ["Ran no tests."],
        "reviewer_claim": {"stamp": "claude-code/claude-fable-5-2", "effort": "high",
                           "basis": "this session's setting"},
        **fields,
    }


def relayed_record(task, tree, commit, *, source="conversation://fixture#review-1"):
    """A complete stored relayed acceptance for exercising readers without the writer."""
    return {
        **submission(task, "impl", {"tree": tree}, verdict="accept", findings=[], prior=[]),
        "round": 1,
        "input_sha256": "c" * 64,
        "recorded": {"at": "2026-12-07T20:00:00Z", "mode": "relayed",
                     "recorder": {"harness": "none", "source": "fixture", "binding": "none"},
                     "relay": {"source": source, "commit": commit}},
        "reviewer": {"harness": "none", "label": "none", "limit": "Relayed review, author identity unobserved."},
    }


def file_ref(path, data, **extra):
    return {"path": str(path), "sha256": sha256(data).hexdigest(), **extra}


def tree_of(scratch, checkout):
    return scratch.run(checkout, FLOW_STATE, "fingerprint").stdout.strip()


def pinned_work(scratch, checkout, task):
    """One substantive Git diff, acceptance check, role and rubric for either route."""
    code = checkout / "counter.py"
    code.write_text("def next_value(value):\n    return value\n")
    base = scratch.commit(checkout)
    code.write_text("def next_value(value):\n    return value + 1\n")
    tree = tree_of(scratch, checkout)
    diff = scratch.run(checkout, "git", "diff", "--no-ext-diff", "--no-textconv", "--binary",
                       base, tree, "--").stdout.encode()
    assert b"+    return value + 1" in diff
    packet = {
        "packet": b"Acceptance: return the successor.\nCheck: next_value(2) == 3.\n\n" + diff,
        "rubric": b"Verify the arithmetic and the check output.\n",
        "role": b"Read the change and provide the implementation verdict.\n",
    }
    work = {"source": task, "tree": tree, "repository": str(checkout), "invocation": "attended-fixture",
            "base": base, "kindRev": "1" * 64, "flowRev": "2" * 64, "authorityRef": "attended",
            "requiredReads": ["packet.md", "rubric.md", "role.md"]}
    for name, data in packet.items():
        path = scratch.root / f"{name}.md"
        path.write_bytes(data)
        work[name] = file_ref(path, data)
    return {"tree": tree, "work": work, "diff_sha256": sha256(diff).hexdigest()}


def secondary_project(scratch, project, prefix="data"):
    """A second registered project beside the fixture one, sharing its records repository."""
    checkout, _ = scratch.project(prefix, records=project["records"])
    return checkout


def secondary_commit(scratch, checkout, text):
    """One committed change in a secondary project: its submitted entry and covered tree."""
    (checkout / "consumer.py").write_text(text)
    commit = scratch.commit(checkout)
    return ({"repository": f"{checkout.name}:code", "commit": commit},
            scratch.git(checkout, "rev-parse", f"{commit}^{{tree}}"))


def write_input(scratch, document, name="review.json"):
    path = scratch.root / "inputs" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(document, ensure_ascii=False))
    return path


def ref_for(scratch, project, kind):
    if kind == "impl":
        return {"tree": tree_of(scratch, project["checkout"])}
    path = project[kind]
    return file_ref(path, path.read_bytes())


# --- recorded reviews and decisions ------------------------------------------------------

HUMAN = {"words": "B, please.", "session": "codex:0000aaaa", "at": "2026-11-22T12:00:00Z"}


def record(scratch, project, kind="spec", ref=None, env=None, name="review.json", **fields):
    ref = ref or (file_ref(project["spec"], project["spec"].read_bytes()) if kind != "impl"
                  else {"tree": tree_of(scratch, project["checkout"])})
    path = write_input(scratch, submission(project["task"], kind, ref, **fields), name)
    result = scratch.review(project["checkout"], "record", project["task"], path, env=env)
    assert result.returncode == 0, result.stderr
    return pointer_of(result.stdout).split("sha256:")[1]


def decisions(project, kind, n, digest, events):
    return {"schema": 1, "kind": "review-decisions",
            "review": {"task": project["task"], "kind": kind, "round": n, "record_sha256": digest},
            "events": events}


def decide(scratch, project, kind, n, document, name="decisions.json", env=None):
    return scratch.review(project["checkout"], "decide", project["task"], kind, n,
                          write_input(scratch, document, name), env=env)


def notes(scratch, project):
    return [note["text"] for note in scratch.show(project["checkout"], project["task"])["task"]["notes"]]


# --- delegated settlements ----------------------------------------------------------------

GRANT = "fixture note 2026-12-06T10:00:00Z"
RECORDER = {"harness": "codex", "session": "codex:fixture", "source": "fixture", "binding": "none"}


def delegated(**fields):
    """A reviewer's settlement under GRANT, given in a peer message unless fields say otherwise."""
    return {"decider": "reviewer", "grant": GRANT, "message": "conversation://peer", "at": "2026-12-06T10:20:00Z",
            **fields}


def bound_ref(scratch, project, path=None):
    """A records file revision as `review decide` stores it: repository-relative and bound."""
    path = path or project["spec"]
    data = path.read_bytes()
    return {**file_ref(path, data), "path": path.relative_to(project["records"]).as_posix(),
            "repository": "fixture:records", "blob": scratch.git(project["records"], "hash-object", path)}


def attach_decisions(scratch, project, kind, n, digest, events, number):
    """A stored decisions set attached by hand: the forms `review decide` does not write yet,
    shaped as it would publish them."""
    from flows.review.contracts import encode, validate_stored_decisions
    document = {**decisions(project, kind, n, digest, events),
                "recorded": {"at": "2026-12-06T12:00:00Z", "recorder": RECORDER},
                "input_sha256": sha256(json.dumps(events).encode()).hexdigest()}
    validate_stored_decisions(document)
    path = scratch.root / "hand" / f"review-{kind}-{n}-decisions-{number}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(encode(document))
    scratch.tasks(project["checkout"], "attach", project["task"], str(path))
    return document


def open_decision(scratch, project, kind, *pin, text=None):
    """A tasks named decision on the fixture task; its UUID."""
    result = scratch.tasks(project["checkout"], "decision", "open", project["task"], "--kind", kind,
                           "--origin", "workflow", "--text", text or f"Settle this {kind}?", *pin)
    return result["decision"]["id"]


def answer(scratch, project, decision, flag, text):
    """The user's answer to a named decision; the resolution's time."""
    result = scratch.tasks(project["checkout"], "decision", "answer", project["task"], decision, flag, text)
    return result["resolution"]["at"]
