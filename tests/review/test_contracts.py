"""Submitted and stored review documents have distinct validation rules."""

import json
from pathlib import Path
import re

import pytest

from flows.review.contracts import (
    ContractError, parse_decisions, parse_review, validate_stored_decisions,
    validate_stored_review,
)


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


def test_documented_example_is_a_valid_submission():
    doc = (Path(__file__).parents[2] / "docs" / "flow-machine.md").read_text()
    (example,) = re.findall(r"^```json\n(.*?)^```$", doc, re.M | re.S)
    assert parse_review(example.encode(), "demo-a1b2c3")["verdict"] == "revise"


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
