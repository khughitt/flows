"""`flow-gate verdict note` derives the verified gate from every active typed impl round."""

from hashlib import sha256
import json
import os
from pathlib import Path
import sys

import pytest

from flows.review.render import render_report
from flows.review.rounds import reservation

from review_fixtures import (
    FLOW_STATE, GRANT, HUMAN, REPO, attach_decisions, decide, decisions, delegated, notes, record,
    secondary_commit, secondary_project, session, tree_of, relayed_record, submission, write_input,
)


FINDINGS = [
    {"id": "C1", "severity": "critical", "kind": "defect", "title": "Deletes rounds", "body": "Data loss."},
    {"id": "N1", "severity": "important", "kind": "defect", "title": "Retry, loses; a round", "body": "Lost."},
    {"id": "N2", "severity": "important", "kind": "decision", "title": "Which retry bound",
     "body": "Three or five attempts.",
     "decision": {"decider": "user", "question": "How many attempts?",
                  "options": [{"id": "A", "text": "three"}, {"id": "B", "text": "five"}],
                  "recommendation": {"option": "A", "reason": "The design says three."}}},
    {"id": "M1", "severity": "minor", "kind": "defect", "title": "Typo", "body": "Spelling."},
    {"id": "M2", "severity": "minor", "kind": "defect", "title": "Rename helper", "body": "Name it."},
]
CHECKS = "just test-one tests/review 12 passed"
RULING = {**HUMAN, "words": "B"}


def gate_env(scratch):
    return {**scratch.env, "FLOW_GATE_TASKS": scratch.executable, "FLOW_STATE_TASKS": scratch.executable}


def verdict_note(scratch, project, checks=CHECKS):
    return scratch.gate(project["checkout"], "verdict", "note", project["task"], "--checks", checks,
                        env=gate_env(scratch))


def fix(project, text="print('fixed')\n"):
    (project["checkout"] / "fix.py").write_text(text)


def addressed(finding, tree, **extra):
    return {"type": "disposition", "finding": finding, "outcome": "addressed", "why": f"Fixed {finding}.",
            "revision": {"tree": tree}, **extra}


@pytest.fixture
def owner(scratch, project):
    return scratch.tasks(project["checkout"], "add", "Follow-up", "--process", "direct")["id"]


@pytest.fixture
def reviewed(scratch, project, owner):
    """Round 1 revises five findings, the fixes land and are dispositioned, and a short
    accepting round 2 reviews the fixed tree."""
    digest = record(scratch, project, "impl", findings=FINDINGS, env=scratch.reviewer(session(1)))
    fix(project)
    tree = tree_of(scratch, project["checkout"])
    return {"digest": digest, "tree": tree, "owner": owner, "events": [
        {"type": "decision", "finding": "N2", "choice": "B", "why": "Five, for slow hosts.", "human": RULING},
        addressed("C1", tree), addressed("N1", tree), addressed("N2", tree, choice="B"), addressed("M1", tree),
        {"type": "disposition", "finding": "M2", "outcome": "deferred", "owner": owner, "why": "Later."}]}


def dispose(scratch, project, reviewed, events=None, n=1, name="decisions.json"):
    document = decisions(project, "impl", n, reviewed["digest"], events or reviewed["events"])
    result = decide(scratch, project, "impl", n, document, name)
    assert result.returncode == 0, result.stderr


def ruled_last(events):
    """The same events with the user's ruling after every disposition: `decide` refuses a
    disposition that contradicts a ruling already in force, so the gate's own comparison is
    reached only by one written before the user ruled."""
    return sorted(events, key=lambda event: event["type"] == "decision")


def accept(scratch, project, name="accept.json"):
    return record(scratch, project, "impl", verdict="accept", findings=[], prior=[], name=name,
                  env=scratch.reviewer(session(2)))


