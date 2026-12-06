"""flow-gate take reserves its round with the reviewer protocol's marker and one attach.

The tasks binary is real and the relay inbox is a file-backed fake, so two takes, a take and
a `review record`, or an interrupted take meet in the real attach.
"""

import json
import os
import signal
import sys

import pytest

from flows.review.artifacts import bind_revision
from review_fixtures import (
    SPEC, attached, executable, file_ref, gate_entry, proc_lock_waiters, review_notes, session,
    submission, wait_until, write_input,
)


QID = "6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f"
OTHER = "0a1b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"


def gate_notes(artifact, revision, n, qid=QID, surface="phone"):
    return [f"gate: designed {artifact} — revision: {revision}; message: {qid}; surface: {surface}; round: spec {n}",
            f"review: spec round {n} — verdict: accept; findings: none; reviewer: human"]


def texts(show):
    return [note["text"] for note in show["task"]["notes"]]


def marker(show, n):
    return json.loads(attached(show, f"round-spec-{n}.json"))


def entry_state(state, qid=QID):
    return json.loads(state.read_text())["entries"][qid]["state"]


@pytest.fixture
def records_gate(scratch, project):
    """The runbook's case: the detached project's spec in the shared records home, asked
    from the code checkout by absolute path, after a gate written before the cutover."""
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    blob = scratch.git(project["records"], "hash-object", spec)
    for text in gate_notes(spec, blob, 1, qid=OTHER, surface="cli"):
        scratch.tasks(checkout, "note", task, text)
    state, env = scratch.inbox([gate_entry(task, QID, spec, blob, checkout)])
    return {**project, "blob": blob, "state": state, "env": env, "artifact": str(spec),
            "triple": {"repository": "fixture:records", "path": "fixture/docs/specs/design.md", "blob": blob}}


