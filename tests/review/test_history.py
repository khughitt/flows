"""`review show` follows each finding from the reviewer through the controller to the human."""

import json

import pytest

from flows.review.decisions import task_history
from review_fixtures import (
    GRANT, HUMAN, SPEC, attach_decisions, bound_ref, decide, decisions, delegated, file_ref, gate_entry, record,
    session,
)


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

    text = " ".join(scratch.review(project["checkout"], "show", project["task"], "--round", "3").stdout.split())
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
    assert n2["authority"] == {"kind": "human", "choice": "B", "choice_source": "recorder", "words": HUMAN["words"],
                               "session": HUMAN["session"], "at": HUMAN["at"]}
    assert n2["outcome"]["outcome"] == "addressed" and n2["conflicts"] == []
    other = [{"type": "disposition", "finding": "N2", "outcome": "addressed", "choice": "A", "why": "Changed my mind."}]
    assert decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, other), "other.json").returncode == 1
    attach_decisions(scratch, project, "spec", 1, digest, other, 3)   # a conflict stored before `decide` refused one
    n2 = finding(show_json(scratch, project), "spec", 1, "N2")
    assert n2["authority"]["choice"] == "B"
    assert n2["conflicts"] == [{"set": 3, "choice": "A", "kind": "human", "decided": "B"}]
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
    text = scratch.review(project["checkout"], "show", project["task"]).stdout
    assert "approval not linked: repository unknown" in " ".join(text.split())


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


# --- delegated settlements ----------------------------------------------------------------

def text_of(scratch, project, *args):
    return " ".join(scratch.review(project["checkout"], "show", project["task"], *args).stdout.split())


def test_a_delegated_decision_stands_in_until_the_user_rules(scratch, project):
    digest = record(scratch, project)
    words = "Get a human review first."
    attach_decisions(scratch, project, "spec", 1, digest, [
        {"type": "decision", "finding": "N2", "choice": "B", "why": "Matches the table.",
         "delegated": delegated(words=words)}], 1)
    n2 = finding(show_json(scratch, project), "spec", 1, "N2")
    assert n2["authority"] == {"kind": "delegated", "choice": "B", "choice_source": "recorder", "decider": "reviewer",
                               "grant": GRANT, "message": "conversation://peer", "at": "2026-12-06T10:20:00Z",
                               "words": words}
    event, = n2["events"]
    assert (event["by"], event["choice_source"]) == ("reviewer", "recorder")
    attribution = (f'decided by the reviewer under grant "{GRANT}", standing in for the user: B (recorder\'s reading) '
                   f'— "{words}" (message conversation://peer, 2026-12-06T10:20:00Z); not the user\'s own decision')
    text = text_of(scratch, project)
    assert f"set 1: {attribution}; why: Matches the table." in text
    assert f"Authority: {attribution}" in text
    ruling = {"type": "decision", "finding": "N2", "choice": "A", "human": {**HUMAN, "words": "A"}}
    assert decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, [ruling])).returncode == 0
    n2 = finding(show_json(scratch, project), "spec", 1, "N2")
    assert (n2["authority"]["kind"], n2["authority"]["choice"], n2["authority"]["choice_source"]) == ("human", "A", "words")


def test_a_delegate_without_words_records_only_the_choice(scratch, project):
    digest = record(scratch, project)
    attach_decisions(scratch, project, "spec", 1, digest, [
        {"type": "decision", "finding": "N2", "choice": "B", "delegated": delegated(message="M")}], 1)
    assert finding(show_json(scratch, project), "spec", 1, "N2")["authority"]["choice_source"] == "recorder"
    assert ('decided by the reviewer under grant "' + GRANT + '", standing in for the user: B — '
            "(message M, 2026-12-06T10:20:00Z); not the user's own decision") in text_of(scratch, project)


@pytest.mark.parametrize("words, choice, source", [
    ("B", "B", "words"),
    ("Freeze names before the base.", "Freeze names before the base.", "words"),
    ("N1: B. N6: yes.", "B", "recorder"),
])
def test_where_a_human_choice_comes_from(scratch, project, words, choice, source):
    digest = record(scratch, project)
    ruling = {"type": "decision", "finding": "N2", "choice": choice, "human": {**HUMAN, "words": words}}
    assert decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, [ruling])).returncode == 0
    n2 = finding(show_json(scratch, project), "spec", 1, "N2")
    assert n2["events"][0]["choice_source"] == n2["authority"]["choice_source"] == source
    marked = " (recorder's reading)" if source == "recorder" else ""
    assert f'decided by the human: {choice}{marked} — "{words}"' in text_of(scratch, project)


