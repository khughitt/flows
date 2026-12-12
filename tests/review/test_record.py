"""A reviewer records its own round: identity, rounds, projection, retry and refusal."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import sys
import time

import pytest

from review_fixtures import (
    CODEX_THREAD, FLOW_STATE, REPO, ROUTES_FILE, ROUTES_PINNED, ROUTES_SECONDARY, ROUTES_TREE, SPEC, VERIFIED, attached,
    fake_relay, file_ref, decide, decisions, executable, findings, pointer_of, ref_for, review_notes,
    secondary_commit, secondary_project, session, submission, tree_of, write_input,
)
from flows.review.contracts import validate_stored_review
from flows.review.identity import credit, observe_identity
from flows.review.render import render_handoff, render_report, review_note
from flows.review.rounds import gate_round, round_reserved


# --- the command --------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["spec", "plan", "impl"])
def test_records_each_kind_with_its_exact_projection(scratch, project, kind):
    checkout, task = project["checkout"], project["task"]
    document = submission(task, kind, ref_for(scratch, project, kind))
    if kind == "spec":
        document["regime"] = {"stages": {"zeta": "supported", "flows": "pre-release"},
                              "process": "planned", "rubric": "early-1"}
    result = scratch.review(checkout, "record", task, write_input(scratch, document))
    assert result.returncode == 0, result.stderr

    show = scratch.show(checkout, task)
    record_bytes = attached(show, f"review-{kind}-1.json")
    record_sha256 = sha256(record_bytes).hexdigest()
    assert pointer_of(result.stdout) == f"files:review-{kind}-1.json sha256:{record_sha256}"
    note = f"review: {kind} round 1 — verdict: revise; findings: Important 2, Minor 1; reviewer: codex/gpt-6.2-astra@xhigh"
    texts = [n["text"] for n in show["task"]["notes"]]
    tail = [
        f"attached: round-{kind}-1.json ({len(attached(show, f'round-{kind}-1.json'))} bytes)",
        f"attached: review-{kind}-1.json ({len(record_bytes)} bytes)",
        f"attached: review-{kind}-1.md ({len(attached(show, f'review-{kind}-1.md'))} bytes)",
        note,
    ]
    if kind == "spec":
        tail.append("review regime: spec round 1 — stages: flows=pre-release,zeta=supported; "
                    "process: planned; rubric: early-1")
    assert texts[-len(tail):] == tail
    assert scratch.run(checkout, FLOW_STATE, "check", note).stdout.strip() == "outcome review"

    record = json.loads(record_bytes)
    validate_stored_review(record)
    assert record["round"] == 1
    assert record["input_sha256"] == sha256(write_input(scratch, document).read_bytes()).hexdigest()
    assert record["reviewer"] == {"harness": "codex", "session": f"codex:{CODEX_THREAD}",
                                  "label": "codex/gpt-6.2-astra@xhigh"}
    assert record["recorded"]["mode"] == "self"
    assert record["recorded"]["recorder"]["binding"] == "call"
    assert record["reviewer_claim"] == document["reviewer_claim"]
    marker = json.loads(attached(show, f"round-{kind}-1.json"))
    assert marker["writer"] == {"command": "review", "input_sha256": record["input_sha256"],
                                "session": f"codex:{CODEX_THREAD}"}
    if kind == "impl":
        assert marker["artifact"] == record["artifact"]["ref"] == document["artifact"]["ref"]
    else:
        ref = record["artifact"]["ref"]
        assert ref["repository"] == "fixture:records"
        assert ref["path"] == f"fixture/docs/{kind}s/{project[kind].name}"
        assert ref["blob"] == scratch.git(project["records"], "hash-object", project[kind])
        assert marker["artifact"] == {k: ref[k] for k in ("repository", "path", "blob")}
    assert attached(show, f"review-{kind}-1.md").decode() == render_report(record)


def test_retry_after_the_draft_changes_returns_the_stored_pointer(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    path = write_input(scratch, submission(task, "spec", file_ref(spec, SPEC)))
    first = scratch.review(checkout, "record", task, path)
    assert first.returncode == 0, first.stderr
    spec.write_bytes(SPEC + b"Edited after review.\n")
    again = scratch.review(checkout, "record", task, path)
    assert again.returncode == 0, again.stderr
    assert again.stdout.splitlines()[0].startswith("already recorded")
    assert pointer_of(again.stdout) == pointer_of(first.stdout)
    assert len(review_notes(scratch.show(checkout, task))) == 1


def test_a_first_submission_against_a_changed_draft_is_never_recorded(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    spec.write_bytes(SPEC + b"Edited after review.\n")
    path = write_input(scratch, submission(task, "spec", file_ref(spec, SPEC)))
    refused = scratch.review(checkout, "record", task, path)
    assert refused.returncode == 1
    assert "never recorded" in refused.stderr and ROUTES_FILE in refused.stderr
    assert review_notes(scratch.show(checkout, task)) == []


def test_a_commit_pinned_project_relative_path_gets_pin_guidance(scratch, project):
    checkout, task, records = project["checkout"], project["task"], project["records"]
    commit = scratch.git(records, "rev-parse", "HEAD")
    ref = file_ref("docs/specs/design.md", SPEC, repo="records", commit=commit)
    refused = scratch.review(checkout, "record", task, write_input(scratch, submission(task, "spec", ref)))
    assert refused.returncode == 1
    assert "never recorded" in refused.stderr and ROUTES_PINNED in refused.stderr
    assert ROUTES_FILE not in refused.stderr and "begin with fixture/" in refused.stderr
    assert review_notes(scratch.show(checkout, task)) == []


def test_a_first_submission_against_a_moved_tree_is_never_recorded(scratch, project):
    checkout, task = project["checkout"], project["task"]
    path = write_input(scratch, submission(task, "impl", {"tree": tree_of(scratch, checkout)}))
    (checkout / "fix.py").write_text("print('fixed')\n")
    refused = scratch.review(checkout, "record", task, path)
    assert refused.returncode == 1
    assert "never recorded" in refused.stderr and ROUTES_TREE in refused.stderr


def test_an_impl_input_inside_the_covered_tree_is_refused(scratch, project):
    """An unignored review JSON in the checkout moves the fingerprint it names (flows-912ec0)."""
    checkout, task = project["checkout"], project["task"]
    inside = checkout / "review.json"
    inside.write_text(json.dumps(submission(task, "impl", {"tree": tree_of(scratch, checkout)})))
    refused = scratch.review(checkout, "record", task, inside)
    assert refused.returncode == 1
    assert "inside the covered tree; write it outside the repository or on an ignored path" in refused.stderr
    assert "never recorded" not in refused.stderr
    assert review_notes(scratch.show(checkout, task)) == []


def test_a_relayed_input_inside_the_checkout_binds_its_commit(scratch, project):
    """A relayed submission names a historical commit, which its own location cannot move."""
    checkout, task = project["checkout"], project["task"]
    commit = scratch.git(checkout, "rev-parse", "HEAD")
    reviewed = scratch.run(checkout, FLOW_STATE, "fingerprint", "--head").stdout.strip()
    inside = checkout / "review.json"
    inside.write_text(json.dumps(submission(task, "impl", {"commit": commit})))
    result = scratch.review(checkout, "record", task, inside, "--relayed-from", RELAY_SOURCE)
    assert result.returncode == 0, result.stderr
    stored = json.loads(attached(scratch.show(checkout, task), "review-impl-1.json"))
    assert stored["artifact"]["ref"] == {"tree": reviewed}


def test_a_spec_input_inside_the_checkout_is_not_a_covered_tree_question(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    inside = checkout / "review.json"
    inside.write_text(json.dumps(submission(task, "spec", file_ref(spec, SPEC))))
    result = scratch.review(checkout, "record", task, inside)
    assert result.returncode == 0, result.stderr


def test_an_impl_input_on_an_ignored_path_is_recorded(scratch, project):
    checkout, task = project["checkout"], project["task"]
    (checkout / ".gitignore").write_text("/.flow/\n")
    scratch.commit(checkout)
    (checkout / ".flow").mkdir()
    tree = tree_of(scratch, checkout)
    inside = checkout / ".flow" / "review.json"
    inside.write_text(json.dumps(submission(task, "impl", {"tree": tree})))
    result = scratch.review(checkout, "record", task, inside)
    assert result.returncode == 0, result.stderr
    assert tree_of(scratch, checkout) == tree


def test_a_changed_submission_for_the_same_revision_and_session_names_the_first(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    document = submission(task, "spec", file_ref(spec, SPEC))
    assert scratch.review(checkout, "record", task, write_input(scratch, document)).returncode == 0
    changed = write_input(scratch, {**document, "verdict": "accept"}, "changed.json")
    refused = scratch.review(checkout, "record", task, changed)
    assert refused.returncode == 1
    assert f"{task} spec 1" in refused.stderr
    # The same bytes reviewed at a commit pin are the same revision.
    pinned = {**document, "artifact": {"kind": "spec", "ref": file_ref(
        "fixture/docs/specs/design.md", SPEC, commit=scratch.git(project["records"], "rev-parse", "HEAD"))}}
    refused = scratch.review(checkout, "record", task, write_input(scratch, pinned, "pinned.json"))
    assert refused.returncode == 1 and f"{task} spec 1" in refused.stderr
    assert len(review_notes(scratch.show(checkout, task))) == 1


def test_a_secondary_only_correction_is_a_new_revision_for_the_same_session(scratch, project):
    """The primary tree is unchanged and the correction lands in another project (flows-7d1c06)."""
    checkout, task = project["checkout"], project["task"]
    other = secondary_project(scratch, project)
    first, first_tree = secondary_commit(scratch, other, "value = 1\n")
    tree = tree_of(scratch, checkout)
    document = submission(task, "impl", {"tree": tree, "secondary": [first]})
    result = scratch.review(checkout, "record", task, write_input(scratch, document))
    assert result.returncode == 0, result.stderr
    show = scratch.show(checkout, task)
    bound = {"tree": tree, "secondary": [{**first, "tree": first_tree}]}
    assert json.loads(attached(show, "review-impl-1.json"))["artifact"]["ref"] == bound
    assert json.loads(attached(show, "round-impl-1.json"))["artifact"] == bound
    report = attached(show, "review-impl-1.md").decode()
    assert f"- Secondary repository data:code at commit `{first['commit']}` (covered tree `{first_tree}`)" in report

    # A changed submission for the same primary and secondary trees is still the same revision.
    changed = write_input(scratch, {**document, "summary": "A second opinion."}, "changed.json")
    refused = scratch.review(checkout, "record", task, changed)
    assert refused.returncode == 1 and f"{task} impl 1 for this revision" in refused.stderr
    # So is a new commit of the same content: the revision is the covered tree, not the commit.
    recommit = {"repository": "data:code", "commit": scratch.commit(other)}
    assert recommit["commit"] != first["commit"]
    same = submission(task, "impl", {"tree": tree, "secondary": [recommit]}, summary="The same content again.")
    refused = scratch.review(checkout, "record", task, write_input(scratch, same, "same.json"))
    assert refused.returncode == 1 and f"{task} impl 1 for this revision" in refused.stderr

    second, second_tree = secondary_commit(scratch, other, "value = 2\n")
    assert tree_of(scratch, checkout) == tree
    recheck = submission(task, "impl", {"tree": tree, "secondary": [second]}, verdict="accept", findings=[], prior=[])
    result = scratch.review(checkout, "record", task, write_input(scratch, recheck, "recheck.json"))
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"recorded {task} impl 2")
    record = json.loads(attached(scratch.show(checkout, task), "review-impl-2.json"))
    assert record["artifact"]["ref"] == {"tree": tree, "secondary": [{**second, "tree": second_tree}]}
    assert record["reviewer"]["session"] == json.loads(attached(show, "review-impl-1.json"))["reviewer"]["session"]


def test_a_review_of_an_unavailable_secondary_commit_is_never_recorded(scratch, project):
    checkout, task = project["checkout"], project["task"]
    secondary_project(scratch, project)
    ref = {"tree": tree_of(scratch, checkout), "secondary": [{"repository": "data:code", "commit": "3" * 40}]}
    refused = scratch.review(checkout, "record", task, write_input(scratch, submission(task, "impl", ref)))
    assert refused.returncode == 1, refused.stderr
    assert "data:code" in refused.stderr and ROUTES_SECONDARY in refused.stderr
    assert review_notes(scratch.show(checkout, task)) == []


@pytest.mark.parametrize("first_mode", ["fallback", "self"])
def test_fallback_and_self_records_share_the_reviewer_key(scratch, project, first_mode):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    reviewer = f"codex:{session(7)}"
    document = submission(task, "spec", file_ref(spec, SPEC))
    controller = scratch.reviewer(session(8))
    own = scratch.reviewer(session(7))
    fallback = ("--fallback-for", reviewer)
    first, second = ((controller, fallback), (own, ())) if first_mode == "fallback" else ((own, ()), (controller, fallback))
    result = scratch.review(checkout, "record", task, write_input(scratch, document), *first[1], env=first[0])
    assert result.returncode == 0, result.stderr
    changed = write_input(scratch, {**document, "summary": "A second opinion."}, "changed.json")
    refused = scratch.review(checkout, "record", task, changed, *second[1], env=second[0])
    assert refused.returncode == 1 and f"{task} spec 1" in refused.stderr
    record = json.loads(attached(scratch.show(checkout, task), "review-spec-1.json"))
    assert record["reviewer"]["session"] == reviewer


HAND_NOTE = "review: impl round 1 — verdict: accept; findings: none; reviewer: codex"


@pytest.mark.parametrize("fallback", [True, False])
def test_an_impl_record_over_a_note_only_round_is_refused(scratch, project, fallback):
    """A hand-written note leaves round 1 note only; recording the same review must not take
    round 2 and count it twice (flows-dcf203)."""
    checkout, task = project["checkout"], project["task"]
    scratch.tasks(checkout, "note", task, HAND_NOTE)
    path = write_input(scratch, submission(task, "impl", {"tree": tree_of(scratch, checkout)}))
    extra = ("--fallback-for", "claude-code:abc-1") if fallback else ()
    refused = scratch.review(checkout, "record", task, path, *extra)
    assert refused.returncode == 1, refused.stderr
    assert f"impl round 1 on {task} is note only" in refused.stderr
    assert "cannot tell whether this is the same review" in refused.stderr
    assert "Nothing was reserved or written" in refused.stderr and "Note-only review rounds" in refused.stderr
    show = scratch.show(checkout, task)
    assert review_notes(show) == [HAND_NOTE]
    assert not [item for item in show.get("files") or [] if "-impl-" in item["name"]]


def test_a_relayed_record_over_a_note_only_round_is_refused(scratch, project):
    """A relayed review of the hand-noted round may be that same review, so it is refused too."""
    checkout, task = project["checkout"], project["task"]
    scratch.tasks(checkout, "note", task, HAND_NOTE)
    commit = scratch.git(checkout, "rev-parse", "HEAD")
    path = write_input(scratch, submission(task, "impl", {"commit": commit}))
    refused = scratch.review(checkout, "record", task, path, "--relayed-from", RELAY_SOURCE)
    assert refused.returncode == 1, refused.stderr
    assert f"impl round 1 on {task} is note only" in refused.stderr
    show = scratch.show(checkout, task)
    assert review_notes(show) == [HAND_NOTE]
    assert not [item for item in show.get("files") or [] if "-impl-" in item["name"]]


OVERRIDE = "arm: flow-default — override: the user accepted the hand-noted round 1"


@pytest.mark.parametrize("override_after", [True, False])
def test_the_recorded_override_lets_a_later_review_record(scratch, project, override_after):
    """The documented recovery is the user's override; once it follows the note-only round, a
    later review records as the next round instead of hitting the guard again."""
    checkout, task = project["checkout"], project["task"]
    if not override_after:
        scratch.tasks(checkout, "note", task, OVERRIDE)
    scratch.tasks(checkout, "note", task, HAND_NOTE)
    if override_after:
        scratch.tasks(checkout, "note", task, OVERRIDE)
    path = write_input(scratch, submission(task, "impl", {"tree": tree_of(scratch, checkout)}))
    result = scratch.review(checkout, "record", task, path)
    if override_after:
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(f"recorded {task} impl 2")
    else:
        assert result.returncode == 1 and "is note only" in result.stderr, result.stderr

@pytest.mark.parametrize("history", ["earlier window", "pre-cutover verdict"])
def test_a_note_only_round_outside_the_window_or_with_a_verdict_stays_recordable(scratch, project, history):
    checkout, task = project["checkout"], project["task"]
    scratch.tasks(checkout, "note", task, HAND_NOTE)
    if history == "earlier window":
        scratch.tasks(checkout, "note", task, "gate: implementing .worktrees/fixture")
    else:
        verdict = scratch.root / "hand" / "verdict-1.json"
        verdict.parent.mkdir(exist_ok=True)
        verdict.write_text("{}")
        scratch.tasks(checkout, "attach", task, verdict)
    path = write_input(scratch, submission(task, "impl", {"tree": tree_of(scratch, checkout)}))
    result = scratch.review(checkout, "record", task, path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith(f"recorded {task} impl 2")

def test_fallback_credits_the_reviewer_harness_and_keeps_the_recorder(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    path = write_input(scratch, submission(task, "spec", file_ref(spec, SPEC)))
    result = scratch.review(checkout, "record", task, path, "--fallback-for", "claude-code:abc-1")
    assert result.returncode == 0, result.stderr
    show = scratch.show(checkout, task)
    record = json.loads(attached(show, "review-spec-1.json"))
    assert record["recorded"]["mode"] == "fallback"
    assert record["recorded"]["recorder"]["stamp"] == "codex/gpt-6.2-astra@xhigh"
    assert record["reviewer"] == {
        "harness": "claude-code", "session": "claude-code:abc-1", "label": "claude-code",
        "limit": "recorded by codex/gpt-6.2-astra@xhigh on the reviewer's behalf; reviewer model not observed"}
    assert review_notes(show)[-1].endswith("reviewer: claude-code")
    for invalid in ("claude-code", "Claude:abc", "claude-code: abc"):
        bad = scratch.review(checkout, "record", task, path, "--fallback-for", invalid)
        assert bad.returncode == 2, invalid


def test_sibling_claude_reviewers_collide_and_record_by_agent_id(scratch, project):
    checkout, task = project["checkout"], project["task"]
    claude = {**scratch.env, "CLAUDE_CODE_SESSION_ID": "c1", "TASKS_AGENT": "claude-code/claude-opus-5-5",
              "FLOW_GATE_TASKS": scratch.executable}
    del claude["CODEX_THREAD_ID"]
    document = submission(task, "impl", {"tree": tree_of(scratch, checkout)})
    result = scratch.review(checkout, "record", task, write_input(scratch, document), env=claude)
    assert result.returncode == 0, result.stderr
    record = json.loads(attached(scratch.show(checkout, task), "review-impl-1.json"))
    assert record["reviewer"] == {"harness": "claude-code", "session": "claude-code:c1", "label": "claude-code"}
    assert record["recorded"]["recorder"]["stamp"] == "claude-code/claude-opus-5-5"
    sibling = write_input(scratch, {**document, "verdict": "accept", "findings": []}, "sibling.json")
    refused = scratch.review(checkout, "record", task, sibling, env=claude)
    assert refused.returncode == 1 and "sibling Claude" in refused.stderr
    assert "--fallback-for claude-code:<agentId>" in refused.stderr, refused.stderr
    by_agent = scratch.review(checkout, "record", task, sibling, "--fallback-for", "claude-code:a2b3c4", env=claude)
    assert by_agent.returncode == 0, by_agent.stderr
    assert by_agent.stdout.startswith(f"recorded {task} impl 2")
    second = json.loads(attached(scratch.show(checkout, task), "review-impl-2.json"))
    assert second["reviewer"]["session"] == "claude-code:a2b3c4"
    assert second["recorded"]["recorder"]["session"] == "claude-code:c1"
    replaced = write_input(scratch, {**document, "summary": "The same agent, revised."}, "replaced.json")
    own = scratch.review(checkout, "record", task, replaced, "--fallback-for", "claude-code:a2b3c4", env=claude)
    assert own.returncode == 1 and "claude-code:a2b3c4 already recorded" in own.stderr, own.stderr
    assert "sibling Claude" not in own.stderr and "--fallback-for" not in own.stderr


def test_without_a_session_the_digest_alone_identifies_a_retry(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    anonymous = {**scratch.env, "FLOW_GATE_TASKS": scratch.executable}
    del anonymous["CODEX_THREAD_ID"]
    document = submission(task, "spec", file_ref(spec, SPEC))
    path = write_input(scratch, document)
    first = scratch.review(checkout, "record", task, path, env=anonymous)
    assert first.returncode == 0, first.stderr
    again = scratch.review(checkout, "record", task, path, env=anonymous)
    assert pointer_of(again.stdout) == pointer_of(first.stdout)
    other = scratch.review(checkout, "record", task,
                           write_input(scratch, {**document, "verdict": "accept"}, "b.json"), env=anonymous)
    assert other.returncode == 0, other.stderr
    assert [n.split(" — ")[0] for n in review_notes(scratch.show(checkout, task))] == [
        "review: spec round 1", "review: spec round 2"]
    assert review_notes(scratch.show(checkout, task))[0].endswith("reviewer: none")


def test_reviewer_supplied_tool_fields_and_wrong_task_write_nothing(scratch, project):
    checkout, task, spec = project["checkout"], project["task"], project["spec"]
    for name, document in {
        "blob": submission(task, "spec", file_ref(spec, SPEC, blob="b" * 40)),
        "round": {**submission(task, "spec", file_ref(spec, SPEC)), "round": 1},
        "task": submission("fixture-000000", "spec", file_ref(spec, SPEC)),
    }.items():
        refused = scratch.review(checkout, "record", task, write_input(scratch, document, f"{name}.json"))
        assert refused.returncode == 1, name
    assert scratch.show(checkout, task).get("files", []) == []


# --- identity -----------------------------------------------------------------------------

RELAY_SOURCE = "conversation://fixture#review-1"


@pytest.mark.parametrize("use_worktree", [False, True], ids=["main-checkout", "worktree"])
def test_relayed_review_binds_the_code_commit_of_a_linked_project(scratch, use_worktree):
    code = scratch.repository("linked-code")
    (code / "source.txt").write_text("Reviewed code\n")
    commit = scratch.commit(code)
    reviewed_tree = scratch.git(code, "rev-parse", f"{commit}^{{tree}}")
    records = scratch.repository("linked-records")
    scratch.commit(records)
    scratch.tasks(records, "init", "--prefix", "fixture", "--checkout", str(code))
    task = scratch.tasks(records, "add", "Review linked checkout", "--process", "direct")["id"]

    checkout = code
    if use_worktree:
        checkout = scratch.root / "linked-worktree"
        scratch.git(code, "worktree", "add", "--detach", checkout, commit)
    document = submission(task, "impl", {"commit": commit})
    result = scratch.review(checkout, "record", task, write_input(scratch, document),
                            "--relayed-from", RELAY_SOURCE)

    assert result.returncode == 0, result.stderr
    record = json.loads(attached(scratch.show(checkout, task), "review-impl-1.json"))
    assert record["artifact"]["ref"] == {"tree": reviewed_tree}
    assert record["recorded"]["relay"]["commit"] == commit


@pytest.mark.parametrize("replacement", [False, True])
def test_relayed_review_binds_the_earlier_commit_from_the_active_in_tree_checkout(scratch, replacement):
    checkout, task = scratch.project("fixture")
    project = {"checkout": checkout, "task": task}
    code = checkout / "code.py"
    code.write_text("first = True\n")
    reviewed = scratch.commit(checkout)
    reviewed_tree = scratch.run(checkout, FLOW_STATE, "fingerprint", "--head").stdout.strip()
    code.write_text("second = True\n")
    head = scratch.commit(checkout)
    if replacement:
        scratch.git(checkout, "replace", reviewed, head)
    code.write_text("staged = True\n")
    scratch.git(checkout, "add", "code.py")
    code.write_text("working = True\n")
    staged = scratch.git(checkout, "show", ":code.py")

    document = submission(task, "impl", {"commit": reviewed}, verdict="revise",
                          findings=findings()[:1], prior=[])
    path = write_input(scratch, document)
    result = scratch.review(checkout, "record", task, path, "--relayed-from", RELAY_SOURCE)
    assert result.returncode == 0, result.stderr
    show = scratch.show(checkout, task)
    stored = json.loads(attached(show, "review-impl-1.json"))
    assert stored["artifact"]["ref"] == {"tree": reviewed_tree}
    assert json.loads(attached(show, "round-impl-1.json"))["artifact"] == {"tree": reviewed_tree}
    assert stored["recorded"]["relay"] == {"source": RELAY_SOURCE, "commit": reviewed}
    assert stored["recorded"]["mode"] == "relayed"
    assert stored["recorded"]["recorder"]["stamp"] == VERIFIED["agent"]
    assert stored["reviewer"]["label"] == stored["reviewer"]["harness"] == "none"
    assert "session" not in stored["reviewer"]
    assert stored["reviewer_claim"] == document["reviewer_claim"]
    report = attached(show, "review-impl-1.md").decode()
    assert "Reviewer's claim: claude-code/" in report and "Credited: none" in report
    assert review_notes(show) == ["review: impl round 1 — verdict: revise; findings: Important 1; reviewer: none"]
    assert not any(note["text"].startswith("review regime:") for note in show["task"]["notes"])
    assert scratch.git(checkout, "rev-parse", "HEAD") == head
    assert scratch.git(checkout, "show", ":code.py") == staged == "staged = True"
    assert code.read_text() == "working = True\n"

    tree = tree_of(scratch, checkout)
    env = {**scratch.env, "FLOW_GATE_TASKS": scratch.executable, "FLOW_STATE_TASKS": scratch.executable}
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture checks", env=env)
    assert gate.returncode == 1 and "non-relayed review" in gate.stderr
    digest = sha256(attached(show, "review-impl-1.json")).hexdigest()
    dispositions = decisions(project, "impl", 1, digest, [{
        "type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed in the current tree.",
        "revision": {"tree": tree},
    }])
    result = decide(scratch, project, "impl", 1, dispositions)
    assert result.returncode == 0, result.stderr
    ordinary = submission(task, "impl", {"tree": tree}, verdict="accept", findings=[], prior=[])
    result = scratch.review(checkout, "record", task, write_input(scratch, ordinary, "ordinary.json"))
    assert result.returncode == 0, result.stderr
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture checks", env=env)
    assert gate.returncode == 0, gate.stderr
    assert "important addressed 1/N1" in scratch.show(checkout, task)["task"]["notes"][-1]["text"]


def test_relayed_replay_does_not_reopen_an_unavailable_commit(scratch, project):
    checkout, task = project["checkout"], project["task"]
    tree = scratch.git(checkout, "rev-parse", "HEAD^{tree}")
    commit = scratch.git(checkout, "commit-tree", tree, "-m", "Independent reviewed snapshot")
    path = write_input(scratch, submission(task, "impl", {"commit": commit}))
    args = ("record", task, path, "--relayed-from", RELAY_SOURCE)
    first = scratch.review(checkout, *args)
    assert first.returncode == 0, first.stderr
    revision = scratch.show(checkout, task)["task_revision"]
    scratch.commit(checkout)
    objects = Path(scratch.git(checkout, "rev-parse", "--absolute-git-dir")) / "objects"
    loose = objects / commit[:2] / commit[2:]
    saved = scratch.root / "saved-review-commit"
    loose.rename(saved)
    try:
        missing = scratch.run(checkout, "git", "cat-file", "-t", commit, check=False)
        assert missing.returncode != 0
        replay = scratch.review(checkout, *args)
        assert replay.returncode == 0 and replay.stdout.startswith("already recorded"), replay.stderr
        assert pointer_of(replay.stdout) == pointer_of(first.stdout)
        assert scratch.show(checkout, task)["task_revision"] == revision
    finally:
        saved.rename(loose)


def test_relayed_locator_rejects_an_alias_and_accepts_a_distinct_review(scratch, project):
    checkout, task = project["checkout"], project["task"]
    commit = scratch.git(checkout, "rev-parse", "HEAD")
    document = submission(task, "impl", {"commit": commit})
    path = write_input(scratch, document)
    changed = write_input(scratch, {**document, "summary": "A separate review."}, "changed.json")

    def relay(path, source):
        return scratch.review(checkout, "record", task, path, "--relayed-from", source)

    first = relay(path, RELAY_SOURCE)
    assert first.returncode == 0, first.stderr
    revision = scratch.show(checkout, task)["task_revision"]
    for result in (relay(path, "files:alternate.md"), relay(changed, RELAY_SOURCE)):
        assert result.returncode == 1 and f"{task} impl 1" in result.stderr, result.stderr
        assert RELAY_SOURCE in result.stderr
    assert scratch.show(checkout, task)["task_revision"] == revision
    second = relay(changed, "conversation://fixture#review-2")
    assert second.returncode == 0 and f"{task} impl 2" in second.stdout, second.stderr


@pytest.mark.parametrize("case, reason", [
    ("ordinary-commit", "--relayed-from"),
    ("relayed-tree", "commit"),
    ("relayed-spec", "implementation"),
    ("relayed-regime", "regime"),
    ("fallback", "--fallback-for"),
    ("dispatch", "--dispatch-key"),
    ("blank", "source"),
    ("multiline", "single line"),
    ("short-commit", "commit"),
    ("wrong-project", "project"),
    ("missing-commit", "commit"),
    ("tree-object", "commit"),
])
def test_invalid_relay_admission_leaves_the_task_untouched(scratch, project, case, reason):
    checkout, task = project["checkout"], project["task"]
    call_checkout = checkout
    commit = scratch.git(checkout, "rev-parse", "HEAD")
    document = submission(task, "impl", {"commit": commit})
    args = ["--relayed-from", RELAY_SOURCE]
    if case == "ordinary-commit":
        args = []
    elif case == "relayed-tree":
        document["artifact"]["ref"] = {"tree": tree_of(scratch, checkout)}
    elif case == "relayed-spec":
        document["artifact"] = {"kind": "spec", "ref": ref_for(scratch, project, "spec")}
    elif case == "relayed-regime":
        document["regime"] = {"stages": {"fixture": "pre-release"}, "process": "direct", "rubric": "early-1"}
    elif case == "fallback":
        args += ["--fallback-for", "codex:known"]
    elif case == "dispatch":
        args += ["--dispatch-key", "example"]
    elif case == "blank":
        args[1] = "  "
    elif case == "multiline":
        args[1] = "source\ncontinued"
    elif case == "short-commit":
        document["artifact"]["ref"]["commit"] = commit[:8]
    elif case == "wrong-project":
        call_checkout, _ = scratch.project("other")
    elif case == "missing-commit":
        document["artifact"]["ref"]["commit"] = "f" * 40
    elif case == "tree-object":
        document["artifact"]["ref"]["commit"] = scratch.git(checkout, "rev-parse", "HEAD^{tree}")
    before = scratch.show(checkout, task)["task_revision"]
    result = scratch.review(call_checkout, "record", task, write_input(scratch, document), *args)
    assert result.returncode in (1, 2) and reason in result.stderr, result.stderr
    if case in ("wrong-project", "missing-commit", "tree-object"):
        assert "use the locally available reviewed commit in the active task checkout" in result.stderr
        assert ROUTES_TREE not in result.stderr
    assert scratch.show(checkout, task)["task_revision"] == before


@pytest.mark.parametrize("honors_hint", [True, False], ids=["current-git", "ignores-lazy-fetch-hint"])
def test_a_missing_relayed_commit_is_not_fetched_from_a_promisor_remote(scratch, project, honors_hint):
    checkout, task = project["checkout"], project["task"]
    upstream = scratch.repository("upstream")
    (upstream / "source.py").write_text("external = True\n")
    commit = scratch.commit(upstream)
    scratch.git(checkout, "config", "extensions.partialClone", "origin")
    scratch.git(checkout, "config", "remote.origin.promisor", "true")
    scratch.git(checkout, "config", "remote.origin.url", upstream.as_uri())
    scratch.git(checkout, "config", "protocol.file.allow", "always")
    env = scratch.reviewer()
    if not honors_hint:
        git = shutil.which("git", path=env["PATH"])
        wrapper = scratch.root / "git-without-lazy-fetch-hint"
        wrapper.mkdir()
        executable(wrapper / "git", f"""#!{sys.executable}
