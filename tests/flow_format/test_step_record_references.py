"""A step record's internal references: subjects, sources, searches and targets must name what the record holds."""

import copy
import json

import pytest

from flow_samples import ROOT
from flows.flow_format import step_records

RECORD = json.loads((ROOT / "skills" / "flow" / "steps" / "verified.json").read_text())
SCHEMA = json.loads((ROOT / "flow" / "schemas" / "step-record.schema.json").read_text())
ATOM = RECORD["id"]
OTHER = "atom:" + "0" * 32
EVENT = RECORD["events"][0]["id"]
SOURCE = RECORD["sources"][0]["id"]
INCIDENT = RECORD["incidents"][0]["id"]
ASSESSMENT = RECORD["assessments"][0]["id"]
ELSEWHERE = {"binding": "revision", "id": OTHER, "prose_sha256": None, "contract_sha256": None}
WRONG_SUBJECT = f"subject id {OTHER!r} != step atom_id {ATOM!r}"


def problems(record: dict) -> list[str]:
    active = record["revisions"][-1]
    return step_records.check_step_sidecar(
        record, {"id": "verified", "atom_id": ATOM}, active["prose_sha256"], active["contract_sha256"], SCHEMA)


def quote_an_excerpt_from_an_unknown_source(record: dict) -> None:
    record["events"][0]["subject"] = {
        "binding": "historical-excerpt", "id": ATOM, "prose_sha256": None, "contract_sha256": None,
        "source": "src:nope", "excerpt_sha256": "0" * 64, "preservation": copy.deepcopy(record["sources"][0]["locator"]),
    }


def approve_another_step(record: dict) -> None:
    approval = copy.deepcopy(record["assessments"][0])
    approval.update({
        "id": "asmt:approval", "kind": "approval",
        "result": {"verdict": "accepted", "authority": "user", "target": dict(ELSEWHERE)},
    })
    record["assessments"].append(approval)


def test_the_committed_record_has_no_reference_problem():
    assert problems(copy.deepcopy(RECORD)) == []


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda r: r["events"][0]["subject"].update({"id": OTHER}), f"step verified event {EVENT}: {WRONG_SUBJECT}"),
        (quote_an_excerpt_from_an_unknown_source,
         f"step verified event {EVENT}: historical-excerpt unknown source 'src:nope'"),
        (lambda r: r["sources"].append(copy.deepcopy(r["sources"][0])),
         f"step verified sidecar duplicate source id {SOURCE!r}"),
        (lambda r: r["sources"][0]["locator"].update({"path": "/abs/flow.md"}),
         f"step verified sidecar source {SOURCE!r} uses absolute path '/abs/flow.md'"),
        (lambda r: r["events"][0]["evidence"].append("src:nope"),
         f"step verified event {EVENT} references unknown source 'src:nope'"),
        (lambda r: r["events"][0]["searches"].append("search:nope"),
         f"step verified event {EVENT} references unknown search 'search:nope'"),
        (lambda r: r["events"][0]["claim"]["adoption"]["evidence"].append("src:nope"),
         f"step verified event {EVENT} adoption references unknown source 'src:nope'"),
        (lambda r: r["events"][0]["claim"]["adoption"].update({"target": dict(ELSEWHERE)}),
         f"step verified event {EVENT} adoption.target: {WRONG_SUBJECT}"),
        (lambda r: r["events"][0]["claim"]["evidence_quality"][0].update({"source": "src:nope"}),
         f"step verified event {EVENT} evidence_quality references unknown source 'src:nope'"),
        (lambda r: r["incidents"][0]["evidence"].append("src:nope"),
         f"step verified incident {INCIDENT} references unknown source 'src:nope'"),
        (lambda r: r["assessments"][0]["evidence"].append("src:nope"),
         f"step verified assessment {ASSESSMENT} references unknown source 'src:nope'"),
        (approve_another_step, f"step verified assessment asmt:approval result.target: {WRONG_SUBJECT}"),
    ],
)
def test_a_reference_the_record_cannot_resolve_is_named(mutate, expected):
    record = copy.deepcopy(RECORD)
    mutate(record)
    assert problems(record) == [expected]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r["assessments"][0]["subject"].update({"run_revision": {"kind": "host", "revision": "abc\n"}}),
        lambda r: r["assessments"][0]["subject"].update(
            {"run_revision": {"kind": "stamp", "inputs_sha256": "0" * 64 + "\n", "body_sha256": "0" * 64}}),
        lambda r: r["revisions"][-1].update({"inputs_sha256": "0" * 64 + "\n"}),
    ],
)
def test_a_revision_with_a_trailing_newline_fails_the_schema(mutate):
    record = copy.deepcopy(RECORD)
    record["assessments"][0]["subject"].update({"run_revision": {"kind": "host", "revision": "abc"}})
    record["revisions"][-1].update({"inputs_sha256": "0" * 64})
    assert problems(record) == []
    mutate(record)
    found = problems(record)
    assert len(found) == 1 and found[0].startswith("step verified sidecar schema: ")
