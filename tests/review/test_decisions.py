"""`review decide` publishes a controller's or human's decisions against one recorded review."""

from hashlib import sha256
import json

import pytest

from flows.review.contracts import validate_stored_decisions
from review_fixtures import (
    HUMAN, SPEC, attached, decide, decisions, file_ref, notes, pointer_of, proc_lock_waiters, record,
    session, tree_of, wait_until, write_input,
)


def test_decide_publishes_one_set_with_its_note(scratch, project):
    digest = record(scratch, project)
    events = [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Retries now read first.",
         "revision": file_ref(project["spec"], SPEC)},
        {"type": "decision", "finding": "N2", "choice": "B", "why": "Freeze late.", "human": HUMAN},
        {"type": "disposition", "finding": "M1", "outcome": "deferred", "owner": "fixture-0000aa",
         "why": "Spelling pass later."},
    ]
    result = decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, events))
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == f"recorded {project['task']} spec 1 set 1"
    show = scratch.show(project["checkout"], project["task"])
    raw = attached(show, "review-spec-1-decisions-1.json")
    assert pointer_of(result.stdout) == f"files:review-spec-1-decisions-1.json sha256:{sha256(raw).hexdigest()}"
    note = "review decisions: spec round 1 set 1 — disposition 2, decision 1; by: codex/gpt-6.2-astra@xhigh"
    assert notes(scratch, project)[-2:] == [f"attached: review-spec-1-decisions-1.json ({len(raw)} bytes)", note]
    stored = json.loads(raw)
    validate_stored_decisions(stored)
    assert stored["events"][0]["revision"] == {
        **file_ref(project["spec"], SPEC), "path": "fixture/docs/specs/design.md",
        "repository": "fixture:records", "blob": scratch.git(project["records"], "hash-object", project["spec"])}
    assert stored["events"][1] == events[1]
    assert stored["recorded"]["recorder"]["stamp"] == "codex/gpt-6.2-astra@xhigh"
    path = write_input(scratch, decisions(project, "spec", 1, digest, events), "decisions.json")
    assert stored["input_sha256"] == sha256(path.read_bytes()).hexdigest()


def test_identical_parallel_decisions_publish_one_set(scratch, project):
    digest = record(scratch, project)
    document = decisions(project, "spec", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Done."}])
    path = write_input(scratch, document, "decisions.json")
    with scratch.prefix_lock("fixture") as lock:
        processes = [scratch.start_review(project["checkout"], "decide", project["task"], "spec", 1, path,
                                          env=scratch.reviewer(session(n))) for n in (1, 2)]
        wait_until(lambda: len(proc_lock_waiters(lock)) == 2, "two parked decision attaches")
    results = [process.communicate(timeout=60) + (process.returncode,) for process in processes]
    assert [code for _, _, code in results] == [0, 0], [err for _, err, _ in results]
    assert sorted(out.split()[0] for out, _, _ in results) == ["already", "recorded"]
    assert len({pointer_of(out) for out, _, _ in results}) == 1
    texts = notes(scratch, project)
    assert sum(text.startswith("review decisions: spec round 1 set") for text in texts) == 1


def test_changed_input_publishes_a_later_set_and_a_rerun_finds_its_own(scratch, project):
    digest = record(scratch, project)
    first = decisions(project, "spec", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Done.",
         "revision": file_ref(project["spec"], SPEC)}])
    assert decide(scratch, project, "spec", 1, first).returncode == 0
    second = decisions(project, "spec", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "rejected", "why": "Not a defect."}])
    result = decide(scratch, project, "spec", 1, second, "second.json")
    assert result.stdout.splitlines()[0] == f"recorded {project['task']} spec 1 set 2", result.stderr
    project["spec"].write_bytes(SPEC + b"Moved on.\n")   # the retry is found before any live check
    again = decide(scratch, project, "spec", 1, first)
    assert again.returncode == 0 and again.stdout.splitlines()[0] == f"already recorded {project['task']} spec 1 set 1"
    fresh = decide(scratch, project, "spec", 1, {**first, "events": [{**first["events"][0], "why": "Again."}]}, "third.json")
    assert fresh.returncode == 1 and "never recorded" in fresh.stderr


@pytest.mark.parametrize("change, message", [
    (lambda d: {**d, "review": {**d["review"], "record_sha256": "0" * 64}}, "record_sha256"),
    (lambda d: {**d, "events": [{**d["events"][0], "finding": "Z9"}]}, "Z9"),
    (lambda d: {**d, "review": {**d["review"], "round": 2}}, "round 2"),
    (lambda d: {**d, "events": [{**d["events"][0], "outcome": "addressed", "owner": "fixture-0000aa"}]}, "owner"),
    (lambda d: {**d, "events": [{"type": "decision", "finding": "N1", "choice": "B", "human": HUMAN}]}, "N1"),
])
def test_decisions_that_do_not_match_the_review_write_nothing(scratch, project, change, message):
    digest = record(scratch, project)
    document = change(decisions(project, "spec", 1, digest, [
        {"type": "disposition", "finding": "N2", "outcome": "decided", "choice": "B", "why": "Late freeze."}]))
    before = notes(scratch, project)
    result = decide(scratch, project, "spec", document["review"]["round"], document)
    assert result.returncode == 1 and message in result.stderr, result.stderr
    assert notes(scratch, project) == before


