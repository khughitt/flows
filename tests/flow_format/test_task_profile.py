"""The task profile's gate-note contract and the exit map a session reads."""

import pytest

from flow_samples import ROOT, change, read_manifest
from flows import gate_state
from flows.flow_format import check, profiles, skill


TASK = ROOT / "skills" / "flow"


def test_task_adds_required_atom_and_status_without_loosening_core(sample):
    def task_with_a_bad_edge(manifest):
        manifest["profile"] = "task"
        manifest["edges"][0]["artifact"] = 42

    change(sample, task_with_a_bad_edge)
    problems = check.problems(sample)
    assert any("status" in p and "required" in p for p in problems), problems
    assert any("atom_id" in p and "required" in p for p in problems), problems
    assert any("artifact" in p and "42" in p for p in problems), problems


@pytest.mark.parametrize("edge_id, variant", [
    ("captured-to-scoped", False),
    ("implementing-to-scoped", False),
    ("implementing-to-verified", True),
])
def test_every_task_note_needs_an_example(task_flow, edge_id, variant):
    def remove_example(manifest):
        edge = next(e for e in manifest["edges"] if e["id"] == edge_id)
        record = edge["variants"][0]["record"] if variant else edge["record"]
        del record["example"]

    change(task_flow, remove_example)
    with pytest.raises(check.FlowProblems, match="example"):
        check.load(task_flow)


def test_map_shows_path_specific_gates_and_childs_obligation_at_their_sources():
    manifest = read_manifest(TASK)
    text = skill.render(TASK, manifest, profiles.named("task"))
    scoped = text.split("## 2. scoped\n", 1)[1].split("\n## ", 1)[0]
    planned_line = next(line for line in scoped.splitlines() if line.startswith("- to **designed**"))
    direct_line = next(line for line in scoped.splitlines() if line.startswith("- to **implementing**"))
    assert "planned" in planned_line and "Judged by human" in planned_line
    assert "direct" in direct_line and "Judged by model" in direct_line

    implementing = text.split("## 5. implementing\n", 1)[1].split("\n## ", 1)[0]
    variant_line = next((line for line in implementing.splitlines() if "deferred-review" in line), "")
    for expected in ("planned-step", "--defer-review", "Judged by model", "review: deferred to <parent-id>",
                     "parent", "implementing", "verified", "document:review-record"):
        assert expected in variant_line


@pytest.mark.parametrize("mutate, diagnostic", [
    (lambda r: r.pop("write"), "'write' is a required property"),
    (lambda r: r.update(example=42), "42 is not of type 'string'"),
])
def test_malformed_task_records_report_the_core_error(task_flow, mutate, diagnostic):
    change(task_flow, lambda m: mutate(m["edges"][0]["record"]))
    assert any(diagnostic in p for p in check.problems(task_flow))


def test_task_refuses_a_judge_outside_its_vocabulary_even_when_declared(task_flow):
    def add_a_judge(manifest):
        manifest["judges"].append("oracle")
        manifest["edges"][0]["judge"] = "oracle"

    change(task_flow, add_a_judge)
    with pytest.raises(check.FlowProblems, match="task judges must be"):
        check.load(task_flow)


@pytest.mark.parametrize("corruption", ["ordinary", "claims-reviewer", "wrong-parent", "deferred-on-ordinary"])
def test_verified_write_form_must_match_the_review_route(task_flow, corruption):
    def corrupt_write(manifest):
        edge = next(e for e in manifest["edges"] if e["id"] == "implementing-to-verified")
        ordinary = edge["record"]
        variant = edge["variants"][0]["record"]
        if corruption == "ordinary":
            variant["write"] = ordinary["write"]
        elif corruption == "claims-reviewer":
            variant["write"] = variant["write"].replace("reviewer: none", "reviewer: human")
        elif corruption == "wrong-parent":
            variant["write"] = variant["write"].replace("<parent-id>", "other-123456")
        else:
            ordinary["write"] = variant["write"]

    change(task_flow, corrupt_write)
    with pytest.raises(check.FlowProblems, match="write form"):
        check.load(task_flow)


def test_ordinary_task_edge_refuses_a_deferred_example(task_flow):
    def substitute_example(manifest):
        edge = next(e for e in manifest["edges"] if e["id"] == "implementing-to-verified")
        edge["record"]["example"] = edge["variants"][0]["record"]["example"]

    change(task_flow, substitute_example)
    with pytest.raises(check.FlowProblems, match="defers the review the edge requires"):
        check.load(task_flow)


@pytest.mark.parametrize("states, diagnostic", [
    ("STATES", "not flow-state's STATES"),
    ("GATE_STATES", "not GATE_STATES"),
])
def test_task_manifest_detects_flow_state_drift(monkeypatch, states, diagnostic):
    declared = list(getattr(gate_state, states))
    declared.reverse()
    monkeypatch.setattr(gate_state, states, declared)
    with pytest.raises(check.FlowProblems, match=diagnostic):
        check.load(TASK)


@pytest.mark.parametrize("edge_id, write, diagnostic", [
    ("implementing-to-scoped", "gate: scoped — adopted", "back-edge marker is False"),
    ("captured-to-scoped", "gate: scoped — invalidated: <why>", "back-edge marker is True"),
    ("verified-to-closed", "tasks park", "closing the task requires the tasks done command"),
    ("captured-to-scoped", "gate: implementing <worktree>", "does not name the scoped gate"),
])
def test_task_write_form_must_perform_its_transition(task_flow, edge_id, write, diagnostic):
    def change_write(manifest):
        edge = next(e for e in manifest["edges"] if e["id"] == edge_id)
        edge["record"]["write"] = write

    change(task_flow, change_write)
    with pytest.raises(check.FlowProblems, match=diagnostic):
        check.load(task_flow)


def test_task_profile_requires_all_three_recovery_edges(task_flow):
    def drop_reopen(manifest):
        manifest["edges"].remove(next(e for e in manifest["edges"] if e["id"] == "closed-to-implementing"))

    change(task_flow, drop_reopen)
    with pytest.raises(check.FlowProblems, match="back edges are"):
        check.load(task_flow)