def test_ask_dry_run_uses_the_real_detached_inventory(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    scratch.tasks(checkout, "edit", task, "--process", "planned", "--spec", "docs/specs/design.md")
    scratch.tasks(checkout, "note", task, "gate: scoped")
    before = scratch.show(checkout, task)
    state, env = scratch.inbox([])
    inbox_before = state.read_bytes()
    result = scratch.gate(checkout, "ask", task, "designed", "--artifact", spec, "--dry-run", env=env)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == [task, "designed", scratch.git(checkout, "hash-object", spec), "designed"]
    after = scratch.show(checkout, task)
    assert before["task_revision"] == after["task_revision"]
    assert state.read_bytes() == inbox_before


def test_take_publishes_the_bundle_with_a_marker_for_the_records_file(scratch, records_gate, binding_environment):
    gate = records_gate
    result = scratch.gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"])
    assert result.returncode == 0 and result.stdout.startswith(f"accepted {QID}"), result.stderr
    show = scratch.show(gate["checkout"], gate["task"])
    expected = gate_notes(gate["artifact"], gate["blob"], 2)
    assert texts(show)[-3:] == [f"attached: round-spec-2.json ({len(attached(show, 'round-spec-2.json'))} bytes)",
                                *expected]
    assert marker(show, 2) == {"schema": 1, "kind": "round-reservation", "task": gate["task"],
                               "artifact_kind": "spec", "round": 2,
                               "writer": {"command": "flow-gate", "question": QID}, "artifact": gate["triple"]}
    bound = bind_revision(gate["task"], "spec", file_ref(gate["spec"], SPEC), gate["checkout"])
    assert {key: bound[key] for key in ("repository", "path", "blob")} == gate["triple"]
    assert entry_state(gate["state"]) == "consumed"
    again = scratch.gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"])
    assert again.returncode == 0 and again.stdout.startswith(f"accepted {QID}")
    assert texts(scratch.show(gate["checkout"], gate["task"])) == texts(show)


def test_take_of_a_relative_code_ref_marks_the_code_repository(scratch, project):
    checkout, task = project["checkout"], project["task"]
    (checkout / "docs" / "specs").mkdir(parents=True)
    (checkout / "docs" / "specs" / "design.md").write_bytes(SPEC)
    scratch.commit(checkout)
    blob = scratch.git(checkout, "hash-object", "docs/specs/design.md")
    state, env = scratch.inbox([gate_entry(task, QID, "docs/specs/design.md", blob, checkout / "docs")])
    result = scratch.gate(checkout, "take", task, QID, env=env)
    assert result.returncode == 0, result.stderr
    show = scratch.show(checkout, task)
    assert texts(show)[-2:] == gate_notes("docs/specs/design.md", blob, 1)
    assert marker(show, 1)["artifact"] == {"repository": "fixture:code", "path": "docs/specs/design.md", "blob": blob}


@pytest.mark.parametrize("through_worktree", [False, True])
def test_take_in_an_in_tree_project_marks_its_records(scratch, through_worktree):
    checkout, task = scratch.project("fixture")
    (checkout / "docs" / "specs").mkdir(parents=True, exist_ok=True)
    (checkout / "docs" / "specs" / "design.md").write_bytes(SPEC)
    scratch.commit(checkout)
    where = checkout
    if through_worktree:
        where = scratch.root / "worktree"
        scratch.git(checkout, "worktree", "add", "--quiet", "-b", "review", where)
    blob = scratch.git(where, "hash-object", "docs/specs/design.md")
    state, env = scratch.inbox([gate_entry(task, QID, "docs/specs/design.md", blob, where)])
    result = scratch.gate(where, "take", task, QID, env=env)
    assert result.returncode == 0, result.stderr
    show = scratch.show(where, task)
    assert marker(show, 1)["artifact"] == {"repository": "fixture:records", "path": "docs/specs/design.md", "blob": blob}
    assert entry_state(state) == "consumed"


def finish(process, timeout=60):
    stdout, stderr = process.communicate(timeout=timeout)
    return process.returncode, stdout, stderr


def test_two_takes_of_one_answer_publish_one_round(scratch, records_gate):
    gate = records_gate
    with scratch.prefix_lock("fixture") as lock:
        takes = [scratch.start_gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"]) for _ in range(2)]
        wait_until(lambda: len(proc_lock_waiters(lock)) == 2, "two parked attaches")
    results = [finish(process) for process in takes]
    assert [(code, out.split()[0]) for code, out, _ in results] == [(0, "accepted")] * 2, results
    show = scratch.show(gate["checkout"], gate["task"])
    assert sorted(item["name"] for item in show["files"]) == ["round-spec-2.json"]
    assert texts(show).count(gate_notes(gate["artifact"], gate["blob"], 2)[0]) == 1
    assert not any("round: spec 3" in text or "spec round 3" in text for text in texts(show))
    assert entry_state(gate["state"]) == "consumed"


def test_a_take_and_a_reviewer_take_distinct_rounds(scratch, records_gate):
    gate = records_gate
    path = write_input(scratch, submission(gate["task"], "spec", file_ref(gate["spec"], SPEC)))
    with scratch.prefix_lock("fixture") as lock:
        take = scratch.start_gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"])
        review = scratch.start_review(gate["checkout"], "record", gate["task"], path, env=scratch.reviewer(session(1)))
        wait_until(lambda: len(proc_lock_waiters(lock)) == 2, "a parked take and a parked review")
    (take_code, _, take_err), (review_code, _, review_err) = finish(take), finish(review)
    assert (take_code, review_code) == (0, 0), (take_err, review_err)
    show = scratch.show(gate["checkout"], gate["task"])
    writers = {marker(show, n)["writer"]["command"]: n for n in (2, 3)}
    assert set(writers) == {"flow-gate", "review"}
    assert f"round: spec {writers['flow-gate']}" in "\n".join(texts(show))
    assert json.loads(attached(show, f"review-spec-{writers['review']}.json"))["round"] == writers["review"]


def test_a_take_after_an_interrupted_review_records_the_round_normally(scratch, records_gate):
    gate = records_gate
    path = write_input(scratch, submission(gate["task"], "spec", file_ref(gate["spec"], SPEC)))
    with scratch.prefix_lock("fixture") as lock:
        review = scratch.start_review(gate["checkout"], "record", gate["task"], path, env=scratch.reviewer(session(1)))
        wait_until(lambda: proc_lock_waiters(lock), "the review's parked attach")
        attach, = proc_lock_waiters(lock)
        os.kill(attach, signal.SIGKILL)
        assert finish(review)[0] == 1
    result = scratch.gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"])
    assert result.returncode == 0, result.stderr
    assert marker(scratch.show(gate["checkout"], gate["task"]), 2)["writer"]["command"] == "flow-gate"


def test_a_take_interrupted_before_tasks_commits_takes_the_question_afresh(scratch, records_gate):
    gate = records_gate
    before = texts(scratch.show(gate["checkout"], gate["task"]))
    with scratch.prefix_lock("fixture") as lock:
        take = scratch.start_gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"])
        wait_until(lambda: proc_lock_waiters(lock), "the take's parked attach")
        attach, = proc_lock_waiters(lock)
        os.kill(attach, signal.SIGKILL)
        code, _, stderr = finish(take)
    assert code == 1 and "nothing consumed" in stderr
    assert texts(scratch.show(gate["checkout"], gate["task"])) == before
    assert entry_state(gate["state"]) == "answered"
    result = scratch.gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"])
    assert result.returncode == 0, result.stderr
    assert texts(scratch.show(gate["checkout"], gate["task"]))[-2:] == gate_notes(gate["artifact"], gate["blob"], 2)
    assert entry_state(gate["state"]) == "consumed"


def lost_acknowledgement_tasks(scratch):
    return executable(scratch.root / "lost-ack-tasks", f"""#!{sys.executable}
import os, signal, subprocess, sys
real = {scratch.executable!r}
args = sys.argv[1:]
if args[:1] != ["attach"]:
    os.execv(real, [real, *args])
result = subprocess.run([real, *args], capture_output=True)
if result.returncode == 0:
    os.kill(os.getppid(), signal.SIGKILL)
sys.exit(result.returncode)
""")


@pytest.mark.parametrize("pruned", [False, True])
def test_a_take_recorded_before_the_caller_heard_completes_on_rerun(scratch, records_gate, pruned):
    gate = records_gate
    lost = scratch.gate(gate["checkout"], "take", gate["task"], QID,
                        env={**gate["env"], "FLOW_GATE_TASKS": str(lost_acknowledgement_tasks(scratch))})
    assert lost.returncode == -signal.SIGKILL
    assert entry_state(gate["state"]) == "answered"
    recorded = texts(scratch.show(gate["checkout"], gate["task"]))
    assert recorded[-2:] == gate_notes(gate["artifact"], gate["blob"], 2)
    if pruned:
        gate["state"].write_text(json.dumps({"entries": {}}))
    result = scratch.gate(gate["checkout"], "take", gate["task"], QID, env=gate["env"])
    assert result.returncode == 0 and result.stdout.startswith(f"accepted {QID}"), result.stderr
    assert texts(scratch.show(gate["checkout"], gate["task"])) == recorded
    if pruned:
        assert "consume failed" in result.stderr
    else:
        assert entry_state(gate["state"]) == "consumed"


def test_changes_requested_reserves_its_round_with_the_marker(scratch, records_gate):
    gate = records_gate
    state, env = scratch.inbox([gate_entry(gate["task"], QID, gate["spec"], gate["blob"], gate["checkout"],
                                           decision="request-changes", reason="split §2")])
    result = scratch.gate(gate["checkout"], "take", gate["task"], QID, env=env)
    assert result.returncode == 3 and result.stdout.startswith(f"changes-requested {QID}"), result.stderr
    show = scratch.show(gate["checkout"], gate["task"])
    assert texts(show)[-2:] == [
        f"changes requested (message: {QID}, surface: phone, round: spec 2): split §2",
        "review: spec round 2 — verdict: revise; findings: requested 1; reviewer: human"]
    assert marker(show, 2)["writer"] == {"command": "flow-gate", "question": QID}
    assert review_notes(show, "spec")[-1].startswith("review: spec round 2")
