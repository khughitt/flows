"""An attended review occurrence is serialized with the real tracker and verified gate."""

from hashlib import sha256
import json
import socket
import sys

import pytest

from review_fixtures import attached, executable, pinned_work, record, session, submission, tree_of, write_input


@pytest.fixture
def occurrence(scratch, project):
    return prepare_occurrence(scratch, project)


def prepare_occurrence(scratch, project, *, planned=False):
    checkout, task = project["checkout"], project["task"]
    scratch.tasks(checkout, "start", task)
    if planned:
        scratch.tasks(checkout, "edit", task, "--process", "planned", "--plan", "docs/plans/plan.md")
        scratch.tasks(checkout, "note", task, "gate: planned docs/plans/plan.md")
        child = scratch.tasks(checkout, "add", "Completed step", "--process", "direct", "--parent", task)["id"]
        project["child"] = child
        scratch.tasks(checkout, "start", child)
        child_gate = f"gate: verified tree:{'a' * 40} — checks: fixture; review: none; reviewer: codex"
        scratch.tasks(checkout, "note", child, child_gate)
        scratch.tasks(checkout, "note", child, "retro: fixture completed")
        scratch.tasks(checkout, "done", child)
    else:
        scratch.tasks(checkout, "note", task, "gate: implementing .worktrees/fixture")
    work = pinned_work(scratch, checkout, task)
    record(scratch, project, "impl", env=scratch.reviewer(session(1)), verdict="accept", findings=[])
    policy = scratch.root / "review-dispatch.json"
    pin = {"host": socket.gethostname(), "occurrence": "verify-1", "admit": True}
    policy.write_text(json.dumps({task: pin}))
    request = {"occurrence": "verify-1", "selector": "native", **work, "session": f"codex:{session(2)}"}
    env = {**scratch.reviewer(session(2)), "FLOW_REVIEW_DISPATCH_POLICY": str(policy)}
    return checkout, task, request, policy, pin, env


