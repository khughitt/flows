"""Submitted and stored review documents have distinct validation rules."""

import json
from pathlib import Path
import re

import pytest

from flows.review.contracts import (
    ContractError, parse_decisions, parse_review, validate_stored_decisions,
    validate_stored_review,
)

from review_fixtures import relayed_record


TASK = "fixture-123abc"
SHA256 = "c" * 64


@pytest.fixture
def review():
    return {
        "schema": 1, "kind": "review-record", "task": TASK,
        "artifact": {"kind": "spec", "ref": {"path": "docs/spec.md", "sha256": SHA256}},
        "verdict": "revise", "summary": "Read **§5**, including setup.\n\nRan no tests.",
        "findings": [
            {"id": "N1", "severity": "important", "kind": "defect", "title": "Missing path",
             "body": "The first paragraph, with a comma.\n\nThe next paragraph."},
            {"id": "N2", "severity": "important", "kind": "decision", "title": "When to freeze?",
             "body": "The deadline affects planning.",
             "decision": {"decider": "user", "question": "When should it freeze?",
                          "recommendation": {"text": "Before publication", "reason": "Stable names."}}},
        ],
        "prior": [{"ref": "2/C1", "status": "resolved", "method": "read"}],
        "consequences": ["Planning can start."], "limits": ["No tests."],
    }


@pytest.fixture
def decisions():
    return {
        "schema": 1, "kind": "review-decisions",
        "review": {"task": TASK, "kind": "spec", "round": 3, "record_sha256": SHA256},
        "events": [
            {"type": "disposition", "finding": "N1", "outcome": "deferred",
             "owner": "fixture-123def", "why": "Requires the next release."},
            {"type": "decision", "finding": "N2", "choice": "Before publication",
             "human": {"words": "Before publication, please.", "session": "codex:session",
                       "at": "2026-11-22T12:00:00Z"}},
            {"type": "adoption", "revision": {"path": "draft.md", "sha256": SHA256},
             "scope": "Approved for planning",
             "human": {"words": "Approved.", "message": "conversation://message",
                       "at": "2026-11-22T12:05:00Z"}},
        ],
    }


def encode(value):
    return json.dumps(value, ensure_ascii=False).encode()


def test_prose_and_sparse_decisions_round_trip(review):
    assert parse_review(encode(review), TASK) == review


def _review_record_example(doc: str) -> str:
    examples = []
    for block in re.findall(r"^```json\n(.*?)^```$", doc, re.M | re.S):
        parsed = json.loads(block)
        if not isinstance(parsed, dict):
            raise ValueError(f"expected JSON object fence, got {type(parsed).__name__}")
        if parsed.get("kind") == "review-record":
            examples.append(block)
    (example,) = examples
    return example


def test_documented_example_is_a_valid_submission():
    doc = (Path(__file__).parents[2] / "docs" / "flow-machine.md").read_text()
    example = _review_record_example(doc)
    assert parse_review(example.encode(), "demo-a1b2c3")["verdict"] == "revise"


@pytest.mark.parametrize("doc, exc, match", [
    ("```json\n{\"kind\": \"stochastic-receipt\"}\n```\n", ValueError, "not enough values"),
    ("```json\n{\"kind\": \"review-record\"}\n```\n```json\n{\"kind\": \"review-record\"}\n```\n",
     ValueError, "too many values"),
    ("```json\n{\"kind\": \"review-record\"}\n```\n```json\n[1, 2]\n```\n",
     ValueError, "expected JSON object fence"),
    ("```json\n{not json\n```\n", json.JSONDecodeError, None),
])
def test_documented_example_selector_requires_one_valid_review_record(doc, exc, match):
    with pytest.raises(exc, match=match):
        _review_record_example(doc)


def test_option_recommendation_resolves_to_listed_id(review):
    decision = review["findings"][1]["decision"]
    decision["options"] = [{"id": "A", "text": "Before publication"}, {"id": "B", "text": "After"}]
    decision["recommendation"] = {"option": "A", "reason": "Stable names."}
    assert parse_review(encode(review), TASK) == review
    decision["recommendation"]["option"] = "C"
    with pytest.raises(ContractError):
        parse_review(encode(review), TASK)
    decision["recommendation"]["option"] = "A"
    decision["options"].append({"id": "A", "text": "Duplicate ID"})
    with pytest.raises(ContractError):
        parse_review(encode(review), TASK)