def test_a_disposition_conflicts_with_the_delegated_choice_in_force(scratch, project):
    digest = record(scratch, project)
    attach_decisions(scratch, project, "spec", 1, digest, [
        {"type": "decision", "finding": "N2", "choice": "B", "delegated": delegated()},
        {"type": "disposition", "finding": "N2", "outcome": "addressed", "choice": "A", "why": "Changed."}], 1)
    n2 = finding(show_json(scratch, project), "spec", 1, "N2")
    assert n2["conflicts"] == [{"set": 1, "choice": "A", "kind": "delegated", "decided": "B",
                                "decider": "reviewer", "grant": GRANT}]
    assert "conflicts with the reviewer's delegated choice B" in text_of(scratch, project)


def test_the_users_adoption_outranks_a_delegated_decision(scratch, project):
    digest = record(scratch, project)
    revision = bound_ref(scratch, project)
    attach_decisions(scratch, project, "spec", 1, digest, [
        {"type": "decision", "finding": "N2", "choice": "B", "delegated": delegated()},
        {"type": "disposition", "finding": "N2", "outcome": "decided", "choice": "B", "why": "As delegated.",
         "revision": revision},
        {"type": "adoption", "revision": revision, "scope": "approved for planning", "human": HUMAN}], 1)
    assert finding(show_json(scratch, project), "spec", 1, "N2")["authority"]["kind"] == "adopted"


def test_a_delegated_adoption_is_the_authority_only_without_the_users(scratch, project):
    revise = record(scratch, project)
    revision = bound_ref(scratch, project)
    accept = record(scratch, project, verdict="accept", findings=[], prior=[], name="accept.json",
                    env=scratch.reviewer(session(2)))
    attach_decisions(scratch, project, "spec", 1, revise, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed.", "revision": revision}], 1)
    attach_decisions(scratch, project, "spec", 2, accept, [
        {"type": "adoption", "revision": revision, "scope": "approved for planning",
         "delegated": {"decider": "reviewer", "grant": GRANT, "round": 2, "at": "2026-12-06T11:00:00Z"}}], 1)
    authority = finding(show_json(scratch, project), "spec", 1, "N1")["authority"]
    assert authority["kind"] == "delegated-adoption"
    assert authority["review"] == {"kind": "spec", "round": 2, "verdict": "accept",
                                   "reviewer": "codex/gpt-6.2-astra@xhigh"}
    assert authority["delegated"]["grant"] == GRANT


def test_a_clean_accepting_round_shows_its_delegated_approval(scratch, project):
    """The band-dccf64 replay: a reviewer's accept stands in for the user's approval of a spec,
    recorded against the round that has no findings."""
    record(scratch, project)
    accept = record(scratch, project, verdict="accept", findings=[], prior=[], name="accept.json",
                    env=scratch.reviewer(session(2)))
    revision = bound_ref(scratch, project)
    grant = "fixture note 2026-11-25T15:46:24Z"
    attach_decisions(scratch, project, "spec", 2, accept, [
        {"type": "adoption", "revision": revision, "scope": "approved for planning",
         "delegated": {"decider": "reviewer", "grant": grant, "round": 2, "at": "2026-11-25T16:18:43Z"}}], 1)
    round_, = show_json(scratch, project, "--kind", "spec", "--round", "2")["rounds"]
    assert round_["findings"] == []
    adopted_, = round_["adoptions"]
    assert adopted_["kind"] == "delegated-adoption" and adopted_["set"] == 1
    assert adopted_["revision"] == revision and adopted_["scope"] == "approved for planning"
    assert adopted_["delegated"] == {"decider": "reviewer", "grant": grant, "round": 2, "at": "2026-11-25T16:18:43Z"}
    assert adopted_["review"] == {"kind": "spec", "round": 2, "verdict": "accept", "reviewer": "codex/gpt-6.2-astra@xhigh"}
    text = text_of(scratch, project, "--kind", "spec", "--round", "2")
    assert (f'Adoptions: set 1: adopted by the reviewer under grant "{grant}" ("approved for planning") with '
            f"fixture:records fixture/docs/specs/design.md blob {revision['blob']}: spec round 2 accept by "
            "codex/gpt-6.2-astra@xhigh (2026-11-25T16:18:43Z); standing in for the user, not the user's own approval"
            ) in text


def test_a_round_lists_the_users_adoption_too(scratch, project):
    replay(scratch, project)
    round4, = show_json(scratch, project, "--round", "4")["rounds"]
    adopted_, = round4["adoptions"]
    assert adopted_["kind"] == "adopted" and adopted_["human"]["words"] == "approved for planning, go ahead"
    assert 'Adoptions: set 1: adopted by the human ("approved for planning")' in text_of(scratch, project, "--round", "4")