def test_the_gate_derives_every_active_round_including_a_short_final_accept(scratch, project, reviewed):
    dispose(scratch, project, reviewed)
    accept(scratch, project)
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    note = (f"gate: verified tree:{reviewed['tree']} — checks: {CHECKS}; review: "
            "important addressed 1/C1 Deletes rounds, important addressed 1/N1 Retry loses a round, "
            "important addressed 1/N2 Which retry bound, minor addressed 1/M1 Typo, "
            f"minor deferred {reviewed['owner']} 1/M2 Rename helper; "
            f"reviewer: codex/gpt-6.2-astra session:codex:{session(2)}")
    assert notes(scratch, project)[-1] == note
    assert result.stdout.strip() == f"verified tree:{reviewed['tree']}"
    judged = scratch.run(project["checkout"], FLOW_STATE, "check", note, check=False)
    assert (judged.returncode, judged.stdout.strip()) == (0, "gate verified")
    state = scratch.run(project["checkout"], FLOW_STATE, project["task"], "--json", check=False)
    assert json.loads(state.stdout)["state"] == "verified"


def test_a_relayed_accept_of_head_is_readable_but_needs_an_ordinary_review(scratch, project):
    checkout, task = project["checkout"], project["task"]
    commit = scratch.commit(checkout)
    tree = scratch.run(checkout, FLOW_STATE, "fingerprint", "--head").stdout.strip()
    assert tree == tree_of(scratch, checkout)
    stored = relayed_record(task, tree, commit)
    marker = reservation(task, "impl", 1, {"command": "review", "input_sha256": "c" * 64}, {"tree": tree})
    marker_path = write_input(scratch, marker, "round-impl-1.json")
    record_path = write_input(scratch, stored, "review-impl-1.json")
    report = record_path.with_suffix(".md")
    report.write_text(render_report(stored))
    scratch.tasks(checkout, "attach", task, marker_path, record_path, report, "--note",
                  "review: impl round 1 — verdict: accept; findings: none; reviewer: none")

    before = scratch.show(checkout, task)["task_revision"]
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and "non-relayed review" in refused.stderr, refused.stderr
    assert scratch.show(checkout, task)["task_revision"] == before

    history = scratch.review(checkout, "show", task, "--kind", "impl")
    assert history.returncode == 0, history.stderr
    for value in (commit, "conversation://fixture#review-1"):
        assert value in history.stdout
        assert value in report.read_text()
    assert "Reviewer's claim:" in report.read_text()

    accept(scratch, project)
    verified = verdict_note(scratch, project)
    assert verified.returncode == 0, verified.stderr
    assert verified.stdout.strip() == f"verified tree:{tree}"


@pytest.mark.parametrize("rollback", [
    False,
    pytest.param(True, marks=pytest.mark.skipif("FLOW_REVIEW_ROLLBACK_BIN" not in os.environ,
                                               reason="provide the forward revert’s bin directory")),
], ids=["enabled", "forward-revert"])
def test_recorded_relay_of_head_cannot_close_verification(scratch, project, rollback):
    checkout, task = project["checkout"], project["task"]
    commit = scratch.commit(checkout)
    tree = tree_of(scratch, checkout)
    relayed = write_input(scratch, submission(task, "impl", {"commit": commit}, verdict="accept",
                                            findings=[], prior=[]), "relayed.json")
    relay_args = ("record", task, relayed, "--relayed-from", "conversation://fixture#review-1")
    published = scratch.review(checkout, *relay_args)
    assert published.returncode == 0, published.stderr
    tool_bin = Path(os.environ["FLOW_REVIEW_ROLLBACK_BIN"]) if rollback else REPO / "bin"
    env = scratch.reviewer(session(2))
    gate_args = ("verdict", "note", task, "--checks", CHECKS)

    before = scratch.show(checkout, task)["task_revision"]
    history = scratch.run(checkout, sys.executable, tool_bin / "review", "show", task, env=env).stdout
    assert "conversation://fixture#review-1" in history and commit in history
    if rollback:
        unavailable = scratch.run(checkout, sys.executable, tool_bin / "review", *relay_args, check=False, env=env)
        assert unavailable.returncode == 2 and "unrecognized arguments" in unavailable.stderr
    refused = scratch.run(checkout, sys.executable, tool_bin / "flow-gate", *gate_args,
                          check=False, env=gate_env(scratch))
    assert refused.returncode == 1 and "non-relayed review" in refused.stderr, refused.stderr
    assert scratch.show(checkout, task)["task_revision"] == before

    ordinary = write_input(scratch, submission(task, "impl", {"tree": tree}, verdict="accept",
                                               findings=[], prior=[]), "ordinary.json")
    accepted = scratch.run(checkout, sys.executable, tool_bin / "review", "record", task, ordinary, env=env)
    assert accepted.stdout.startswith(f"recorded {task} impl 2")
    verified = scratch.run(checkout, sys.executable, tool_bin / "flow-gate", *gate_args, env=gate_env(scratch))
    assert verified.stdout.strip() == f"verified tree:{tree}"


