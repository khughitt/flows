"""Real processes race for one round and recover from interrupted publication.

Each case runs `bin/review` as separate processes against the real tasks binary. Holding the
isolated project's mutation lock parks every writer inside `tasks attach`, so the test
releases them together or interrupts one there. Upstream tests cover interruptions inside
the storage transaction itself.
"""

from hashlib import sha256
import json
import os
import signal
import sys

import pytest

from review_fixtures import (
    ROUTES_FILE, SPEC, attached, executable, file_ref, pointer_of, proc_lock_waiters, review_notes,
    session, submission, tree_of, wait_until, write_input,
)


def finish(process, timeout=60):
    stdout, stderr = process.communicate(timeout=timeout)
    return process.returncode, stdout, stderr


def released_together(scratch, project, runs, *record_args):
    """Start every (input, env) run while the lock is held, wait until each attach is parked
    on it, then release them at once."""
    with scratch.prefix_lock("fixture") as lock:
        processes = [scratch.start_review(project["checkout"], "record", project["task"], path, *record_args, env=env)
                     for path, env in runs]
        wait_until(lambda: len(proc_lock_waiters(lock)) == len(runs), f"{len(runs)} parked attaches")
    return [finish(process) for process in processes]


def test_simultaneous_identical_calls_publish_one_round(scratch, project):
    path = write_input(scratch, submission(project["task"], "spec", file_ref(project["spec"], SPEC)))
    env = scratch.reviewer(session(1))
    first, second = released_together(scratch, project, [(path, env), (path, env)])
    assert first[0] == second[0] == 0, (first[2], second[2])
    assert pointer_of(first[1]) == pointer_of(second[1])
    assert sorted(line.split()[0] for line in (first[1].splitlines()[0], second[1].splitlines()[0])) == [
        "already", "recorded"]
    show = scratch.show(project["checkout"], project["task"])
    assert len(review_notes(show)) == 1
    digest = pointer_of(first[1]).split("sha256:")[1]
    assert digest == sha256(attached(show, "review-spec-1.json")).hexdigest()
    assert sorted(item["name"] for item in show["files"]) == [
        "review-spec-1.json", "review-spec-1.md", "round-spec-1.json"]


def test_simultaneous_relayed_writes_retry_the_same_locator(scratch, project):
    commit = scratch.git(project["checkout"], "rev-parse", "HEAD")
    path = write_input(scratch, submission(project["task"], "impl", {"commit": commit}))
    env = scratch.reviewer()
    first, second = released_together(scratch, project, [(path, env), (path, env)],
                                     "--relayed-from", "conversation://fixture#review-1")
    assert first[0] == second[0] == 0, (first[2], second[2])
    assert pointer_of(first[1]) == pointer_of(second[1])
    assert len(review_notes(scratch.show(project["checkout"], project["task"]))) == 1


def test_different_reviews_take_successive_rounds_with_their_own_notes(scratch, project):
    document = submission(project["task"], "spec", file_ref(project["spec"], SPEC))
    runs = [(write_input(scratch, document, "a.json"), scratch.reviewer(session(1))),
            (write_input(scratch, {**document, "verdict": "accept", "findings": []}, "b.json"),
             scratch.reviewer(session(2)))]
    results = released_together(scratch, project, runs)
    assert [code for code, _, _ in results] == [0, 0], [err for _, _, err in results]
    show = scratch.show(project["checkout"], project["task"])
    assert sorted(note.split(" — ")[0] for note in review_notes(show)) == [
        "review: spec round 1", "review: spec round 2"]
    for n in (1, 2):
        record = json.loads(attached(show, f"review-spec-{n}.json"))
        verdict = "accept" if record["reviewer"]["session"].endswith(session(2)) else "revise"
        assert record["verdict"] == verdict
        assert f"review: spec round {n} — verdict: {verdict};" in "\n".join(review_notes(show))
        marker = json.loads(attached(show, f"round-spec-{n}.json"))
        assert marker["writer"]["session"] == record["reviewer"]["session"]


def test_two_sessions_with_identical_input_get_distinct_addresses(scratch, project):
    path = write_input(scratch, submission(project["task"], "spec", file_ref(project["spec"], SPEC)))
    first = scratch.review(project["checkout"], "record", project["task"], path, env=scratch.reviewer(session(1)))
    second = scratch.review(project["checkout"], "record", project["task"], path, env=scratch.reviewer(session(2)))
    assert first.returncode == second.returncode == 0, (first.stderr, second.stderr)
    assert first.stdout.splitlines()[0] == f"recorded {project['task']} spec 1"
    assert second.stdout.splitlines()[0] == f"recorded {project['task']} spec 2"
    assert pointer_of(first.stdout).split("sha256:")[1] != pointer_of(second.stdout).split("sha256:")[1]


def competing_tasks(scratch):
    """A tasks executable that lets another writer take the round just before each attach."""
    return executable(scratch.root / "competing-tasks", f"""#!{sys.executable}
import os, subprocess, sys, tempfile
real = {scratch.executable!r}
args = sys.argv[1:]
if args[:1] == ["attach"]:
    with tempfile.TemporaryDirectory() as directory:
        competitor = os.path.join(directory, os.path.basename(args[2]))
        with open(competitor, "w") as handle:
            handle.write('{{"schema": 1, "kind": "round-reservation", "writer": {{"command": "other"}}}}\\n')
        subprocess.run([real, "attach", args[1], competitor, "--json"], check=True, capture_output=True)
os.execv(real, [real, *args])
""")