@pytest.mark.parametrize("mutation", [
    lambda value: value["findings"].append(value["findings"][0]),
    lambda value: value["findings"][1].pop("decision"),
    lambda value: value["findings"][0].update(decision=value["findings"][1]["decision"]),
    lambda value: value["findings"][0].update(title="two\nlines"),
    lambda value: value["artifact"]["ref"].update(repository="fixture:records"),
    lambda value: value["artifact"]["ref"].update(blob="a" * 40),
    lambda value: value["artifact"]["ref"].update(commit="main"),
    lambda value: value["artifact"]["ref"].update(tree="a" * 40),
    lambda value: value.update(round=1),
    lambda value: value.update(schema=True),
])
def test_bad_review_refused(review, mutation):
    mutation(review)
    with pytest.raises(ContractError):
        parse_review(encode(review), TASK)


SECONDARY = {"repository": "data:code", "commit": "d" * 40}


def impl(review, **ref):
    review["artifact"] = {"kind": "impl", "ref": {"tree": "a" * 40, **ref}}
    return review


def test_an_impl_review_names_secondary_repository_commits(review):
    """A review that also read another project's commit names it beside the primary tree (flows-7d1c06)."""
    other = {"repository": "sci:code", "commit": "e" * 40}
    assert parse_review(encode(impl(review, secondary=[SECONDARY, other])), TASK) == review
    assert parse_review(encode(impl(review)), TASK) == review


@pytest.mark.parametrize("secondary", [
    [],
    [SECONDARY, {**SECONDARY, "commit": "e" * 40}],
    [{"repository": "data:records", "commit": "d" * 40}],
    [{"repository": "data", "commit": "d" * 40}],
    [{"repository": "data:code", "commit": "main"}],
    [{"repository": "data:code"}],
    [{**SECONDARY, "tree": "f" * 40}],
    [{**SECONDARY, "path": "consumer.py"}],
])
def test_bad_secondary_entries_refused(review, secondary):
    with pytest.raises(ContractError):
        parse_review(encode(impl(review, secondary=secondary)), TASK)


def test_a_relayed_commit_ref_takes_no_secondary(review):
    review["artifact"] = {"kind": "impl", "ref": {"commit": "a" * 40, "secondary": [SECONDARY]}}
    with pytest.raises(ContractError):
        parse_review(encode(review), TASK)


def test_stored_secondary_entries_carry_their_covered_tree(review, decisions):
    recorder = {"harness": "none", "source": "none", "binding": "none"}
    at = "2026-11-22T12:00:00Z"
    bound = [{**SECONDARY, "tree": "f" * 40}]
    impl(review, secondary=bound).update(
        round=3, input_sha256=SHA256, recorded={"at": at, "mode": "self", "recorder": recorder},
        reviewer={"harness": "none", "label": "none"})
    validate_stored_review(review)
    review["artifact"]["ref"]["secondary"] = [SECONDARY]
    with pytest.raises(ContractError):
        validate_stored_review(review)
    review["artifact"]["ref"]["secondary"] = [*bound, {**bound[0], "tree": "e" * 40}]
    with pytest.raises(ContractError):
        validate_stored_review(review)

    decisions["review"]["kind"] = "impl"
    disposition = {"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed in data.",
                   "revision": {"tree": "a" * 40, "secondary": [SECONDARY]}}
    decisions["events"] = [disposition]
    assert parse_decisions(encode(decisions), (TASK, "impl", 3)) == decisions
    disposition["revision"]["secondary"].append({**SECONDARY, "commit": "e" * 40})
    with pytest.raises(ContractError, match="duplicate secondary repository"):
        parse_decisions(encode(decisions), (TASK, "impl", 3))
    decisions.update(input_sha256=SHA256, recorded={"at": at, "recorder": recorder})
    disposition["revision"]["secondary"] = [SECONDARY]
    with pytest.raises(ContractError):
        validate_stored_decisions(decisions)
    disposition["revision"]["secondary"] = bound
    validate_stored_decisions(decisions)