def test_an_older_gate_window_is_ignored(scratch, project):
    record(scratch, project, "impl", findings=FINDINGS)
    scratch.tasks(project["checkout"], "note", project["task"], "gate: implementing .worktrees/fix")
    accept(scratch, project)
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert notes(scratch, project)[-1].endswith(f"review: none; reviewer: codex/gpt-6.2-astra session:codex:{session(2)}")


@pytest.mark.parametrize("events, message", [
    (lambda r: [e for e in r["events"] if e["type"] != "decision"], "N2 needs the user's decision"),
    (lambda r: ruled_last([*r["events"][:3], addressed("N2", r["tree"], choice="A"), *r["events"][4:]]), "choice A"),
    (lambda r: [*r["events"][:1], {**r["events"][1], "outcome": "rejected"}, *r["events"][2:]], "rejected"),
    (lambda r: [e for e in r["events"] if e["type"] != "decision" and e.get("finding") != "N2"]
     + [{"type": "disposition", "finding": "N2", "outcome": "decided", "choice": "B", "why": "Five."}],
     "N2 needs the user's decision"),
    (lambda r: [*r["events"][:2], {"type": "disposition", "finding": "N1", "outcome": "deferred",
                                   "owner": r["owner"], "why": "Later."}, *r["events"][3:]], "N1"),
    (lambda r: r["events"][:-1], "M2 has no disposition"),
])
def test_dispositions_the_gate_refuses(scratch, project, reviewed, events, message):
    dispose(scratch, project, reviewed, events(reviewed))
    accept(scratch, project)
    before = notes(scratch, project)
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and message in refused.stderr, refused.stderr
    assert notes(scratch, project) == before


def test_disagreement_names_both_choices(scratch, project, reviewed):
    events = [*reviewed["events"][:3], addressed("N2", reviewed["tree"], choice="A"), *reviewed["events"][4:]]
    dispose(scratch, project, reviewed, ruled_last(events))
    accept(scratch, project)
    refused = verdict_note(scratch, project)
    assert "choice A" in refused.stderr and "human chose B" in refused.stderr


@pytest.mark.parametrize("closed", [True, False])
def test_a_deferral_needs_an_open_owner(scratch, project, reviewed, closed):
    owner = reviewed["owner"]
    if closed:
        scratch.tasks(project["checkout"], "done", owner, "Finished elsewhere.")
    else:
        owner = "fixture-ffffff"
    dispose(scratch, project, reviewed, [*reviewed["events"][:-1], {**reviewed["events"][-1], "owner": owner}])
    accept(scratch, project)
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and "owner" in refused.stderr and owner in refused.stderr, refused.stderr


def test_the_latest_round_must_have_reviewed_the_working_tree(scratch, project, reviewed):
    dispose(scratch, project, reviewed)
    accept(scratch, project)
    fix(project, "print('changed after review')\n")
    moved = tree_of(scratch, project["checkout"])
    assert moved != reviewed["tree"]
    before = notes(scratch, project)
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1
    assert (f"impl round 2 reviewed tree {reviewed['tree']}, not the current fingerprint {moved}: "
            f"the gate binds to the tree the reviewer read; record a re-review of the change since "
            f"{reviewed['tree']} (`nodes/implementing.md`, Correct)") in refused.stderr, refused.stderr
    assert notes(scratch, project) == before

    # Following the named route: a re-review of the moved tree lets the gate pass.
    accept(scratch, project, name="generated.json")
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"verified tree:{moved}"


