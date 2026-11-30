"""`review show` follows each finding from the reviewer through the controller to the human."""

import json

from flows.review.decisions import task_history
from review_fixtures import HUMAN, SPEC, decide, decisions, file_ref, gate_entry, record, session


REPLACEMENT = b"# Design\n\nThe replacement draft: names freeze with the schema.\n"
QID = "6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f"


def eight_findings():
    important = [
        {"id": "N1", "severity": "important", "kind": "defect", "title": "Export keys content ids",
         "body": "The export stores content identities.", "reason": "They change on every edit."},
        {"id": "N2", "severity": "important", "kind": "decision", "title": "When to fix export field names",
         "body": "Planning needs stable names; the schema release freezes content.",
         "decision": {"decider": "user", "question": "When must the export field names be fixed?",
                      "options": [{"id": "A", "text": "before any planning"},
                                  {"id": "B", "text": "gate only the task that freezes the schema"}],
                      "recommendation": {"option": "B", "reason": "the export maps names to a source key, "
                                                                  "not to content"}}},
        {"id": "N3", "severity": "important", "kind": "decision", "title": "Who owns the exporter",
         "body": "Two teams could own it.",
         "decision": {"decider": "user", "question": "Which component owns the exporter?",
                      "recommendation": {"text": "the reader", "reason": "it owns the schema"}}},
    ]
    minors = [{"id": f"M{n}", "severity": "minor", "kind": "defect", "title": f"Minor {n}", "body": f"Fix {n}."}
              for n in range(1, 6)]
    return important + minors


PRIOR = [{"ref": "2/C1", "status": "resolved", "method": "read"},
         {"ref": "2/I1", "status": "resolved", "method": "executed", "note": "ran the parser"},
         {"ref": "1/M4", "status": "superseded", "method": "not-checked"},
         {"ref": "C2", "status": "open", "method": "read"}]


def show_json(scratch, project, *args):
    result = scratch.review(project["checkout"], "show", project["task"], *args, "--json")
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def finding(history, kind, n, finding_id):
    round_, = (r for r in history["rounds"] if (r["kind"], r["round"]) == (kind, n))
    return next(f for f in round_["findings"] if f["id"] == finding_id)


def replay(scratch, project):
    """Pre-cutover rounds 1–2, a revise round 3 with eight findings, the controller's
    dispositions at the replacement draft, an accepting round 4 and the human's adoption."""
    checkout, task = project["checkout"], project["task"]
    for n in (1, 2):
        scratch.tasks(checkout, "note", task, f"review: spec round {n} — verdict: revise; findings: Important 1; reviewer: codex")
    controller = scratch.reviewer(session(9))
    digest3 = record(scratch, project, findings=eight_findings(), prior=PRIOR, prior_scope="all earlier findings resolved as recorded",
                     env=scratch.reviewer(session(3)))
    project["spec"].write_bytes(REPLACEMENT)
    replacement = file_ref(project["spec"], REPLACEMENT)
    events = [{"type": "disposition", "finding": f["id"], "outcome": "addressed", "why": f"Fixed {f['id']}.",
               "revision": replacement} for f in eight_findings() if f["id"] not in ("N2", "N3")]
    events.insert(1, {"type": "disposition", "finding": "N2", "outcome": "decided",
                      "choice": "plan proceeds; gate only the schema freeze", "why": "Names are not content.",
                      "cost": "A late rename reopens one plan task.", "revision": replacement})
    events.insert(2, {"type": "disposition", "finding": "N3", "outcome": "decided", "choice": "the reader",
                      "why": "It owns the schema.", "revision": replacement})
    assert decide(scratch, project, "spec", 3, decisions(project, "spec", 3, digest3, events), env=controller).returncode == 0
    prior4 = [{"ref": f"3/{f['id']}", "status": "resolved", "method": "read"} for f in eight_findings()]
    digest4 = record(scratch, project, ref=replacement, verdict="accept", findings=[], prior=prior4,
                     name="round4.json", env=scratch.reviewer(session(4)))
    adoption = {"type": "adoption", "revision": replacement, "scope": "approved for planning",
                "human": {"words": "approved for planning, go ahead", "session": "codex:0000aaaa",
                          "at": "2026-11-13T18:00:00Z"}}
    result = decide(scratch, project, "spec", 4, decisions(project, "spec", 4, digest4, [adoption]), "adopt.json",
                    env=controller)
    assert result.returncode == 0, result.stderr
    project["spec"].write_bytes(REPLACEMENT + b"Edited after approval.\n")   # show never re-reads the draft
    return digest3