def open_slot(scratch, checkout, task, request, env):
    path = write_input(scratch, request, "dispatch.json")
    result = scratch.review(checkout, "dispatch", "open", task, path, env=env)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def test_identical_opens_share_one_slot_and_reserve_no_round(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    path = write_input(scratch, request, "dispatch.json")
    second = scratch.root / "second"
    scratch.git(checkout, "worktree", "add", "--detach", str(second))
    (second / "counter.py").write_bytes((checkout / "counter.py").read_bytes())
    one = scratch.start_review(checkout, "dispatch", "open", task, path, env=env)
    two = scratch.start_review(second, "dispatch", "open", task, path, env=env)
    results = []
    for process in (one, two):
        out, err = process.communicate(timeout=20)
        assert process.returncode == 0, err
        results.append(json.loads(out))
    assert results[0]["key"] == results[1]["key"]
    show = scratch.show(checkout, task)
    assert json.loads(attached(show, "dispatch-slot-1.json"))["key"] == results[0]["key"]
    names = {item["name"] for item in show["files"]}
    assert "dispatch-slot-2.json" not in names
    assert "round-impl-2.json" not in names


def test_unresolved_occurrence_blocks_plain_review_and_verified_gate(scratch, project, occurrence):
    checkout, task, request, _, _, env = occurrence
    open_slot(scratch, checkout, task, request, env)
    path = write_input(scratch, submission(task, "impl", {"tree": request["tree"]},
                                           verdict="accept", findings=[]))
    result = scratch.review(checkout, "record", task, path, env=env)
    assert result.returncode == 1 and "outstanding dispatch" in result.stderr
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
    assert gate.returncode == 1 and "outstanding dispatch" in gate.stderr
    show = scratch.show(checkout, task)
    assert "round-impl-2.json" not in {item["name"] for item in show["files"]}
    assert not any(note["text"].startswith("gate: verified ") for note in show["task"]["notes"])


def test_outstanding_dispatch_blocks_relayed_replay_and_admission(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    commit = scratch.git(checkout, "rev-parse", "HEAD")
    path = write_input(scratch, submission(task, "impl", {"commit": commit}, verdict="accept", findings=[]))
    args = ("record", task, path, "--relayed-from")
    source = "conversation://fixture#review-1"
    recorded = scratch.review(checkout, *args, source, env=env)
    assert recorded.returncode == 0, recorded.stderr
    open_slot(scratch, checkout, task, request, env)
    before = scratch.show(checkout, task)["task_revision"]
    for locator in (source, "conversation://fixture#review-2"):
        result = scratch.review(checkout, *args, locator, env=env)
        assert result.returncode == 1 and "outstanding dispatch" in result.stderr, result.stderr
    assert scratch.show(checkout, task)["task_revision"] == before


def test_other_host_refuses_native_writes_before_slot_visibility(scratch, occurrence):
    checkout, task, _, policy, pin, env = occurrence
    policy.write_text(json.dumps({task: {**pin, "host": "other-host"}}))
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
    assert gate.returncode == 1 and "designated host" in gate.stderr
    policy.write_text("{}")
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
    assert gate.returncode == 0, gate.stderr


def bound_input(scratch, checkout, task):
    document = submission(task, "impl", {"tree": tree_of(scratch, checkout)}, verdict="accept", findings=[])
    return write_input(scratch, document, "bound-review.json")


def test_bound_publication_replays_receipt_after_closure_and_tree_change(scratch, occurrence):
    checkout, task, request, policy, pin, env = occurrence
    slot = open_slot(scratch, checkout, task, request, env)
    path = bound_input(scratch, checkout, task)
    args = ("record", task, path, "--dispatch-key", slot["key"])
    policy.write_text(json.dumps({task: {**pin, "admit": False}}))
    wrong = scratch.review(checkout, *args, env={**scratch.reviewer(session(3)),
                           "FLOW_REVIEW_DISPATCH_POLICY": str(policy)})
    assert wrong.returncode == 1 and "origin" in wrong.stderr
    result = scratch.review(checkout, *args, env=env)
    assert result.returncode == 0, result.stderr
    show = scratch.show(checkout, task)
    receipt = json.loads(attached(show, "dispatch-result-1.json"))
    assert receipt["key"] == slot["key"] and receipt["outcome"] == "published"
    assert receipt["record"] == {"name": "review-impl-2.json",
                                 "sha256": sha256(attached(show, "review-impl-2.json")).hexdigest()}
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
    assert gate.returncode == 0, gate.stderr
    policy.write_text("{}")
    (checkout / "code.py").write_text("print('changed')\n")
    replay = scratch.review(checkout, *args, env=env)
    assert replay.returncode == 0 and "already recorded" in replay.stdout, replay.stderr
    assert "round-impl-3.json" not in {item["name"] for item in scratch.show(checkout, task)["files"]}


def test_intervening_impl_note_blocks_publication_and_verified_closure(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    slot = open_slot(scratch, checkout, task, request, env)
    path = bound_input(scratch, checkout, task)
    scratch.tasks(checkout, "note", task, "review: impl round 1 — verdict: accept; findings: none; reviewer: pi")
    publish = scratch.review(checkout, "record", task, path, "--dispatch-key", slot["key"], env=env)
    assert publish.returncode == 1 and "changed impl history" in publish.stderr
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
    assert gate.returncode == 1 and "changed impl history" in gate.stderr
    show = scratch.show(checkout, task)
    incident = json.loads(attached(show, "dispatch-incident-1.json"))
    assert incident["key"] == slot["key"]
    assert incident["observed_history"] != slot["history"]
    assert "round-impl-2.json" not in {item["name"] for item in show["files"]}


def test_open_and_verified_closure_have_one_winner(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    path = write_input(scratch, request, "racing-dispatch.json")
    opening = scratch.start_review(checkout, "dispatch", "open", task, path, env=env)
    closing = scratch.start_gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
    open_out, open_err = opening.communicate(timeout=20)
    close_out, close_err = closing.communicate(timeout=20)
    if opening.returncode == 0:
        assert json.loads(open_out)["key"]
        assert closing.returncode == 1 and "outstanding dispatch" in close_err
    else:
        assert closing.returncode == 0 and close_out.startswith("verified tree:")
        assert opening.returncode == 1 and "closed or missing" in open_err


def test_shelved_review_occurrence_admits_no_dispatch(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    scratch.tasks(checkout, "shelve", task, "fixture wake", "--defer", "1d")
    path = write_input(scratch, request, "shelved-dispatch.json")
    attempt = scratch.review(checkout, "dispatch", "open", task, path, env=env)
    assert attempt.returncode == 1 and "closed or missing" in attempt.stderr


def test_planned_parent_can_open_only_after_child_enters_implementation(scratch, project):
    checkout, task = project["checkout"], project["task"]
    scratch.tasks(checkout, "edit", task, "--process", "planned", "--plan", "docs/plans/plan.md")
    scratch.tasks(checkout, "note", task, "gate: planned docs/plans/plan.md")
    child = scratch.tasks(checkout, "add", "Implement planned step", "--process", "direct", "--parent", task)["id"]
    scratch.tasks(checkout, "note", child, "gate: scoped")
    policy = scratch.root / "review-dispatch.json"
    pin = {"host": socket.gethostname(), "occurrence": "verify-1", "admit": True}
    policy.write_text(json.dumps({task: pin}))
    request = {"occurrence": "verify-1", "selector": "native", **pinned_work(scratch, checkout, task),
               "session": f"codex:{session(2)}"}
    env = {**scratch.reviewer(session(2)), "FLOW_REVIEW_DISPATCH_POLICY": str(policy)}
    path = write_input(scratch, request)
    unavailable = scratch.review(checkout, "dispatch", "open", task, path, env=env)
    assert unavailable.returncode == 1 and "closed or missing" in unavailable.stderr
    scratch.tasks(checkout, "start", child)
    scratch.tasks(checkout, "note", child, "gate: implementing .worktrees/fixture")
    opened = scratch.review(checkout, "dispatch", "open", task, path, env=env)
    assert opened.returncode == 0, opened.stderr


def test_native_and_manual_slots_require_frozen_review_work(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    broken = {name: value for name, value in request.items() if name != "work"}
    for selector in ("native", "manual"):
        path = write_input(scratch, {**broken, "selector": selector})
        rejected = scratch.review(checkout, "dispatch", "open", task, path, env=env)
        assert rejected.returncode == 1 and "review work" in rejected.stderr


def intervening_source_write(scratch, task, command, text):
    return executable(scratch.root / "intervening-writer", f"""#!{sys.executable}
import os, subprocess, sys
real = {scratch.executable!r}
args = sys.argv[1:]
env = {{name: os.environ[name] for name in {tuple(scratch.env)!r}}}
matches = (args[:1] == ["attach"] and any(x.endswith("dispatch-result-1.json") for x in args)
           or args[:1] == ["note"] and any(x.startswith("gate: verified ") for x in args))
if matches and args[0] == {command!r}:
    subprocess.run([real, "note", {task!r}, {text!r}], env=env, check=True, capture_output=True)
os.execve(real, [real, *args], env)
""")


@pytest.mark.parametrize("command", ["attach", "note"])
def test_raw_writer_between_validation_and_mutation_refuses_stale_decision(scratch, occurrence, command):
    checkout, task, request, _, _, env = occurrence
    shim = intervening_source_write(scratch, task, command,
        "review: impl round 2 — verdict: accept; findings: none; reviewer: pi")
    racing = {**env, "FLOW_GATE_TASKS": str(shim)}
    if command == "attach":
        slot = open_slot(scratch, checkout, task, request, env)
        result = scratch.review(checkout, "record", task, bound_input(scratch, checkout, task),
                                "--dispatch-key", slot["key"], env=racing)
    else:
        result = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=racing)
    assert result.returncode == 1, (result.stdout, result.stderr)
    show = scratch.show(checkout, task)
    assert not any(note["text"].startswith("gate: verified ") for note in show["task"]["notes"])
    assert sum(note["text"].startswith("review: impl round 2 ") for note in show["task"]["notes"]) == 1
    names = {item["name"] for item in show["files"]}
    assert "dispatch-result-1.json" not in names and "review-impl-2.json" not in names
    if command == "attach":
        assert "dispatch-incident-1.json" in names


def test_confirmed_native_abort_fences_delayed_keyed_output(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    slot = open_slot(scratch, checkout, task, request, env)
    proof = write_input(scratch, {"key": slot["key"], "session": request["session"],
                                  "outcome": "never-started", "evidence": "fixture admission log"}, "abort.json")
    abort = scratch.review(checkout, "dispatch", "cancel", task, slot["key"], "--native-abort-proof", proof, env=env)
    assert abort.returncode == 0 and json.loads(abort.stdout)["outcome"] == "stopped", abort.stderr
    late = scratch.review(checkout, "record", task, bound_input(scratch, checkout, task),
                          "--dispatch-key", slot["key"], env=env)
    assert late.returncode == 1 and "stopped" in late.stderr
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
    assert gate.returncode == 0, gate.stderr


def test_metadata_only_conflict_retains_a_retryable_occurrence(scratch, occurrence):
    checkout, task, request, _, _, env = occurrence
    slot = open_slot(scratch, checkout, task, request, env)
    path = bound_input(scratch, checkout, task)
    shim = intervening_source_write(scratch, task, "attach", "Unrelated implementation context")
    result = scratch.review(checkout, "record", task, path, "--dispatch-key", slot["key"],
                            env={**env, "FLOW_GATE_TASKS": str(shim)})
    assert result.returncode == 1 and "changed after validation" in result.stderr
    names = {item["name"] for item in scratch.show(checkout, task)["files"]}
    assert "dispatch-incident-1.json" not in names and "dispatch-result-1.json" not in names
    retry = scratch.review(checkout, "record", task, path, "--dispatch-key", slot["key"], env=env)
    assert retry.returncode == 0, retry.stderr


@pytest.mark.parametrize("selector", ["native", "manual"])
def test_band_run_never_reserves_a_non_band_slot(scratch, occurrence, selector):
    checkout, task, request, _, _, env = occurrence
    path = write_input(scratch, {**request, "selector": selector}, "non-band-run.json")
    refused = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert refused.returncode == 1 and "requires the Band selector" in refused.stderr
    assert "dispatch-slot-1.json" not in {item["name"] for item in scratch.show(checkout, task)["files"]}


def intervening_child_write(scratch, target, operation, competing_args):
    """Commit a separate Tasks write just before forwarding the candidate mutation."""
    return executable(scratch.root / "intervening-child-writer", f"""#!{sys.executable}
import os, subprocess, sys
real = {scratch.executable!r}
args = sys.argv[1:]
env = {{name: os.environ[name] for name in {tuple(scratch.env)!r}}}
target, operation = {target!r}, {operation!r}
if args[1:2] == [target] and (
    operation == "open" and args[:1] == ["attach"] and any(x.endswith("dispatch-slot-1.json") for x in args)
    or operation == "publish" and args[:1] == ["attach"] and any(x.endswith("dispatch-result-1.json") for x in args)
    or operation == "verify" and args[:1] == ["note"] and any(x.startswith("gate: verified ") for x in args)
):
    subprocess.run([real, *{competing_args!r}], env=env, check=True, capture_output=True)
os.execve(real, [real, *args], env)
""")


@pytest.mark.parametrize("operation", ["open", "publish", "verify"])
def test_child_writer_between_evaluation_and_mutation(scratch, project, operation):
    checkout, task, request, _, _, env = prepare_occurrence(scratch, project, planned=operation != "open")
    competing_args = ["add", "First child", "--parent", task] if operation == "open" else [
        "note", project["child"], "Competing child evidence"]
    shim = intervening_child_write(scratch, task, operation, competing_args)
    racing = {**env, "FLOW_GATE_TASKS": str(shim)}
    if operation == "open":
        result = scratch.review(checkout, "dispatch", "open", task, write_input(scratch, request), env=racing)
    elif operation == "publish":
        slot = open_slot(scratch, checkout, task, request, env)
        result = scratch.review(checkout, "record", task, bound_input(scratch, checkout, task),
                                "--dispatch-key", slot["key"], env=racing)
    else:
        result = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=racing)
    assert result.returncode == 1, (result.stdout, result.stderr)
    show = scratch.show(checkout, task)
    names = {item["name"] for item in show["files"]}
    assert not any(note["text"].startswith("gate: verified ") for note in show["task"]["notes"])
    assert "dispatch-result-1.json" not in names and "review-impl-2.json" not in names
    if operation == "open":
        assert "dispatch-slot-1.json" not in names
        assert len(show["children"]) == 1
    else:
        changed = scratch.show(checkout, project["child"])
        assert changed["task"]["notes"][-1]["text"] == "Competing child evidence"
    if operation == "publish":
        incident = json.loads(attached(show, "dispatch-incident-1.json"))
        assert incident["observed_children_revision"] != slot["children_revision"]
        retry = scratch.review(checkout, "record", task, bound_input(scratch, checkout, task),
                               "--dispatch-key", slot["key"], env=env)
        assert retry.returncode == 1 and "reconcile the incident" in retry.stderr
    if operation == "verify":
        retry = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture tests", env=env)
        assert retry.returncode == 0, retry.stderr
