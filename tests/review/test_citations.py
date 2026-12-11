"""`task_decision`: a review event cites the tasks named decision behind it, checked when written."""

import pytest

from flows.review.citations import check_citations
from flows.review.contracts import ContractError
from review_fixtures import (
    GRANT, SPEC, answer, decide, decisions, delegated, file_ref, notes, open_decision,
    record,
)


MISSING = "0b5e3c2a-1f4d-4e6a-8b7c-9d0e1f2a3b4c"
RECORDED = "recorded"


def human(decision, words, at):
    return {"words": words, "message": f"tasks decision {decision}", "at": at}


def ruling(decision, words, at, choice="B"):
    return {"type": "decision", "finding": "N2", "choice": choice, "human": human(decision, words, at),
            "task_decision": decision}


def adoption(revision, decision, words, at):
    return {"type": "adoption", "revision": revision, "scope": "approved for planning",
            "human": human(decision, words, at), "task_decision": decision}


def outcome(scratch, project, event, name="cited.json"):
    """What `decide` does with one event: RECORDED when every check passed and the set was
    published, otherwise the refusal it prints, having written nothing."""
    digest = record(scratch, project)
    before = notes(scratch, project)
    result = decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, [event]), name)
    if result.returncode == 0:
        assert result.stdout.split()[0] == "recorded", result.stdout
        return RECORDED
    assert notes(scratch, project) == before
    return result.stderr


def expect(message, result):
    assert result == RECORDED if message == RECORDED else message in result, result


def test_a_reply_that_names_an_option_is_the_quote_and_fixes_the_choice(scratch, project):
    decision = open_decision(scratch, project, "question")
    at = answer(scratch, project, decision, "--reply", "B")
    assert RECORDED == outcome(scratch, project, ruling(decision, "B", at))
    assert "name option B" in outcome(scratch, project, ruling(decision, "B", at, choice="A"), "a.json")
    assert "are not the answer to tasks decision" in outcome(scratch, project, ruling(decision, "B.", at), "words.json")
    assert "was answered (" in outcome(scratch, project, ruling(decision, "B", "2026-01-01T00:00:00Z"), "at.json")


def test_a_longer_reply_is_quoted_whole_and_read_by_the_recorder(scratch, project):
    decision = open_decision(scratch, project, "question")
    words = "N1: B. N6: yes."
    at = answer(scratch, project, decision, "--reply", words)
    assert RECORDED == outcome(scratch, project, ruling(decision, words, at))


def test_a_citation_names_an_answered_decision_of_this_task(scratch, project):
    opened = open_decision(scratch, project, "question")
    withdrawn = open_decision(scratch, project, "question", text="Another question?")
    scratch.tasks(project["checkout"], "decision", "withdraw", project["task"], withdrawn, "--reason", "Moot.")
    at = "2026-12-06T11:00:00Z"
    assert "not a decision of" in outcome(scratch, project, ruling(MISSING, "B", at))
    assert "still open" in outcome(scratch, project, ruling(opened, "B", at), "open.json")
    approval = open_decision(scratch, project, "approval", "--artifact-path", "fixture/docs/specs/design.md",
                             "--artifact-sha256", file_ref(project["spec"], SPEC)["sha256"])
    assert QUESTION_ROUTE in outcome(scratch, project, ruling(approval, "B", at), "approval.json")
    assert "withdrawn" in outcome(scratch, project, ruling(withdrawn, "B", at), "withdrawn.json")


QUESTION_ROUTE = ("an approval adopts a revision and does not rule a finding; ask the finding as a question decision "
                  '(`tasks decision open <task> --kind question --origin workflow --text "<question>"`) and cite '
                  "its reply")
A_DECISION_CITES = "; a decision event cites a question's reply or a suggestion's accept or decline"
AN_ADOPTION_CITES = "; an adoption cites an accepted approval"


