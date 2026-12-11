"""`review decide` publishes a controller's or human's decisions against one recorded review."""

from hashlib import sha256
import json

import pytest

from flows.review.contracts import ContractError, validate_stored_decisions
from flows.review.decisions import DecisionSet, check_decisions, decisions_note
from review_fixtures import (
    GRANT, HUMAN, ROUTES_DECIDED_TREE, ROUTES_PINNED, ROUTES_SECONDARY, SPEC, attached, decide, decisions, delegated,
    file_ref, findings, notes, pointer_of, proc_lock_waiters, record, secondary_commit, secondary_project, session,
    tree_of, wait_until, write_input,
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


def test_a_commit_pinned_revision_that_misses_gets_pin_guidance(scratch, project):
    digest = record(scratch, project)
    commit = scratch.git(project["records"], "rev-parse", "HEAD")
    events = [{"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Done.",
               "revision": file_ref("docs/specs/design.md", SPEC, repo="records", commit=commit)}]
    refused = decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, events))
    assert refused.returncode == 1 and "never recorded" in refused.stderr
    assert ROUTES_PINNED in refused.stderr and "by commit, or decide" not in refused.stderr
    assert "begin with fixture/" in refused.stderr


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
    assert refused.stderr.rstrip().endswith(f"This decisions set was never recorded: {ROUTES_DECIDED_TREE}")


def test_a_disposition_names_the_corrected_secondary_commit(scratch, project):
    """The fix changes only another project's checkout; the disposition binds its commit (flows-7d1c06)."""
    checkout = project["checkout"]
    other = secondary_project(scratch, project)
    first, _ = secondary_commit(scratch, other, "value = 1\n")
    tree = tree_of(scratch, checkout)
    digest = record(scratch, project, "impl", ref={"tree": tree, "secondary": [first]})
    second, second_tree = secondary_commit(scratch, other, "value = 2\n")
    event = {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed in data.",
             "revision": {"tree": tree, "secondary": [second]}}
    result = decide(scratch, project, "impl", 1, decisions(project, "impl", 1, digest, [event]))
    assert result.returncode == 0, result.stderr
    show = scratch.show(checkout, project["task"])
    stored = json.loads(attached(show, "review-impl-1-decisions-1.json"))
    validate_stored_decisions(stored)
    assert stored["events"][0]["revision"] == {"tree": tree, "secondary": [{**second, "tree": second_tree}]}
    history = " ".join(scratch.review(checkout, "show", project["task"], "--kind", "impl").stdout.split())
    assert f"Revision: tree {tree} with data:code commit {first['commit']}" in history
    assert f"addressed, at tree {tree} with data:code commit {second['commit']} tree {second_tree}" in history

    missing = {**event, "why": "Fixed elsewhere.",
               "revision": {"tree": tree, "secondary": [{"repository": "data:code", "commit": "3" * 40}]}}
    refused = decide(scratch, project, "impl", 1, decisions(project, "impl", 1, digest, [missing]), "missing.json")
    assert refused.returncode == 1 and "data:code" in refused.stderr and ROUTES_SECONDARY in refused.stderr


def test_a_tree_decisions_input_inside_the_covered_tree_is_refused(scratch, project):
    digest = record(scratch, project, "impl")
    checkout = project["checkout"]
    inside = checkout / "decisions.json"
    inside.write_text(json.dumps(decisions(project, "impl", 1, digest, [
        {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed.",
         "revision": {"tree": tree_of(scratch, checkout)}}])))
    refused = scratch.review(checkout, "decide", project["task"], "impl", 1, inside)
    assert refused.returncode == 1
    assert "inside the covered tree; write it outside the repository or on an ignored path" in refused.stderr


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


# --- delegated settlements: the rules `decide` checks before publishing -------------------

AUTHOR_FINDING = {"id": "N3", "severity": "minor", "kind": "decision", "title": "Which flag name?",
                  "body": "Two names fit.", "decision": {"decider": "author", "question": "Which name?",
                                                          "recommendation": {"text": "--fast", "reason": "Short."}}}


def by_delegate(finding="N2", choice="B", **fields):
    return {"type": "decision", "finding": finding, "choice": choice, "why": "Matches the table.",
            "delegated": delegated(**fields)}


