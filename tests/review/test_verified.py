"""`flow-gate verdict note` derives the verified gate from every active typed impl round."""

import json

import pytest

from review_fixtures import (
    FLOW_STATE, HUMAN, decide, decisions, notes, record, session, tree_of, write_input,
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
        {"type": "decision", "finding": "N2", "choice": "B", "why": "Five, for slow hosts.", "human": HUMAN},
        addressed("C1", tree), addressed("N1", tree), addressed("N2", tree, choice="B"), addressed("M1", tree),
        {"type": "disposition", "finding": "M2", "outcome": "deferred", "owner": owner, "why": "Later."}]}


def dispose(scratch, project, reviewed, events=None, n=1, name="decisions.json"):
    document = decisions(project, "impl", n, reviewed["digest"], events or reviewed["events"])
    result = decide(scratch, project, "impl", n, document, name)
    assert result.returncode == 0, result.stderr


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


def test_an_older_gate_window_is_ignored(scratch, project):
    record(scratch, project, "impl", findings=FINDINGS)
    scratch.tasks(project["checkout"], "note", project["task"], "gate: implementing .worktrees/fix")
    accept(scratch, project)
    result = verdict_note(scratch, project)
    assert result.returncode == 0, result.stderr
    assert notes(scratch, project)[-1].endswith(f"review: none; reviewer: codex/gpt-6.2-astra session:codex:{session(2)}")


@pytest.mark.parametrize("events, message", [
    (lambda r: [e for e in r["events"] if e["type"] != "decision"], "N2 needs the user's decision"),
    (lambda r: [*r["events"][:3], addressed("N2", r["tree"], choice="A"), *r["events"][4:]], "choice A"),
    (lambda r: [*r["events"][:1], {**r["events"][1], "outcome": "rejected"}, *r["events"][2:]], "rejected"),
    (lambda r: [*r["events"][:3], {**r["events"][3], "outcome": "decided"}, *r["events"][4:]], "decided"),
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
    dispose(scratch, project, reviewed, events)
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
    refused = verdict_note(scratch, project)
    assert refused.returncode == 1 and "fingerprint" in refused.stderr


def hand_attach(scratch, project, name, content):
    path = scratch.root / "hand" / name
    path.parent.mkdir(exist_ok=True)
    path.write_text(content)
    scratch.tasks(project["checkout"], "attach", project["task"], path)


@pytest.mark.parametrize("damage, message", [
    ("note only", "only a review note"),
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