import os
import sys

os.environ.pop("GIT_NO_LAZY_FETCH", None)
os.execv({git!r}, [{git!r}, *sys.argv[1:]])
""")
        env["PATH"] = os.pathsep.join((str(wrapper), env["PATH"]))
    path = write_input(scratch, submission(task, "impl", {"commit": commit}))
    result = scratch.review(checkout, "record", task, path, "--relayed-from", RELAY_SOURCE, env=env)
    assert result.returncode == 1 and commit in result.stderr, result.stderr
    assert not review_notes(scratch.show(checkout, task))
    gitdir = Path(scratch.git(checkout, "rev-parse", "--absolute-git-dir"))
    assert not list((gitdir / "objects" / "pack").glob("*.pack"))


def relay_env(monkeypatch, tmp_path, answer, **relay):
    monkeypatch.setenv("CODEX_THREAD_ID", CODEX_THREAD)
    monkeypatch.setenv("FLOW_GATE_RELAY", str(fake_relay(tmp_path / "relay", answer, **relay)))


def unverified(reason, **source):
    return {"verified": False, "agent": "codex", "harness": "codex", "model": None, "effort": None,
            "effortReason": None, "reason": reason, "source": source}


@pytest.mark.usefixtures("binding_environment")
class TestIdentity:
    @pytest.fixture(autouse=True)
    def no_harness(self, binding_environment, monkeypatch):
        for name in ("CODEX_THREAD_ID", "TASKS_SESSION"):
            monkeypatch.delenv(name)

    def test_verified_codex_is_credited_with_its_stamp(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, VERIFIED)
        recorder = observe_identity()
        assert recorder == {"harness": "codex", "session": f"codex:{CODEX_THREAD}",
                            "stamp": "codex/gpt-6.2-astra@xhigh", "model": "gpt-6.2-astra",
                            "effort": "xhigh", "source": "relay model --harness codex", "binding": "call"}
        assert credit(recorder, None) == ("self", {"harness": "codex", "session": f"codex:{CODEX_THREAD}",
                                                   "label": "codex/gpt-6.2-astra@xhigh"})

    def test_missing_effort_keeps_the_model_and_says_why(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, {**VERIFIED, "agent": "codex/gpt-6.2-astra", "effort": None,
                                           "effortReason": "not-recorded"})
        recorder = observe_identity()
        assert recorder["stamp"] == "codex/gpt-6.2-astra" and "effort" not in recorder
        assert recorder["reason"] == "effort not recorded"
        assert credit(recorder, None)[1]["label"] == "codex/gpt-6.2-astra"

    def test_unverified_codex_is_credited_by_harness(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, unverified("no-rollout", thread=CODEX_THREAD, nearest="codex"))
        recorder = observe_identity()
        assert recorder == {"harness": "codex", "session": f"codex:{CODEX_THREAD}",
                            "source": "relay model --harness codex", "binding": "none",
                            "reason": "model unverified: no-rollout"}
        assert credit(recorder, None)[1]["label"] == "codex"

    def test_a_resolver_that_outlasts_two_seconds_is_unverified(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, VERIFIED, delay=10)
        started = time.monotonic()
        recorder = observe_identity()
        assert time.monotonic() - started < 5
        assert recorder["binding"] == "none" and "timed out after 2 s" in recorder["reason"]
        assert "stamp" not in recorder

    def test_a_failed_resolver_is_unverified(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, VERIFIED, code=1)
        recorder = observe_identity()
        assert recorder["binding"] == "none" and "fixture failure" in recorder["reason"]

    def test_a_verified_answer_for_another_harness_is_not_credited(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, {**VERIFIED, "agent": "agy/gemini", "harness": "agy"})
        assert credit(observe_identity(), None)[1]["label"] == "codex"

    def test_claude_is_credited_by_harness_with_its_session_stamp_as_context(self, monkeypatch):
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "c1")
        monkeypatch.setenv("TASKS_AGENT", "claude-code/claude-opus-5-5")
        monkeypatch.setenv("TASKS_MODEL", "claude-opus-5-5")
        recorder = observe_identity()
        assert recorder == {"harness": "claude-code", "session": "claude-code:c1",
                            "stamp": "claude-code/claude-opus-5-5", "model": "claude-opus-5-5",
                            "source": "TASKS_AGENT", "binding": "session",
                            "reason": "session-wide: may be the parent's model"}
        assert credit(recorder, None)[1] == {"harness": "claude-code", "session": "claude-code:c1",
                                             "label": "claude-code"}

    def test_a_claude_session_started_from_codex_is_claude(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, unverified("not-under-codex", thread=CODEX_THREAD, nearest="claude-code"))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "c1")
        assert observe_identity()["harness"] == "claude-code"

    def test_several_harness_sessions_without_a_relay_answer_credit_none(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, VERIFIED, code=1)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "c1")
        recorder = observe_identity()
        assert recorder["harness"] == "none" and "session" not in recorder
        assert "CODEX_THREAD_ID" in recorder["reason"] and "CLAUDE_CODE_SESSION_ID" in recorder["reason"]
        assert credit(recorder, None) == ("self", {"harness": "none", "label": "none"})

    def test_a_verified_codex_started_from_claude_is_codex(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, VERIFIED)
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "c1")
        assert credit(observe_identity(), None)[1]["label"] == "codex/gpt-6.2-astra@xhigh"

    def test_no_harness_is_none(self):
        recorder = observe_identity()
        assert recorder == {"harness": "none", "source": "none", "binding": "none",
                            "reason": "no harness session in the environment"}
        assert credit(recorder, None) == ("self", {"harness": "none", "label": "none"})

    def test_a_fallback_operator_keeps_its_own_model_out_of_the_credit(self, monkeypatch, tmp_path):
        relay_env(monkeypatch, tmp_path, VERIFIED)
        mode, reviewer = credit(observe_identity(), "codex:other-thread")
        assert mode == "fallback"
        assert reviewer == {"harness": "codex", "session": "codex:other-thread", "label": "codex",
                            "limit": "recorded by codex/gpt-6.2-astra@xhigh on the reviewer's behalf; "
                                     "reviewer model not observed"}


# --- rounds -------------------------------------------------------------------------------

def show_with(notes=(), files=()):
    return {"task": {"notes": [{"at": "2026-11-22T00:00:00Z", "text": t} for t in notes]},
            "files": [{"name": name, "path": f"/x/{name}", "bytes": 1} for name in files]}


UUID = "12345678-1234-4234-8234-123456789abc"


def test_round_reserved_counts_every_writer():
    assert round_reserved(show_with(), "spec") == 0
    assert round_reserved(show_with(files=["round-spec-4.json"]), "spec") == 4
    assert round_reserved(show_with(files=["review-plan-3.json", "review-plan-3.md"]), "plan") == 3
    assert round_reserved(show_with(notes=["attached: round-spec-6.json (10 bytes)"]), "spec") == 6
    assert round_reserved(show_with(notes=["review: spec round 2 — verdict: accept; findings: none; reviewer: human"]), "spec") == 2
    assert round_reserved(show_with(notes=[
        f"gate: designed docs/s.md — revision: {'a' * 40}; message: {UUID}; surface: phone; round: spec 5"]), "spec") == 5
    assert round_reserved(show_with(notes=[
        f"changes requested (message: {UUID}, surface: cli, round: plan 7): round: plan 9 in the reason"]), "plan") == 7
    assert round_reserved(show_with(files=["verdict-3.json", "verdict-3-dispositions.json"]), "impl") == 3
    assert round_reserved(show_with(notes=["attached: verdict-8.json (3 bytes)"]), "impl") == 8
    # Other kinds and the reason text of a gate never count.
    mixed = show_with(notes=["review: plan round 9 — verdict: accept; findings: none; reviewer: human",
                             f"gate: planned p.md — revision: {'a' * 40}; message: {UUID}; surface: cli; round: plan 9"],
                      files=["round-plan-9.json", "review-plan-9.md"])
    assert round_reserved(mixed, "spec") == 0
    assert round_reserved(mixed, "impl") == 0


def test_gate_round_agrees_with_flow_state_on_the_corpus():
    from flows import gate_state
    corpus = REPO / "flow" / "gate-notes.jsonl"
    for line in corpus.read_text().splitlines():
        text = json.loads(line)["text"]
        parsed = gate_state.parse_note(text)
        expected = (parsed.binding.round_kind, parsed.binding.round) if parsed.binding else None
        assert gate_round(text) == expected, text


# --- rendering ----------------------------------------------------------------------------

def stored(**fields):
    return {
        **submission("fixture-123abc", "spec", {"path": "fixture/docs/specs/design.md", "sha256": "c" * 64,
                                                "repository": "fixture:records", "blob": "b" * 40}),
        "round": 3, "input_sha256": "d" * 64,
        "recorded": {"at": "2026-11-22T12:00:00Z", "mode": "self",
                     "recorder": {"harness": "claude-code", "session": "claude-code:c1",
                                  "stamp": "claude-code/claude-opus-5-5", "source": "TASKS_AGENT",
                                  "binding": "session", "reason": "session-wide: may be the parent's model"}},
        "reviewer": {"harness": "claude-code", "session": "claude-code:c1", "label": "claude-code"},
        **fields,
    }


def test_report_keeps_the_reviewer_prose_in_spec_order():
    record = stored(findings=[*findings(), {"id": "C1", "severity": "critical", "kind": "defect",
                                            "title": "Data loss", "body": "Deletes rounds."}])
    report = render_report(record)
    headings = [line for line in report.splitlines() if line.startswith("## ")]
    assert headings == ["## Verdict", "## Reviewed revision", "## Findings", "## Prior rounds",
                        "## Consequences", "## Limits", "## Identity"]
    severities = [line for line in report.splitlines() if line.startswith("### ")]
    assert severities == ["### Critical", "### Important", "### Minor"]
    assert report.index("C1") < report.index("N1") < report.index("N2") < report.index("M1")
    for prose in ("Read the whole draft.\n\nRan no tests.", "A lost response, with a comma; and a semicolon.",
                  "The second call would publish again.", "The deadline affects **planning**.",
                  "Reviewer recommends: B (Before the base freeze) because The mapping holds names only.",
                  "When must names be settled?", "Still fails.", "both checked", "Planning can start.",
                  "Ran no tests.", "§3", "fixture:records", "fixture/docs/specs/design.md",
                  "claude-code/claude-opus-5-5", "session-wide: may be the parent's model",
                  "claude-code/claude-fable-5-2", "this session's setting", "1/C2", "executed"):
        assert prose in report, prose
    assert report.index("Credited: claude-code") < report.index("Recorder:") < report.index("Reviewer's claim:")
    assert render_report(json.loads(json.dumps(record))) == report


def test_handoff_names_the_address_each_finding_and_the_pointer():
    handoff = render_handoff(stored(), "e" * 64)
    assert handoff.splitlines() == [
        "fixture-123abc spec 3 — verdict: revise; findings: Important 2, Minor 1",
        "- N1 important: Retry loses a round (author decides)",
        "- N2 important: When to freeze names? (user decides)",
        "- M1 minor: Typo (author decides)",
        f"files:review-spec-3.json sha256:{'e' * 64}",
    ]
    assert review_note(stored()) == (
        "review: spec round 3 — verdict: revise; findings: Important 2, Minor 1; reviewer: claude-code")
    assert review_note(stored(findings=[], verdict="accept")).endswith("findings: none; reviewer: claude-code")