def adoption(revision, **fields):
    return {"type": "adoption", "revision": revision, "scope": "approved for planning",
            "delegated": {"decider": "reviewer", "grant": GRANT, "at": "2026-12-06T10:30:00Z", **fields}}


def refused(scratch, project, n, document, message, name="new.json"):
    before = notes(scratch, project)
    result = decide(scratch, project, "spec", n, document, name)
    assert result.returncode == 1 and message in result.stderr, result.stderr
    assert "decisions not recorded" in result.stderr
    assert notes(scratch, project) == before


def published(scratch, project, n, document, counts, name="new.json"):
    """`decide` publishes the set as given, with its revisions bound, and counts delegated events apart."""
    result = decide(scratch, project, "spec", n, document, name)
    assert result.returncode == 0, result.stderr
    number = int(result.stdout.splitlines()[0].split()[-1])
    stored = json.loads(attached(scratch.show(project["checkout"], project["task"]),
                                 f"review-spec-{n}-decisions-{number}.json"))
    assert [{k: v for k, v in e.items() if k != "revision"} for e in stored["events"]] == [
        {k: v for k, v in e.items() if k != "revision"} for e in document["events"]]
    assert notes(scratch, project)[-1] == (f"review decisions: spec round {n} set {number} — {counts}; "
                                           "by: codex/gpt-6.2-astra@xhigh")
    return stored


def test_a_delegated_decision_that_passes_every_rule_is_published(scratch, project):
    digest = record(scratch, project)
    published(scratch, project, 1, decisions(project, "spec", 1, digest, [by_delegate()]), "delegated decision 1")


def test_an_agent_adoption_with_a_session_is_published(scratch, project):
    digest = record(scratch, project)
    agent = adoption(file_ref(project["spec"], SPEC), decider="agent", session="codex:agent")
    stored = published(scratch, project, 1, decisions(project, "spec", 1, digest, [agent]), "delegated adoption 1")
    assert stored["events"][0]["revision"]["repository"] == "fixture:records"


def test_an_author_finding_is_settled_by_a_disposition_not_a_delegate(scratch, project):
    digest = record(scratch, project, findings=[*findings(), AUTHOR_FINDING])
    document = decisions(project, "spec", 1, digest, [by_delegate("N3", "--fast")])
    refused(scratch, project, 1, document, "N3 is the author's to decide")


def test_a_delegate_cannot_override_the_users_ruling(scratch, project):
    digest = record(scratch, project)
    human = {"type": "decision", "finding": "N2", "choice": "B", "human": HUMAN}
    same_document = decisions(project, "spec", 1, digest, [human, by_delegate(choice="A")])
    refused(scratch, project, 1, same_document, "N2 already has the user's decision")
    assert decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, [human])).returncode == 0
    later = decisions(project, "spec", 1, digest, [by_delegate(choice="A")])
    refused(scratch, project, 1, later, "N2 already has the user's decision", "later.json")


def test_a_round_belongs_only_to_an_adoption(scratch, project):
    digest = record(scratch, project)
    document = decisions(project, "spec", 1, digest, [by_delegate(round=1)])
    refused(scratch, project, 1, document, "only an adoption cites a round")


def test_a_reviewer_adoption_cites_its_accepting_round(scratch, project):
    digest = record(scratch, project)
    document = decisions(project, "spec", 1, digest, [adoption(file_ref(project["spec"], SPEC), message="m")])
    refused(scratch, project, 1, document, "a reviewer's adoption cites the round")


def test_the_cited_round_must_accept_the_adopted_revision(scratch, project):
    revise = record(scratch, project)
    revision = file_ref(project["spec"], SPEC)
    refused(scratch, project, 1, decisions(project, "spec", 1, revise, [adoption(revision, round=1)]),
            "spec round 1 is a revise round")
    refused(scratch, project, 1, decisions(project, "spec", 1, revise, [adoption(revision, round=9)]),
            "spec round 9 is not a recorded review", "missing.json")
    other = SPEC + b"Another draft.\n"
    elsewhere = project["spec"].with_name("other.md")
    elsewhere.write_bytes(other)
    accept = record(scratch, project, ref=file_ref(elsewhere, other), verdict="accept", findings=[], prior=[],
                    name="accept.json")
    refused(scratch, project, 2, decisions(project, "spec", 2, accept, [adoption(revision, round=2)]),
            "spec round 2 accepted", "elsewhere.json")
    published(scratch, project, 2, decisions(project, "spec", 2, accept, [adoption(file_ref(elsewhere, other), round=2)]),
              "delegated adoption 1", "right.json")