@pytest.mark.parametrize("kind, flag, cited_by, message", [
    ("suggestion", "--accept", "decision", RECORDED),
    ("suggestion", "--decline", "decision", RECORDED),
    ("approval", "--accept", "decision", QUESTION_ROUTE),
    ("approval", "--decline", "decision", QUESTION_ROUTE),
    ("question", "--reply", "adoption", "resolved by reply" + AN_ADOPTION_CITES),
    ("approval", "--decline", "adoption", "resolved by decline" + AN_ADOPTION_CITES),
    ("drop", "--decline", "decision", "resolved by decline" + A_DECISION_CITES),
])
def test_each_event_cites_only_its_kind_of_answer(scratch, project, kind, flag, cited_by, message):
    spec = file_ref(project["spec"], SPEC)
    pin = ["--artifact-path", "fixture/docs/specs/design.md", "--artifact-sha256", spec["sha256"]]
    decision = open_decision(scratch, project, kind, *(pin if kind == "approval" else []))
    at = answer(scratch, project, decision, flag, "B")
    event = ruling(decision, "B", at) if cited_by == "decision" else adoption(spec, decision, "B", at)
    expect(message, outcome(scratch, project, event))


def approved(scratch, project, *pin):
    decision = open_decision(scratch, project, "approval", *pin)
    return decision, answer(scratch, project, decision, "--accept", "Approved.")


@pytest.mark.parametrize("path, message", [
    ("fixture/docs/specs/design.md", RECORDED),
    ("docs/specs/design.md", RECORDED),
    ("fixture/docs/specs/other.md", "does not pin"),
])
def test_a_sha256_pin_names_the_adopted_file(scratch, project, path, message):
    spec = file_ref(project["spec"], SPEC)
    decision, at = approved(scratch, project, "--artifact-path", path, "--artifact-sha256", spec["sha256"])
    expect(message, outcome(scratch, project, adoption(spec, decision, "Approved.", at)))


def test_a_sha256_pin_names_the_adopted_bytes(scratch, project):
    decision, at = approved(scratch, project, "--artifact-path", "fixture/docs/specs/design.md",
                            "--artifact-sha256", "f" * 64)
    event = adoption(file_ref(project["spec"], SPEC), decision, "Approved.", at)
    assert "does not pin" in outcome(scratch, project, event)


def test_a_commit_pin_names_the_adopted_blob(scratch, project):
    records = project["records"]
    first = scratch.git(records, "rev-parse", "HEAD")
    project["spec"].write_bytes(SPEC + b"Revised.\n")
    second = scratch.commit(records)
    project["spec"].write_bytes(SPEC)
    revision = file_ref(project["spec"], SPEC)
    for commit, message in ((first, RECORDED), (second, "holds blob")):
        decision, at = approved(scratch, project, "--artifact-repo", "records", "--artifact-path",
                                "fixture/docs/specs/design.md", "--artifact-commit", commit)
        expect(message, outcome(scratch, project, adoption(revision, decision, "Approved.", at), f"{commit}.json"))


def test_a_commit_pin_where_the_path_was_a_directory_names_no_file(scratch, project):
    records, spec = project["records"], project["spec"]
    spec.unlink()
    spec.mkdir()
    (spec / "part.md").write_bytes(SPEC)
    directory = scratch.commit(records)
    (spec / "part.md").unlink()
    spec.rmdir()
    spec.write_bytes(SPEC)
    scratch.commit(records)
    decision, at = approved(scratch, project, "--artifact-repo", "records", "--artifact-path",
                            "fixture/docs/specs/design.md", "--artifact-commit", directory)
    result = outcome(scratch, project, adoption(file_ref(spec, SPEC), decision, "Approved.", at))
    assert f"{directory}:fixture/docs/specs/design.md is not a file" in result, result


# --- delegated resolutions, on snapshot data until tasks records them (tasks-fdb39d) -------

RESOLVED_AT = "2026-12-06T10:20:00Z"
ID = "7c1d2e3f-4a5b-4c6d-8e9f-0a1b2c3d4e5f"


def snapshot(decider=None, grant=GRANT, kind="question", outcome="reply", text="B"):
    resolution = {"id": MISSING, "type": "resolution", "at": RESOLVED_AT, "by": "codex/gpt-6.2-astra",
                  "subject": {"entry": ID}, "data": {"outcome": outcome, "text": text, "source": "direct"}}
    decision = {"id": ID, "type": "decision", "at": "2026-12-06T10:00:00Z", "by": "main",
                "subject": {"scope": "a" * 64}, "data": {"kind": kind, "origin": "workflow", "text": "Which?"},
                "state": "resolved", "resolution": resolution}
    if decider is not None:
        decision.update(decider=decider, grant=grant)
        resolution["decider"] = decider
    return [decision]


def still_open(**fields):
    """The task's decisions with the cited one not yet answered."""
    decision, = snapshot(**fields)
    return [{key: value for key, value in decision.items() if key != "resolution"} | {"state": "open"}]