@pytest.fixture
def corrected_elsewhere(scratch, project):
    """Round 1 reads the primary tree and a data commit and finds one defect; its fix lands only
    in data and is dispositioned at the corrected commit (flows-7d1c06)."""
    other = secondary_project(scratch, project)
    first, _ = secondary_commit(scratch, other, "value = 1\n")
    tree = tree_of(scratch, project["checkout"])
    reviewer = scratch.reviewer(session(1))
    digest = record(scratch, project, "impl", ref={"tree": tree, "secondary": [first]}, findings=[FINDINGS[1]],
                    env=reviewer)
    second, second_tree = secondary_commit(scratch, other, "value = 2\n")
    dispose(scratch, project, {"digest": digest}, [
        {**addressed("N1", tree), "revision": {"tree": tree, "secondary": [second]}}])
    return {"tree": tree, "other": other, "second": second, "second_tree": second_tree, "reviewer": reviewer}


def recheck(scratch, project, corrected, **ref):
    return record(scratch, project, "impl", ref={"tree": corrected["tree"], **ref}, verdict="accept", findings=[],
                  prior=[], name="recheck.json", env=corrected["reviewer"])


def test_a_secondary_correction_needs_a_round_that_reviewed_it(scratch, project, corrected_elsewhere):
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1, refused.stdout
    assert (f"impl round 1: N1 was dispositioned at data:code tree {corrected_elsewhere['second_tree']}, which no "
            "impl round from 1 on reviewed") in refused.stderr
    # The same session's re-review of the corrected commit is round 2, and the gate passes.
    recheck(scratch, project, corrected_elsewhere, secondary=[corrected_elsewhere["second"]])
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert notes(scratch, project)[-1].startswith(
        f"gate: verified tree:{corrected_elsewhere['tree']} — checks: {CHECKS}; review: "
        "important addressed 1/N1 Retry loses a round; reviewer: ")


def test_a_correction_an_earlier_round_reviewed_stays_covered_after_a_later_one(scratch, project,
                                                                               corrected_elsewhere):
    """Round 2 read the corrected commit; round 3 reads a still later one. The round 1 disposition
    is not stale for naming the commit round 2 reviewed."""
    recheck(scratch, project, corrected_elsewhere, secondary=[corrected_elsewhere["second"]])
    third, _ = secondary_commit(scratch, corrected_elsewhere["other"], "value = 3\n")
    record(scratch, project, "impl", ref={"tree": corrected_elsewhere["tree"], "secondary": [third]},
           verdict="accept", findings=[], prior=[], name="third.json", env=scratch.reviewer(session(3)))
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr


def test_a_correction_superseded_before_its_re_review_is_dispositioned_again(scratch, project,
                                                                             corrected_elsewhere):
    """N1 is dispositioned at one commit, the secondary moves on, and round 2 reads the later
    commit. The refusal names both ways through; the cheap one is a disposition at the commit
    round 2 read (flows-7d1c06 review I2)."""
    third, _ = secondary_commit(scratch, corrected_elsewhere["other"], "value = 3\n")
    digest = recheck(scratch, project, corrected_elsewhere, secondary=[third])
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1, refused.stdout
    assert (f"record a review whose `secondary` names commit {corrected_elsewhere['second']['commit']}, or, if "
            "a commit a round did review carries the correction, a disposition that names that commit"
            ) in " ".join(refused.stderr.split())
    tree = corrected_elsewhere["tree"]
    again = {**addressed("N1", tree), "why": "Carried by the commit round 2 read.",
             "revision": {"tree": tree, "secondary": [third]}}
    first = scratch.show(project["checkout"], project["task"])
    first_digest = sha256(next(Path(item["path"]) for item in first["files"]
                               if item["name"] == "review-impl-1.json").read_bytes()).hexdigest()
    dispose(scratch, project, {"digest": first_digest}, [again], name="again.json")
    assert digest and verdict_note(scratch, project).returncode == 0