@pytest.mark.parametrize("settlement", [
    lambda: {"human": {**HUMAN, "words": "B"}},
    lambda: {"delegated": delegated(words=" B ")},
])
def test_words_that_name_an_option_fix_the_choice(scratch, project, settlement):
    digest = record(scratch, project)
    event = {"type": "decision", "finding": "N2", "choice": "A", **settlement()}
    refused(scratch, project, 1, decisions(project, "spec", 1, digest, [event]), "name option B")


# --- a disposition's choice against the decision in force ---------------------------------

RULED = {"type": "decision", "finding": "N2", "choice": "B", "human": {**HUMAN, "words": "B"}}
RULED_A = {**RULED, "choice": "A", "human": {**HUMAN, "words": "A"}}
WHOLE_ANSWER = "Freeze the names before the base; not at planning.\nKeep the \"mapping\"."
RULED_IN_WORDS = {**RULED, "choice": WHOLE_ANSWER, "human": {**HUMAN, "words": WHOLE_ANSWER}}
CONTRADICTS_THE_USER = 'N2: this disposition names choice A, but the user chose B; record choice "B"'


def disposition(choice=None, outcome="decided", finding="N2"):
    event = {"type": "disposition", "finding": finding, "outcome": outcome, "why": "Planned it."}
    return event if choice is None else {**event, "choice": choice}


def stored_set(events, number=1, kind="spec", n=1):
    return DecisionSet(kind, n, number, b"", {"events": events}, number)


def judge(events, stored=(), kind="spec"):
    """`check_decisions` on one document for round 1, after the stored sets given as event lists
    (numbered in order) or as sets of any review."""
    review = {"task": "fixture-0000aa", "round": 1, "artifact": {"kind": kind},
              "findings": [*findings(), AUTHOR_FINDING]}
    sets = [s if isinstance(s, DecisionSet) else stored_set(s, number, kind) for number, s in enumerate(stored, 1)]
    check_decisions({"review": {"kind": kind, "round": 1}, "events": events}, review, sets)


@pytest.mark.parametrize("events, stored, message", [
    ([RULED, disposition("A")], [], CONTRADICTS_THE_USER),
    ([disposition("A")], [[RULED]], CONTRADICTS_THE_USER),
    ([disposition("A", outcome="addressed")], [[RULED]], CONTRADICTS_THE_USER),
    ([disposition("B"), disposition("A")], [[RULED]], CONTRADICTS_THE_USER),
    ([disposition("A")], [[RULED, disposition("A")]], CONTRADICTS_THE_USER),
    ([by_delegate(), disposition("A")], [],
     'N2: this disposition names choice A, but the reviewer chose B; record choice "B"'),
    ([disposition("A")], [[by_delegate(decider="agent", session="codex:agent")]],
     'N2: this disposition names choice A, but the agent chose B; record choice "B"'),
    ([disposition("B")], [[by_delegate()], [RULED_A]],
     'N2: this disposition names choice B, but the user chose A; record choice "A"'),
    ([disposition("B")], [[RULED], [RULED_A]],
     'N2: this disposition names choice B, but the user chose A; record choice "A"'),
    ([disposition("A")], [[RULED], [by_delegate(choice="A")]], CONTRADICTS_THE_USER),
    ([disposition("B"), RULED], [[by_delegate(choice="A")]],
     "N2: this disposition names choice B, but the reviewer chose A, and this document's own decision on N2 comes "
     "after it; put the decision before the disposition"),
    ([RULED, disposition("A"), disposition("B")], [], CONTRADICTS_THE_USER),
    ([RULED, disposition("A"), {"type": "decision", "finding": "N3", "choice": "--fast", "human": HUMAN}], [],
     CONTRADICTS_THE_USER),
    ([RULED_A, disposition("A"), disposition("B"), RULED], [],
     "N2: this disposition names choice B, but the user chose A, and this document's own decision on N2 comes "
     "after it; put the decision before the disposition"),
    ([RULED_IN_WORDS, disposition("B")], [],
     f"N2: this disposition names choice B, but the user chose {WHOLE_ANSWER}; record choice "
     '"Freeze the names before the base; not at planning.\\nKeep the \\"mapping\\"."'),
])
def test_a_disposition_that_contradicts_the_decision_in_force_is_refused(events, stored, message):
    for kind in ("spec", "impl"):
        with pytest.raises(ContractError) as refusal:
            judge(events, stored, kind)
        assert str(refusal.value) == message