def test_a_file_revision_on_an_impl_review_names_the_secondary_route(decisions):
    """The refusal quarry met: a commit-and-path revision for a secondary-only correction (flows-7d1c06)."""
    decisions["review"]["kind"] = "impl"
    decisions["events"] = [{"type": "disposition", "finding": "N1", "outcome": "addressed", "why": "Fixed in data.",
                            "revision": {"path": "consumer.py", "sha256": SHA256, "commit": "d" * 40}}]
    with pytest.raises(ContractError, match="under its `secondary` list"):
        parse_decisions(encode(decisions), (TASK, "impl", 3))


def test_review_task_and_input_encoding_checked(review):
    with pytest.raises(ContractError):
        parse_review(encode(review), "fixture-000000")
    with pytest.raises(ContractError):
        parse_review(b"\xff", TASK)
    with pytest.raises(ContractError):
        parse_review(b'{"schema":1,"schema":1}', TASK)


def test_decisions_require_exact_address(decisions):
    assert parse_decisions(encode(decisions), (TASK, "spec", 3)) == decisions
    for address in ((TASK, "spec", 4), (TASK, "plan", 3), ("fixture-000000", "spec", 3)):
        with pytest.raises(ContractError):
            parse_decisions(encode(decisions), address)


@pytest.mark.parametrize("mutation", [
    lambda value: value["events"][0].pop("owner"),
    lambda value: value["events"][0].update(outcome="decided"),
    lambda value: value["events"][1]["human"].pop("words"),
    lambda value: value["events"][1]["human"].pop("session"),
    lambda value: value["events"][1]["human"].update(at="2026-02-30T00:00:00Z"),
    lambda value: value["events"][2]["human"].pop("at"),
    lambda value: value["events"][2].update(revision={"tree": "a" * 40}),
    lambda value: value["events"][2]["revision"].update(blob="a" * 40),
    lambda value: value.update(input_sha256=SHA256),
])
def test_bad_decisions_refused(decisions, mutation):
    mutation(decisions)
    with pytest.raises(ContractError):
        parse_decisions(encode(decisions), (TASK, "spec", 3))


def test_stored_documents_require_tool_fields(review, decisions):
    with pytest.raises(ContractError):
        validate_stored_review(review)
    with pytest.raises(ContractError):
        validate_stored_decisions(decisions)
    recorder = {"harness": "none", "source": "none", "binding": "none"}
    at = "2026-11-22T12:00:00Z"
    review.update(
        round=3, input_sha256=SHA256, recorded={"at": at, "mode": "self", "recorder": recorder},
        reviewer={"harness": "none", "label": "none"},
    )
    review["artifact"]["ref"].update(repository="fixture:records", blob="a" * 40)
    validate_stored_review(review)
    decisions.update(input_sha256=SHA256, recorded={"at": at, "recorder": recorder})
    decisions["events"][2]["revision"].update(repository="fixture:records", blob="a" * 40)
    validate_stored_decisions(decisions)
    with pytest.raises(ContractError):
        parse_review(encode(review), TASK)
    with pytest.raises(ContractError):
        parse_decisions(encode(decisions), (TASK, "spec", 3))


# --- delegated settlements and task decisions ---------------------------------------------

GRANT = "fixture-123abc note 2026-11-22T11:00:00Z"
UUID = "3f2c8a51-7d6e-4b1a-9c0f-2e4d6a8b0c1e"
FIXTURES = Path(__file__).parent / "fixtures"


def delegated(**fields):
    return {"decider": "reviewer", "grant": GRANT, "message": "conversation://peer", "at": "2026-11-22T12:10:00Z",
            **fields}