def test_a_later_round_of_the_primary_alone_does_not_cover_a_secondary_correction(scratch, project,
                                                                                    corrected_elsewhere):
    record(scratch, project, "impl", verdict="accept", findings=[], prior=[], name="primary.json",
           env=scratch.reviewer(session(2)))
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and "which no impl round from 1 on reviewed" in refused.stderr


def test_the_latest_rounds_secondary_commit_must_still_bind(scratch, project, corrected_elsewhere):
    second = corrected_elsewhere["second"]
    recheck(scratch, project, corrected_elsewhere, secondary=[second])
    commit = second["commit"]
    (corrected_elsewhere["other"] / ".git" / "objects" / commit[:2] / commit[2:]).unlink()
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and "impl round 2" in refused.stderr and "data:code" in refused.stderr
    assert not any(note.startswith("gate: verified") for note in notes(scratch, project))


def test_a_stored_secondary_tree_its_commit_no_longer_reads_as_is_refused(scratch, project):
    """The stored tree is what the round is keyed on; the gate reads the commit again."""
    other = secondary_project(scratch, project)
    entry, tree = secondary_commit(scratch, other, "value = 1\n")
    record(scratch, project, "impl", ref={"tree": tree_of(scratch, project["checkout"]), "secondary": [entry]},
           verdict="accept", findings=[], prior=[], env=scratch.reviewer(session(1)))
    stored, = (Path(item["path"]) for item in scratch.show(project["checkout"], project["task"])["files"]
               if item["name"] == "review-impl-1.json")
    assert tree in stored.read_text()
    stored.write_text(stored.read_text().replace(tree, "e" * 40))
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1, refused.stdout
    assert f"stored data:code tree {'e' * 40} for commit {entry['commit']}, which now reads as tree {tree}" \
        in refused.stderr


def hand_attach(scratch, project, name, content):
    path = scratch.root / "hand" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(content)
    scratch.tasks(project["checkout"], "attach", project["task"], path)


NOTE_ONLY = ("Impl round {n} has a review note but no typed record. `review record` cannot repair it and would "
             "leave round {n} unresolved. See \"Note-only review rounds\" in `docs/flow-machine.md`.")


@pytest.mark.parametrize("n", [1, 2])
def test_a_note_only_round_is_refused_without_advising_review_record(scratch, project, n):
    if n > 1:
        accept(scratch, project)
    scratch.tasks(project["checkout"], "note", project["task"],
                  f"review: impl round {n} — verdict: accept; findings: none; reviewer: codex")
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1, refused.stderr
    message = NOTE_ONLY.format(n=n)
    assert message in refused.stderr, refused.stderr
    assert f"leave round {n} unresolved" in refused.stderr and "Note-only review rounds" in refused.stderr
    assert "record the review with" not in refused.stderr, refused.stderr


@pytest.mark.parametrize("damage, message", [
    ("note only", "has a review note but no typed record"),
    ("marker without record", "a round marker without its record"),
    ("record without note", "a record without its review note"),
    ("old verdict", "pre-cutover flow-gate"),
    ("old verdict with its note", "pre-cutover flow-gate"),
])
def test_rounds_without_a_complete_typed_record_are_refused(scratch, project, damage, message):
    if damage == "note only":
        scratch.tasks(project["checkout"], "note", project["task"],
                      "review: impl round 1 — verdict: accept; findings: none; reviewer: codex")
    elif damage == "marker without record":
        hand_attach(scratch, project, "round-impl-1.json", json.dumps({"schema": 1, "kind": "round-reservation"}))
    elif damage == "record without note":
        record(scratch, project, "impl", verdict="accept", findings=[], prior=[])
        show = scratch.show(project["checkout"], project["task"])
        stored = json.loads(next(open(f["path"]).read() for f in show["files"] if f["name"] == "review-impl-1.json"))
        hand_attach(scratch, project, "review-impl-2.json", json.dumps({**stored, "round": 2}))
    else:
        hand_attach(scratch, project, "verdict-1.json", "{}")
        if damage.endswith("note"):
            scratch.tasks(project["checkout"], "note", project["task"],
                          "review: impl round 1 — verdict: accept; findings: none; reviewer: codex")
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and message in refused.stderr, refused.stderr