def test_the_replay_answers_the_n2_question_without_a_transcript(scratch, project):
    replay(scratch, project)
    history = show_json(scratch, project)
    n2 = finding(history, "spec", 3, "N2")
    assert n2["body"] == "Planning needs stable names; the schema release freezes content."
    assert n2["decision"]["question"] == "When must the export field names be fixed?"
    assert n2["decision"]["recommendation"] == {"option": "B", "reason": "the export maps names to a source key, "
                                                                        "not to content"}
    disposition, = n2["events"]
    assert (disposition["type"], disposition["outcome"], disposition["by"]) == ("disposition", "decided", "codex/gpt-6.2-astra@xhigh")
    assert n2["authority"]["kind"] == "adopted"
    assert n2["authority"]["scope"] == "approved for planning"
    assert n2["authority"]["human"]["words"] == "approved for planning, go ahead"
    assert n2["outcome"] == {"outcome": "decided", "choice": "plan proceeds; gate only the schema freeze",
                             "revision": disposition["revision"]}
    assert n2["rechecks"] == [{"round": 4, "status": "resolved", "method": "read"}]
    round3, = (r for r in history["rounds"] if r["round"] == 3)
    assert [p.get("target", p.get("label")) for p in round3["prior"]] == [
        "2/C1 (pre-cutover round 2)", "2/I1 (pre-cutover round 2)", "1/M4 (pre-cutover round 1)", "C2 (legacy label)"]
    assert [r["status"] for r in history["rounds"]] == ["note only", "note only", "recorded", "recorded"]

    text = scratch.review(project["checkout"], "show", project["task"], "--round", "3").stdout
    for expected in ("When must the export field names be fixed?",
                     "Reviewer recommends: B (gate only the task that freezes the schema) because the export "
                     "maps names to a source key, not to content",
                     "disposition by codex/gpt-6.2-astra@xhigh: decided — choice: plan proceeds",
                     'adopted by the human ("approved for planning")', "approved for planning, go ahead",
                     "not a per-finding ruling", "rechecked in round 4: resolved (read)",
                     "2/C1: resolved (read) — pre-cutover round 2"):
        assert expected in text, expected


def test_a_controller_action_after_a_human_choice_keeps_the_human_authority(scratch, project):
    digest = record(scratch, project)
    human = decisions(project, "spec", 1, digest, [{"type": "decision", "finding": "N2", "choice": "B",
                                                    "why": "Late freeze.", "human": HUMAN}])
    assert decide(scratch, project, "spec", 1, human).returncode == 0
    carried = decisions(project, "spec", 1, digest, [{"type": "disposition", "finding": "N2", "outcome": "addressed",
                                                      "choice": "B", "why": "Planned it."}])
    assert decide(scratch, project, "spec", 1, carried, "carried.json").returncode == 0
    n2 = finding(show_json(scratch, project), "spec", 1, "N2")
    assert n2["authority"] == {"kind": "human", "choice": "B", "words": HUMAN["words"],
                               "session": HUMAN["session"], "at": HUMAN["at"]}
    assert n2["outcome"]["outcome"] == "addressed" and n2["conflicts"] == []
    other = decisions(project, "spec", 1, digest, [{"type": "disposition", "finding": "N2", "outcome": "addressed",
                                                    "choice": "A", "why": "Changed my mind."}])
    assert decide(scratch, project, "spec", 1, other, "other.json").returncode == 0
    n2 = finding(show_json(scratch, project), "spec", 1, "N2")
    assert n2["authority"]["choice"] == "B"
    assert n2["conflicts"] == [{"set": 3, "choice": "A", "human_choice": "B"}]
    assert [e["type"] for e in n2["events"]] == ["decision", "disposition", "disposition"]
    assert "conflicts with the human's choice B" in scratch.review(project["checkout"], "show", project["task"]).stdout


def adopted(history, n=1, finding_id="N1"):
    return finding(history, "spec", n, finding_id)["authority"]["kind"] == "adopted"


def dispose(scratch, project, digest, revision, name, finding_id="N1"):
    document = decisions(project, "spec", 1, digest, [{"type": "disposition", "finding": finding_id,
                                                       "outcome": "addressed", "why": f"Fixed at {name}.",
                                                       "revision": revision}])
    result = decide(scratch, project, "spec", 1, document, f"{name}.json")
    assert result.returncode == 0, result.stderr


def adopt(scratch, project, digest, revision, name):
    document = decisions(project, "spec", 1, digest, [{"type": "adoption", "revision": revision,
                                                       "scope": "approved for planning", "human": HUMAN}])
    result = decide(scratch, project, "spec", 1, document, f"{name}.json")
    assert result.returncode == 0, result.stderr


def test_an_adoption_before_the_disposition_does_not_link_it(scratch, project):
    digest = record(scratch, project)
    revision = file_ref(project["spec"], SPEC)
    adopt(scratch, project, digest, revision, "early")
    dispose(scratch, project, digest, revision, "late")
    assert not adopted(show_json(scratch, project))
    assert finding(show_json(scratch, project), "spec", 1, "N1")["authority"]["kind"] == "author"