@pytest.mark.parametrize("events, stored", [
    ([RULED, disposition("B")], []),
    ([disposition("B")], [[RULED]]),
    ([RULED, disposition(outcome="addressed")], []),
    ([disposition(outcome="addressed")], [[RULED]]),
    ([disposition("A")], []),
    ([disposition("A")], [[disposition("C")]]),
    ([disposition("A"), RULED], []),
    ([disposition("B")], [[RULED, disposition("A")]]),
    ([disposition("A")], [[RULED], [RULED_A]]),
    ([disposition("B")], [[RULED], [by_delegate(choice="A")]]),
    ([RULED, disposition("B")], [[by_delegate(choice="A")]]),
    ([RULED, disposition("--fast", finding="N3")], []),
    ([disposition("A")], [stored_set([RULED], kind="impl"), stored_set([RULED], n=2)]),
    ([RULED_IN_WORDS, disposition(WHOLE_ANSWER)], []),
])
def test_a_disposition_that_agrees_with_or_precedes_the_decision_is_accepted(events, stored):
    judge(events, stored)


@pytest.mark.parametrize("kind", ["spec", "impl"])
def test_decide_refuses_a_contradicting_disposition_in_the_rulings_own_document(scratch, project, kind):
    digest = record(scratch, project, kind)
    before = notes(scratch, project)
    result = decide(scratch, project, kind, 1, decisions(project, kind, 1, digest, [RULED, disposition("A")]))
    assert result.returncode == 1
    assert result.stderr == f"review: {CONTRADICTS_THE_USER}; decisions not recorded\n"
    assert notes(scratch, project) == before


def test_decide_refuses_a_disposition_that_contradicts_a_stored_ruling(scratch, project):
    digest = record(scratch, project)
    assert decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, [RULED])).returncode == 0
    refused(scratch, project, 1, decisions(project, "spec", 1, digest, [disposition("A")]), CONTRADICTS_THE_USER)
    published(scratch, project, 1, decisions(project, "spec", 1, digest, [disposition("B")]), "disposition 1",
              "equal.json")


def test_decide_refuses_a_ruling_paraphrased_twice_in_one_set(scratch, project):
    """The shape of the set that prompted the rule: an uncited answer "Approve" read as one
    choice by the decision event and as another by the disposition beside it."""
    digest = record(scratch, project, "impl")
    events = [{"type": "decision", "finding": "N2", "choice": "Settle the names before the base freeze.",
               "why": "The approval's text asked for it.", "human": {**HUMAN, "words": "Approve"}},
              disposition("The names stay as committed on the branch.")]
    before = notes(scratch, project)
    result = decide(scratch, project, "impl", 1, decisions(project, "impl", 1, digest, events))
    assert result.returncode == 1
    assert result.stderr == ("review: N2: this disposition names choice The names stay as committed on the branch., "
                             "but the user chose Settle the names before the base freeze.; record choice "
                             '"Settle the names before the base freeze."; decisions not recorded\n')
    assert notes(scratch, project) == before


def test_the_note_counts_delegated_events_apart():
    document = {"review": {"kind": "spec", "round": 3}, "events": [
        {"type": "disposition"}, {"type": "decision", "human": {}}, {"type": "decision", "delegated": {}},
        {"type": "decision", "delegated": {}}, {"type": "adoption", "delegated": {}}]}
    assert decisions_note(document, 1, "codex") == (
        "review decisions: spec round 3 set 1 — disposition 1, decision 1, delegated decision 2, "
        "delegated adoption 1; by: codex")