def test_tree_revisions_must_be_the_working_fingerprint(scratch, project):
    digest = record(scratch, project, "impl")
    (project["checkout"] / "fix.py").write_text("print('fixed')\n")
    fixed = tree_of(scratch, project["checkout"])
    document = decisions(project, "impl", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed.", "revision": {"tree": fixed}}])
    assert decide(scratch, project, "impl", 1, document).returncode == 0
    (project["checkout"] / "fix.py").write_text("print('changed again')\n")
    stale = {**document, "events": [{**document["events"][0], "why": "Fixed again."}]}
    refused = decide(scratch, project, "impl", 1, stale, "stale.json")
    assert refused.returncode == 1 and "fingerprint" in refused.stderr


def test_a_renamed_records_spec_binds_at_its_commit_in_both_commands(scratch, project):
    records = project["records"]
    commit = scratch.git(records, "rev-parse", "HEAD")
    project["spec"].rename(project["spec"].with_name("renamed.md"))
    scratch.commit(records)
    pinned = file_ref("fixture/docs/specs/design.md", SPEC, commit=commit)
    digest = record(scratch, project, ref=pinned)
    document = decisions(project, "spec", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed.", "revision": pinned}])
    assert decide(scratch, project, "spec", 1, document).returncode == 0
    show = scratch.show(project["checkout"], project["task"])
    stored = json.loads(attached(show, "review-spec-1-decisions-1.json"))["events"][0]["revision"]
    reviewed = json.loads(attached(show, "review-spec-1.json"))["artifact"]["ref"]
    blob = scratch.git(records, "rev-parse", f"{commit}:fixture/docs/specs/design.md")
    assert (stored["repository"], stored["path"], stored["blob"]) == ("fixture:records", "fixture/docs/specs/design.md", blob)
    assert (reviewed["repository"], reviewed["path"], reviewed["blob"]) == (stored["repository"], stored["path"], stored["blob"])
    other = file_ref("beta/docs/specs/design.md", SPEC, commit=commit)
    refused = decide(scratch, project, "spec", 1, {**document, "events": [{**document["events"][0], "revision": other}]}, "o.json")
    assert refused.returncode == 1


def test_a_deleted_code_spec_binds_with_its_checkout_in_both_commands(scratch, project):
    checkout = project["checkout"]
    (checkout / "docs").mkdir()
    (checkout / "docs" / "design.md").write_bytes(SPEC)
    commit = scratch.commit(checkout)
    (checkout / "docs" / "design.md").unlink()
    scratch.commit(checkout)
    pinned = file_ref("docs/design.md", SPEC, commit=commit, repo=str(checkout))
    digest = record(scratch, project, ref=pinned)
    document = decisions(project, "spec", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed.", "revision": pinned}])
    assert decide(scratch, project, "spec", 1, document).returncode == 0
    show = scratch.show(checkout, project["task"])
    stored = json.loads(attached(show, "review-spec-1-decisions-1.json"))["events"][0]["revision"]
    reviewed = json.loads(attached(show, "review-spec-1.json"))["artifact"]["ref"]
    blob = scratch.git(checkout, "rev-parse", f"{commit}:docs/design.md")
    assert (stored["repository"], stored["path"], stored["blob"]) == ("fixture:code", "docs/design.md", blob)
    assert (reviewed["repository"], reviewed["path"], reviewed["blob"]) == ("fixture:code", "docs/design.md", blob)
    without_repo = {k: v for k, v in pinned.items() if k != "repo"}
    refused = decide(scratch, project, "spec", 1,
                     {**document, "events": [{**document["events"][0], "revision": without_repo, "why": "x"}]}, "n.json")
    assert refused.returncode == 1 and "fixture:records" in refused.stderr


def test_a_commit_pin_named_through_a_symlinked_alias_binds_in_both_commands(scratch, project):
    records = project["records"]
    commit = scratch.git(records, "rev-parse", "HEAD")
    alias = scratch.root / "alias"
    alias.symlink_to(records, target_is_directory=True)
    pinned = file_ref(alias / "fixture" / "docs" / "specs" / "design.md", SPEC, commit=commit)
    digest = record(scratch, project, ref=pinned)
    document = decisions(project, "spec", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed.", "revision": pinned}])
    result = decide(scratch, project, "spec", 1, document)
    assert result.returncode == 0, result.stderr
    show = scratch.show(project["checkout"], project["task"])
    for name, revision in (("review-spec-1.json", lambda d: d["artifact"]["ref"]),
                           ("review-spec-1-decisions-1.json", lambda d: d["events"][0]["revision"])):
        bound = revision(json.loads(attached(show, name)))
        assert (bound["repository"], bound["path"]) == ("fixture:records", "fixture/docs/specs/design.md"), name