@pytest.mark.parametrize("count, named", [(1, "impl round 1 was"), (2, "impl rounds 1, 2 were")])
def test_a_round_recorded_before_the_gate_is_named_with_its_recovery(scratch, project, count, named):
    for n in range(1, count + 1):
        record(scratch, project, "impl", verdict="accept", findings=[], prior=[], name=f"early-{n}.json",
               env=scratch.reviewer(session(n)))
    scratch.tasks(project["checkout"], "note", project["task"], "gate: implementing .worktrees/fix")
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1, refused.stderr
    assert f"{named} recorded before the current gate opened" in refused.stderr, refused.stderr
    assert f"it records as impl round {count + 1}" in refused.stderr
    assert "--fallback-for claude-code:<agentId>" in refused.stderr
    assert "from a reviewer session that has not already recorded a review of this tree" in refused.stderr


def test_no_active_round_and_bad_checks_are_refused(scratch, project):
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and "no impl round" in refused.stderr
    accept(scratch, project)
    for checks in ("a; b", "two\nlines"):
        assert verdict_note(scratch, project, checks).returncode == 1


def test_the_old_writer_and_its_file_inputs_are_gone(scratch, project):
    env = gate_env(scratch)
    path = write_input(scratch, {"schema": 1}, "verdict.json")
    for args in (["verdict", "record", project["task"], path],
                 ["verdict", "note", project["task"], path, "--checks", CHECKS]):
        assert scratch.gate(project["checkout"], *args, env=env).returncode == 2


# --- the user's own ruling, from the user's own words --------------------------------------

def without_decision(reviewed):
    return [event for event in reviewed["events"] if event["type"] != "decision"]


def test_a_delegated_decision_does_not_pass_the_gate(scratch, project, reviewed):
    dispose(scratch, project, reviewed, without_decision(reviewed))
    attach_decisions(scratch, project, "impl", 1, reviewed["digest"], [
        {"type": "decision", "finding": "N2", "choice": "B", "delegated": delegated()}], 2)
    accept(scratch, project)
    before = notes(scratch, project)
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1, refused.stderr
    assert (f"impl round 1: N2 needs the user's own decision; the reviewer's delegated decision under grant "
            f"\"{GRANT}\" does not pass flow's verified gate; record the user's ruling with `review decide`"
            ) in refused.stderr
    assert notes(scratch, project) == before


@pytest.mark.parametrize("disposed", ["A", "B"])
def test_the_recorders_reading_of_the_users_words_is_not_the_users_choice(scratch, project, reviewed, disposed):
    words = "Please use B."
    events = [{"type": "decision", "finding": "N2", "choice": "A", "human": {**HUMAN, "words": words}},
              *[addressed("N2", reviewed["tree"], choice=disposed) if e.get("finding") == "N2" else e
                for e in without_decision(reviewed)]]
    dispose(scratch, project, reviewed, ruled_last(events))
    accept(scratch, project)
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1
    assert (f'impl round 1: N2\'s choice A is the recorder\'s reading of the user\'s words "{words}"; record the '
            "user's words as the choice, or ask the user to answer with an option id") in refused.stderr
    shown = " ".join(scratch.review(project["checkout"], "show", project["task"], "--kind", "impl").stdout.split())
    assert f'decided by the human: A (recorder\'s reading) — "{words}"' in shown


