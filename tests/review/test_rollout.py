"""The rollout check for delegated review decisions: the installed flows reads every new form.

Before new-format decisions were written to the records, each host that reads them ran this
from its installed flows main checkout, holding the reader alone, where `decide` still refused
the new forms. It builds a task under a throwaway tasks registry, attaches sets holding a
delegated adoption, a delegated decision and a human decision citing a tasks decision, reads
them with `review show` (text and JSON) and `flow-gate verdict note`, and has `decide` write a
further new-format set, read back with the rest.
"""

import json

from review_fixtures import (
    GRANT, answer, attach_decisions, bound_ref, decide, decisions, delegated, file_ref, notes,
    open_decision, record, session, tree_of,
)


FINDINGS = [
    {"id": "N1", "severity": "important", "kind": "defect", "title": "Retry loses a round", "body": "Lost."},
    {"id": "N2", "severity": "important", "kind": "decision", "title": "Which retry bound",
     "body": "Three or five attempts.",
     "decision": {"decider": "user", "question": "How many attempts?",
                  "options": [{"id": "A", "text": "three"}, {"id": "B", "text": "five"}],
                  "recommendation": {"option": "A", "reason": "The design says three."}}},
]


def test_the_installed_flows_reads_and_writes_every_new_form(scratch, project):
    checkout, task = project["checkout"], project["task"]
    accept = record(scratch, project, verdict="accept", findings=[], prior=[], env=scratch.reviewer(session(1)))
    revision = bound_ref(scratch, project)
    attach_decisions(scratch, project, "spec", 1, accept, [
        {"type": "adoption", "revision": revision, "scope": "approved for planning",
         "delegated": {"decider": "reviewer", "grant": GRANT, "round": 1, "at": "2026-12-06T09:00:00Z"}}], 1)

    question = open_decision(scratch, project, "question", text="How many attempts: A three, or B five?")
    at = answer(scratch, project, question, "--reply", "B")
    digest = record(scratch, project, "impl", findings=FINDINGS, prior=[], env=scratch.reviewer(session(2)))
    (checkout / "fix.py").write_text("print('fixed')\n")
    tree = tree_of(scratch, checkout)
    dispositions = decisions(project, "impl", 1, digest, [
        {"type": "disposition", "finding": f, "outcome": "addressed", "why": f"Fixed {f}.", "revision": {"tree": tree},
         **({"choice": "B"} if f == "N2" else {})} for f in ("N1", "N2")])
    assert decide(scratch, project, "impl", 1, dispositions).returncode == 0
    attach_decisions(scratch, project, "impl", 1, digest, [
        {"type": "decision", "finding": "N2", "choice": "B", "delegated": delegated(words="B")},
        {"type": "decision", "finding": "N2", "choice": "B",
         "human": {"words": "B", "message": f"tasks decision {question}", "at": at}, "task_decision": question}], 2)
    record(scratch, project, "impl", verdict="accept", findings=[], prior=[], name="accept.json",
           env=scratch.reviewer(session(3)))

    shown = scratch.review(checkout, "show", task, "--json")
    assert shown.returncode == 0, shown.stderr
    rounds = {(r["kind"], r["round"]): r for r in json.loads(shown.stdout)["rounds"]}
    assert [a["kind"] for a in rounds["spec", 1]["adoptions"]] == ["delegated-adoption"]
    n2 = next(f for f in rounds["impl", 1]["findings"] if f["id"] == "N2")
    assert [e.get("by") for e in n2["events"]] == ["codex/gpt-6.2-astra@xhigh", "reviewer", "human"]
    assert n2["authority"] == {"kind": "human", "choice": "B", "choice_source": "words", "task_decision": question,
                               "words": "B", "message": f"tasks decision {question}", "at": at}
    text = " ".join(scratch.review(checkout, "show", task).stdout.split())
    assert f'adopted by the reviewer under grant "{GRANT}"' in text
    assert f'decided by the reviewer under grant "{GRANT}", standing in for the user: B — "B"' in text
    assert f'decided by the human: B — "B" (message tasks decision {question}, {at}); tasks decision {question}' in text

    env = {**scratch.env, "FLOW_GATE_TASKS": scratch.executable, "FLOW_STATE_TASKS": scratch.executable}
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "rollout fixture", env=env)
    assert gate.returncode == 0, gate.stderr
    assert notes(scratch, project)[-1].startswith(f"gate: verified tree:{tree} — checks: rollout fixture; review: "
                                                  "important addressed 1/N1")

    delegated_again = decisions(project, "spec", 1, accept, [
        {"type": "adoption", "revision": file_ref(project["spec"], project["spec"].read_bytes()),
         "scope": "approved for planning",
         "delegated": {"decider": "reviewer", "grant": GRANT, "round": 1, "at": "2026-12-06T09:30:00Z"}}])
    written = decide(scratch, project, "spec", 1, delegated_again, "delegated.json")
    assert written.returncode == 0, written.stderr
    assert notes(scratch, project)[-1].startswith("review decisions: spec round 1 set 2 — delegated adoption 1; by: ")
    shown = json.loads(scratch.review(checkout, "show", task, "--kind", "spec", "--json").stdout)
    assert [a["set"] for a in shown["rounds"][0]["adoptions"]] == [1, 2]