def delegated_ruling(**fields):
    return {"type": "decision", "finding": "N2", "choice": "B", "task_decision": ID,
            "delegated": delegated(words="B", at=RESOLVED_AT, **fields)}


def check(event, tasks_decisions):
    check_citations([event], tasks_decisions, read_blob=None)


def test_a_delegated_event_cites_the_delegates_answer_under_the_same_grant():
    check(delegated_ruling(), snapshot("reviewer"))


@pytest.mark.parametrize("event, tasks_decisions, message", [
    (delegated_ruling(), snapshot(), "answered by the user"),
    (delegated_ruling(), snapshot("agent"), "answered by the agent"),
    (delegated_ruling(), snapshot("reviewer", grant="another note"), 'under grant "another note"'),
    (delegated_ruling(decider="agent"), snapshot("reviewer"), "answered by the reviewer"),
    ({**delegated_ruling(), "delegated": delegated(at=RESOLVED_AT)}, snapshot("reviewer"), "gives its words"),
    ({"type": "decision", "finding": "N2", "choice": "B", "task_decision": ID,
      "human": {"words": "B", "message": "m", "at": RESOLVED_AT}}, snapshot("reviewer"), "not by the user"),
])
def test_who_decided_must_agree_with_the_answer(event, tasks_decisions, message):
    with pytest.raises(ContractError, match=message):
        check(event, tasks_decisions)


def cited_by_the_user(event_type="decision"):
    settled = {"task_decision": ID, "human": {"words": "B", "message": "m", "at": RESOLVED_AT}}
    if event_type == "decision":
        return {"type": "decision", "finding": "N2", "choice": "B", **settled}
    return {"type": "adoption", "revision": {"path": "fixture/docs/specs/design.md"}, "scope": "approved", **settled}


@pytest.mark.parametrize("event, tasks_decisions, message", [
    (cited_by_the_user(), snapshot(kind="approval", outcome="accept"),
     f"N2: a decision event cannot cite approval decision {ID}: {QUESTION_ROUTE}"),
    (cited_by_the_user(), snapshot(kind="drop", outcome="decline"),
     f"N2: a decision event cannot cite drop decision {ID} resolved by decline{A_DECISION_CITES}"),
    (cited_by_the_user("adoption"), snapshot(),
     f"adoption of fixture/docs/specs/design.md: an adoption cannot cite question decision {ID} resolved by "
     f"reply{AN_ADOPTION_CITES}"),
    (cited_by_the_user(), still_open(kind="approval"),
     f"N2: a decision event cannot cite approval decision {ID}: {QUESTION_ROUTE}"),
    (cited_by_the_user(), snapshot(kind="approval", outcome="withdraw"),
     f"N2: a decision event cannot cite approval decision {ID}: {QUESTION_ROUTE}"),
    (cited_by_the_user(), still_open(kind="drop"),
     f"N2: a decision event cannot cite drop decision {ID}{A_DECISION_CITES}"),
    (cited_by_the_user("adoption"), still_open(),
     f"adoption of fixture/docs/specs/design.md: an adoption cannot cite question decision {ID}{AN_ADOPTION_CITES}"),
    (cited_by_the_user("adoption"), snapshot(outcome="withdraw"),
     f"adoption of fixture/docs/specs/design.md: an adoption cannot cite question decision {ID}{AN_ADOPTION_CITES}"),
    (cited_by_the_user(), still_open(), f"N2: tasks decision {ID} is still open; cite it once it is answered"),
    (cited_by_the_user(), snapshot(outcome="withdraw"), f"N2: tasks decision {ID} was withdrawn, not answered"),
    (cited_by_the_user("adoption"), still_open(kind="approval"),
     f"adoption of fixture/docs/specs/design.md: tasks decision {ID} is still open; cite it once it is answered"),
])
def test_a_refused_pairing_says_what_the_event_may_cite(event, tasks_decisions, message):
    with pytest.raises(ContractError) as refusal:
        check(event, tasks_decisions)
    assert str(refusal.value) == message


def test_a_human_event_cites_an_answer_with_no_recorded_decider():
    check({"type": "decision", "finding": "N2", "choice": "B", "task_decision": ID,
           "human": {"words": "B", "message": "m", "at": "2026-12-06T10:20:00+00:00"}}, snapshot())