def test_identical_bytes_at_another_path_are_not_adopted(scratch, project):
    digest = record(scratch, project)
    copy = project["spec"].with_name("copy.md")
    copy.write_bytes(SPEC)
    dispose(scratch, project, digest, file_ref(project["spec"], SPEC), "fix")
    adopt(scratch, project, digest, file_ref(copy, SPEC), "copy")
    assert not adopted(show_json(scratch, project))
    adopt(scratch, project, digest, file_ref(project["spec"], SPEC), "right")
    assert adopted(show_json(scratch, project))


def test_equal_paths_in_two_repositories_link_only_the_gated_one(scratch, project):
    checkout, records = project["checkout"], project["records"]
    twin = checkout / "fixture" / "docs" / "specs" / "design.md"
    twin.parent.mkdir(parents=True)
    twin.write_bytes(SPEC)
    scratch.commit(checkout)
    digest = record(scratch, project)
    dispose(scratch, project, digest, file_ref(twin, SPEC), "code", "N1")
    dispose(scratch, project, digest, file_ref(project["spec"], SPEC), "records", "M1")
    blob = scratch.git(records, "hash-object", project["spec"])
    state, env = scratch.inbox([gate_entry(project["task"], QID, project["spec"], blob, checkout)])
    assert scratch.gate(checkout, "take", project["task"], QID, env=env).returncode == 0
    state.write_text(json.dumps({"entries": {}}))   # the relay entry is pruned; the marker remains
    history = show_json(scratch, project)
    assert not adopted(history, finding_id="N1")
    assert adopted(history, finding_id="M1")
    assert finding(history, "spec", 1, "M1")["authority"]["via"] == "gate"
    project["spec"].write_bytes(SPEC + b"Edited after the gate.\n")
    assert adopted(show_json(scratch, project), finding_id="M1")


def test_a_gate_without_a_marker_is_not_linked(scratch, project):
    digest = record(scratch, project)
    dispose(scratch, project, digest, file_ref(project["spec"], SPEC), "fix")
    blob = scratch.git(project["records"], "hash-object", project["spec"])
    scratch.tasks(project["checkout"], "note", project["task"],
                  f"gate: designed {project['spec']} — revision: {blob}; message: {QID}; surface: cli; round: spec 2")
    history = show_json(scratch, project)
    assert not adopted(history)
    gate, = history["gates"]
    assert gate["linked"] is False and gate["reason"] == "approval not linked: repository unknown"
    assert "approval not linked: repository unknown" in scratch.review(project["checkout"], "show", project["task"]).stdout


def test_filters_select_rounds_and_show_writes_nothing(scratch, project):
    replay(scratch, project)
    before = scratch.show(project["checkout"], project["task"])
    everything = show_json(scratch, project)
    assert [(r["kind"], r["round"]) for r in everything["rounds"]] == [("spec", n) for n in (1, 2, 3, 4)]
    assert [r["round"] for r in show_json(scratch, project, "--round", "3")["rounds"]] == [3]
    assert show_json(scratch, project, "--kind", "plan")["rounds"] == []
    assert show_json(scratch, project) == everything
    text = scratch.review(project["checkout"], "show", project["task"]).stdout
    assert text == scratch.review(project["checkout"], "show", project["task"]).stdout
    assert scratch.show(project["checkout"], project["task"]) == before


def synthetic(notes=(), files=()):
    return {"task": {"id": "fixture-123abc", "notes": [{"at": "2026-11-22T00:00:00Z", "text": t} for t in notes]},
            "files": list(files)}


def test_damaged_and_reserved_rounds_are_told_apart(tmp_path):
    marker = tmp_path / "round-spec-1.json"
    marker.write_text(json.dumps({"schema": 1, "kind": "round-reservation", "task": "fixture-123abc",
                                  "artifact_kind": "spec", "round": 1, "writer": {"command": "review",
                                  "input_sha256": "a" * 64}, "artifact": {"tree": "b" * 40}}))
    gate_marker = tmp_path / "round-spec-2.json"
    gate_marker.write_text(json.dumps({"schema": 1, "kind": "round-reservation", "task": "fixture-123abc",
                                       "artifact_kind": "spec", "round": 2,
                                       "writer": {"command": "flow-gate", "question": QID},
                                       "artifact": {"repository": "fixture:records", "path": "x.md", "blob": "c" * 40}}))
    show = synthetic(
        notes=[f"gate: designed x.md — revision: {'c' * 40}; message: {QID}; surface: cli; round: spec 2",
               "review: spec round 2 — verdict: accept; findings: none; reviewer: human"],
        files=[{"name": "round-spec-1.json", "path": str(marker), "bytes": 1},
               {"name": "round-spec-2.json", "path": str(gate_marker), "bytes": 1}])
    statuses = {r["round"]: r["status"] for r in task_history(show)["rounds"]}
    assert statuses == {1: "damaged: marker without a record or gate note", 2: "human gate"}