def test_three_contended_attempts_exhaust_and_name_the_round(scratch, project):
    env = {**scratch.reviewer(session(1)), "FLOW_GATE_TASKS": str(competing_tasks(scratch))}
    path = write_input(scratch, submission(project["task"], "spec", file_ref(project["spec"], SPEC)))
    refused = scratch.review(project["checkout"], "record", project["task"], path, env=env)
    assert refused.returncode == 1
    assert "spec round 3" in refused.stderr and "3 times" in refused.stderr
    show = scratch.show(project["checkout"], project["task"])
    assert review_notes(show) == []
    assert sorted(item["name"] for item in show["files"]) == [f"round-spec-{n}.json" for n in (1, 2, 3)]


def test_a_projection_that_fails_validation_writes_nothing(scratch, project):
    bad = {"verified": True, "agent": "codex/bad model", "harness": "codex", "model": "bad model",
           "effort": None, "effortReason": "not-recorded", "reason": None, "source": {"nearest": "codex"}}
    path = write_input(scratch, submission(project["task"], "spec", file_ref(project["spec"], SPEC)))
    refused = scratch.review(project["checkout"], "record", project["task"], path,
                             env=scratch.reviewer(session(1), answer=bad))
    assert refused.returncode == 1 and "flow-state check" in refused.stderr
    assert scratch.show(project["checkout"], project["task"]).get("files", []) == []


def test_an_attach_interrupted_before_tasks_commits_records_nothing(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    path = write_input(scratch, submission(task, "spec", file_ref(spec, SPEC)))
    with scratch.prefix_lock("fixture") as lock:
        process = scratch.start_review(checkout, "record", task, path, env=scratch.reviewer(session(1)))
        wait_until(lambda: proc_lock_waiters(lock), "the attach parked on the lock")
        attach, = proc_lock_waiters(lock)
        os.kill(attach, signal.SIGKILL)
        code, _, stderr = finish(process)
    assert code == 1 and "rerun the same command" in stderr
    show = scratch.show(checkout, task)
    assert show.get("files", []) == [] and review_notes(show) == []

    other = scratch.review(checkout, "record", task, path, env=scratch.reviewer(session(2)))
    assert other.returncode == 0, other.stderr
    record = json.loads(attached(scratch.show(checkout, task), "review-spec-1.json"))
    assert record["reviewer"]["session"] == f"codex:{session(2)}"

    spec.write_bytes(SPEC + b"Edited after the interruption.\n")
    rerun = scratch.review(checkout, "record", task, path, env=scratch.reviewer(session(1)))
    assert rerun.returncode == 1
    assert "never recorded" in rerun.stderr and ROUTES_FILE in rerun.stderr
    assert len(review_notes(scratch.show(checkout, task))) == 1


def lost_acknowledgement_tasks(scratch):
    """A tasks executable whose attach succeeds, after which the caller dies unanswered."""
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


@pytest.mark.parametrize("kind", ["spec", "impl"])
def test_a_round_recorded_before_the_caller_heard_is_found_by_its_rerun(scratch, project, kind):
    checkout, task = project["checkout"], project["task"]
    ref = file_ref(project["spec"], SPEC) if kind == "spec" else {"tree": tree_of(scratch, checkout)}
    path = write_input(scratch, submission(task, kind, ref))
    reviewer = scratch.reviewer(session(1))
    lost = scratch.review(checkout, "record", task, path,
                          env={**reviewer, "FLOW_GATE_TASKS": str(lost_acknowledgement_tasks(scratch))})
    assert lost.returncode == -signal.SIGKILL and lost.stdout == ""
    show = scratch.show(checkout, task)
    assert len(review_notes(show, kind)) == 1
    stored = attached(show, f"review-{kind}-1.json")

    if kind == "spec":
        project["spec"].write_bytes(SPEC + b"Edited after review.\n")
    else:
        (checkout / "fix.py").write_text("print('fixed')\n")
    rerun = scratch.review(checkout, "record", task, path, env=reviewer)
    assert rerun.returncode == 0, rerun.stderr
    assert rerun.stdout.splitlines()[0] == f"already recorded {task} {kind} 1"
    assert pointer_of(rerun.stdout) == f"files:review-{kind}-1.json sha256:{sha256(stored).hexdigest()}"

    fresh_ref = file_ref(project["spec"], project["spec"].read_bytes()) if kind == "spec" else {
        "tree": tree_of(scratch, checkout)}
    other = scratch.review(checkout, "record", task, write_input(scratch, submission(task, kind, fresh_ref), "b.json"),
                           env=scratch.reviewer(session(2)))
    assert other.returncode == 0, other.stderr
    assert other.stdout.splitlines()[0] == f"recorded {task} {kind} 2"
    assert len(review_notes(scratch.show(checkout, task), kind)) == 2