@pytest.fixture
def new_forms(decisions):
    decisions["events"] += [
        {"type": "decision", "finding": "N2", "choice": "After", "delegated": delegated(words="After, as agreed.")},
        {"type": "adoption", "revision": {"path": "draft.md", "sha256": SHA256}, "scope": "Approved for planning",
         "delegated": {"decider": "reviewer", "grant": GRANT, "round": 3, "at": "2026-11-22T12:20:00Z"}},
        {"type": "adoption", "revision": {"path": "draft.md", "sha256": SHA256}, "scope": "Approved for planning",
         "delegated": {"decider": "agent", "grant": GRANT, "session": "codex:agent", "at": "2026-11-22T12:30:00Z"},
         "task_decision": UUID},
    ]
    decisions["events"][1]["task_decision"] = UUID
    return decisions


def test_delegated_settlements_and_task_decisions_are_submitted_and_stored(new_forms):
    assert parse_decisions(encode(new_forms), (TASK, "spec", 3)) == new_forms
    recorder = {"harness": "none", "source": "none", "binding": "none"}
    new_forms.update(input_sha256=SHA256, recorded={"at": "2026-11-22T13:00:00Z", "recorder": recorder})
    for event in new_forms["events"]:
        if event["type"] == "adoption":
            event["revision"].update(repository="fixture:records", blob="a" * 40)
    validate_stored_decisions(new_forms)


@pytest.mark.parametrize("mutation", [
    lambda events: events[3].update(human=events[1]["human"]),
    lambda events: events[1].update(delegated=delegated()),
    lambda events: events[3].pop("delegated"),
    lambda events: events[4].pop("delegated"),
    lambda events: events[3]["delegated"].update(decider="user"),
    lambda events: events[3]["delegated"].pop("grant"),
    lambda events: events[3]["delegated"].update(grant="two\nlines"),
    lambda events: events[3]["delegated"].update(grant=" "),
    lambda events: events[3]["delegated"].pop("message"),
    lambda events: events[3]["delegated"].pop("at"),
    lambda events: events[3]["delegated"].update(decided_by="codex"),
    lambda events: events[5].update(task_decision="not-a-uuid"),
    lambda events: events[5].update(task_decision=UUID.upper()),
    lambda events: events[5].update(task_decision="3f2c8a51-7d6e-1b1a-9c0f-2e4d6a8b0c1e"),
    lambda events: events[0].update(task_decision=UUID),
])
def test_bad_new_forms_refused(new_forms, mutation):
    mutation(new_forms["events"])
    with pytest.raises(ContractError):
        parse_decisions(encode(new_forms), (TASK, "spec", 3))


@pytest.mark.parametrize("name", ["stored-human-decision.json", "stored-human-adoption.json"])
def test_stored_human_sets_still_validate(name):
    """Copies of stored sets of both human event kinds, with their project content replaced:
    the shape every stored set has must keep validating unchanged."""
    document = json.loads((FIXTURES / name).read_bytes())
    validate_stored_decisions(document)
    assert all("human" in event for event in document["events"] if event["type"] != "disposition")


def test_the_stored_relay_has_an_uncredited_identity_without_a_regime():
    validate_stored_review(relayed_record(TASK, "a" * 40, "b" * 40))


@pytest.mark.parametrize("mutate", [
    lambda record: record["recorded"].pop("relay"),
    lambda record: record["recorded"].update(mode="self"),
    lambda record: record["recorded"]["relay"].update(source=" "),
    lambda record: record["recorded"]["relay"].update(extra="ignored"),
    lambda record: record["artifact"].update(kind="spec", ref={
        "path": "docs/spec.md", "sha256": SHA256, "repository": "fixture:records", "blob": "a" * 40}),
    lambda record: record.update(regime={"stages": {"fixture": "pre-release"}, "process": "direct", "rubric": "early-1"}),
    lambda record: record["reviewer"].update(label="codex"),
    lambda record: record["reviewer"].update(harness="codex"),
    lambda record: record["reviewer"].update(session="codex:guessed"),
])
def test_invalid_stored_relay_shapes_are_refused(mutate):
    record = relayed_record(TASK, "a" * 40, "b" * 40)
    mutate(record)
    with pytest.raises(ContractError):
        validate_stored_review(record)