def test_the_users_whole_answer_recorded_as_the_choice_passes(scratch, project, reviewed):
    words = "Please use B."
    events = [{"type": "decision", "finding": "N2", "choice": words, "human": {**HUMAN, "words": words}},
              *[addressed("N2", reviewed["tree"], choice=words) if e.get("finding") == "N2" else e
                for e in without_decision(reviewed)]]
    dispose(scratch, project, reviewed, events)
    accept(scratch, project)
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert "important addressed 1/N2 Which retry bound" in notes(scratch, project)[-1]


# --- a decision finding settled with `decided` -----------------------------------------------

AUTHOR_DECISION = {"id": "M3", "severity": "minor", "kind": "decision", "title": "Keep or emit the field",
                   "body": "Either works.",
                   "decision": {"decider": "author", "question": "Keep the field?",
                                "options": [{"id": "keep", "text": "keep"}, {"id": "emitted", "text": "emit it"}],
                                "recommendation": {"option": "keep", "reason": "No reader needs it."}}}


@pytest.mark.parametrize("severity, text", [("minor", "minor addressed"), ("important", "important addressed")])
def test_an_authors_decided_decision_passes_as_addressed(scratch, project, severity, text):
    finding = {**AUTHOR_DECISION, "severity": severity}
    digest = record(scratch, project, "impl", findings=[finding], env=scratch.reviewer(session(1)))
    dispose(scratch, project, {"digest": digest}, [
        {"type": "disposition", "finding": "M3", "outcome": "decided", "choice": "keep", "why": "No reader."}])
    accept(scratch, project)
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert f"review: {text} 1/M3 Keep or emit the field;" in notes(scratch, project)[-1]


def test_the_users_decided_decision_passes_with_the_humans_ruling(scratch, project, reviewed):
    events = [*reviewed["events"][:3],
              {"type": "disposition", "finding": "N2", "outcome": "decided", "choice": "B", "why": "Five."},
              *reviewed["events"][4:]]
    dispose(scratch, project, reviewed, events)
    accept(scratch, project)
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert "important addressed 1/N2 Which retry bound" in notes(scratch, project)[-1]


def test_a_decided_decision_must_match_the_humans_choice(scratch, project, reviewed):
    events = [*reviewed["events"][:3],
              {"type": "disposition", "finding": "N2", "outcome": "decided", "choice": "A", "why": "Three."},
              *reviewed["events"][4:]]
    dispose(scratch, project, reviewed, ruled_last(events))
    accept(scratch, project)
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and "but the human chose B" in refused.stderr, refused.stderr


def test_a_ruling_without_a_revision_is_recorded_for_an_older_round_after_the_tree_moved(scratch, project, reviewed):
    dispose(scratch, project, reviewed, [e for e in reviewed["events"] if e.get("finding") != "N2"])
    fix(project, "print('moved on')\n")
    accept(scratch, project)
    assert tree_of(scratch, project["checkout"]) != reviewed["tree"]
    ruling = [reviewed["events"][0],
              {"type": "disposition", "finding": "N2", "outcome": "decided", "choice": "B", "why": "Five."}]
    dispose(scratch, project, reviewed, ruling, name="ruling.json")
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert "important addressed 1/N2 Which retry bound" in notes(scratch, project)[-1]


def test_a_refused_decision_finding_names_decided_as_a_way_through(scratch, project):
    digest = record(scratch, project, "impl", findings=[AUTHOR_DECISION], env=scratch.reviewer(session(1)))
    dispose(scratch, project, {"digest": digest}, [
        {"type": "disposition", "finding": "M3", "outcome": "rejected", "why": "Not a finding."}])
    accept(scratch, project)
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1, refused.stderr
    assert ("M3 is minor and rejected; the gate takes addressed, or deferred to an open owner, or decided"
            in refused.stderr), refused.stderr


def test_a_defect_finding_cannot_be_decided(scratch, project, reviewed):
    document = decisions(project, "impl", 1, reviewed["digest"], [
        {"type": "disposition", "finding": "M1", "outcome": "decided", "choice": "keep", "why": "Keep."}])
    refused = decide(scratch, project, "impl", 1, document, "defect-decided.json")
    assert refused.returncode != 0 and "M1 is a defect; only a decision finding is decided" in refused.stderr