SECOND_USER_FINDING = {
    "id": "N4", "severity": "important", "kind": "decision", "title": "Which output stream?",
    "body": "Stdout or stderr.",
    "decision": {"decider": "user", "question": "Where to write?",
                 "options": [{"id": "opt1", "text": "stderr"}, {"id": "opt2", "text": "stdout"}],
                 "recommendation": {"option": "opt1", "reason": "Keep stdout machine-readable."}},
}


def test_recorder_read_user_decision_publishes_and_warns_on_stderr(scratch, project):
    digest = record(scratch, project, "impl", findings=[*findings(), SECOND_USER_FINDING])
    events = [
        {"type": "decision", "finding": "N2", "choice": "B",
         "human": {**HUMAN, "words": "B: Before the base freeze"}},
        {"type": "decision", "finding": "N4", "choice": "opt1",
         "human": {**HUMAN, "words": "Line one\nLine two"}},
    ]
    document = decisions(project, "impl", 1, digest, events)
    result = decide(scratch, project, "impl", 1, document)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[0] == f"recorded {project['task']} impl 1 set 1"
    lines = result.stderr.splitlines()
    assert len(lines) == 2, result.stderr
    assert ("N2" in lines[0] and "choice B" in lines[0] and '"B: Before the base freeze"' in lines[0]
            and "flow's verified gate will refuse it" in lines[0]
            and "record the user's words as the choice" in lines[0] and "option id" in lines[0])
    assert ("N4" in lines[1] and "choice opt1" in lines[1] and '"Line one Line two"' in lines[1]
            and "flow's verified gate will refuse it" in lines[1])
    retry = decide(scratch, project, "impl", 1, document)
    assert retry.returncode == 0
    assert retry.stdout.splitlines()[0] == f"already recorded {project['task']} impl 1 set 1"
    assert retry.stderr.splitlines() == lines


@pytest.mark.parametrize("choice, words", [
    ("B", "B"),
    ("B", " B "),
    ("Please use B.", " Please use B. "),
])
def test_words_source_user_decision_emits_no_warning(scratch, project, choice, words):
    digest = record(scratch, project, "impl")
    events = [{"type": "decision", "finding": "N2", "choice": choice, "human": {**HUMAN, "words": words}}]
    result = decide(scratch, project, "impl", 1, decisions(project, "impl", 1, digest, events))
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def test_delegated_and_author_decided_decisions_emit_no_warning(scratch, project):
    digest = record(scratch, project, "impl", findings=[*findings(), AUTHOR_FINDING])
    events = [
        by_delegate("N2", "B", words="Please use B."),
        {"type": "decision", "finding": "N3", "choice": "--fast",
         "human": {**HUMAN, "words": "Use --fast please."}},
        {"type": "disposition", "finding": "M1", "outcome": "addressed", "why": "Fixed typo."},
    ]
    result = decide(scratch, project, "impl", 1, decisions(project, "impl", 1, digest, events))
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def test_spec_round_recorder_read_decision_emits_no_verified_gate_warning(scratch, project):
    digest = record(scratch, project, "spec")
    events = [{"type": "decision", "finding": "N2", "choice": "B",
               "human": {**HUMAN, "words": "B: Before the base freeze"}}]
    result = decide(scratch, project, "spec", 1, decisions(project, "spec", 1, digest, events))
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""


def test_retry_degrades_cleanly_when_another_review_attachment_is_unreadable(scratch, project):
    digest = record(scratch, project, "impl")
    events = [{"type": "decision", "finding": "N2", "choice": "B",
               "human": {**HUMAN, "words": "B: Before the base freeze"}}]
    document = decisions(project, "impl", 1, digest, events)
    first = decide(scratch, project, "impl", 1, document)
    assert first.returncode == 0, first.stderr
    broken = scratch.root / "broken" / "review-impl-2.json"
    broken.parent.mkdir(exist_ok=True)
    broken.write_text("{not valid json")
    scratch.tasks(project["checkout"], "attach", project["task"], str(broken))
    retry = decide(scratch, project, "impl", 1, document)
    assert retry.returncode == 0, retry.stderr
    assert retry.stdout.splitlines()[0] == f"already recorded {project['task']} impl 1 set 1"
    assert "Traceback" not in retry.stderr
