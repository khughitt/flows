"""Checks 1 to 3 of a flow directory: the schema, the structure, and judges and records."""

import json
import shutil
import subprocess
import sys

import pytest

from flow_samples import ROOT, build_sample, change
from flows.flow_format import check, manifest as manifest_module, profiles
from flows.flow_format.profile import Profile


def edge(manifest: dict, edge_id: str) -> dict:
    return next(e for e in manifest["edges"] if e["id"] == edge_id)


def node(manifest: dict, node_id: str) -> dict:
    return next(n for n in manifest["nodes"] if n["id"] == node_id)


def test_no_schema_pattern_lets_a_trailing_newline_through():
    """Python's `$` also matches before a final newline; every anchored pattern guards against it."""
    def patterns(value):
        if isinstance(value, dict):
            for key, inner in value.items():
                if key == "pattern":
                    yield inner
                else:
                    yield from patterns(inner)
        elif isinstance(value, list):
            for inner in value:
                yield from patterns(inner)

    for name in ("flow.schema.json", "flow-profile-discussion.schema.json", "flow-profile-task.schema.json"):
        found = list(patterns(json.loads((manifest_module.SCHEMAS / name).read_text())))
        assert found and all(p.endswith("(?![\\n\\r])$") for p in found), name


def test_sample_and_discussion_pass(sample, discuss):
    assert check.problems(sample) == []
    assert check.problems(discuss) == []


def test_missing_and_unparseable_manifest(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert check.problems(empty) == [f"flow.json: missing from {empty}"]
    (empty / "flow.json").write_text("[1, 2]")
    assert check.problems(empty) == ["flow.json: not a JSON object"]
    (empty / "flow.json").write_text("{")
    assert check.problems(empty)[0].startswith("flow.json: Expecting property name")


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda m: m.update({"owner": "x"}),
         "schema: manifest: Additional properties are not allowed ('owner' was unexpected)"),
        (lambda m: node(m, "work").update({"status": ["todo"]}),
         "schema: nodes[1]: Additional properties are not allowed ('status' was unexpected)"),
        (lambda m: edge(m, "begin").update({"closes_on": "artifact"}),
         "schema: edges[0]: Additional properties are not allowed ('closes_on' was unexpected)"),
        (lambda m: m.update({"schema": 2}), "schema: schema: 3 was expected"),
        (lambda m: m.pop("render"), "schema: manifest: 'render' is a required property"),
        (lambda m: m["render"].pop("entry_max_bytes"), "schema: render: 'entry_max_bytes' is a required property"),
        (lambda m: m.update({"title": "two\nlines"}),
         "schema: title: 'two\\nlines' does not match '^[^\\\\n\\\\r]*(?![\\\\n\\\\r])$'"),
        # A trailing newline is a second line too.
        (lambda m: m.update({"title": "Sample flow\n"}),
         "schema: title: 'Sample flow\\n' does not match '^[^\\\\n\\\\r]*(?![\\\\n\\\\r])$'"),
        (lambda m: node(m, "work").update({"title": "Do the work\n"}),
         "schema: nodes[1].title: 'Do the work\\n' does not match '^[^\\\\n\\\\r]*(?![\\\\n\\\\r])$'"),
        (lambda m: m["judges"].append("auditor\n"),
         "schema: judges[2]: 'auditor\\n' does not match '^[a-z][a-z0-9-]*(?![\\\\n\\\\r])$'"),
        (lambda m: node(m, "work").update({"prose": "../outside.md"}),
         "schema: nodes[1].prose: '../outside.md' does not match "
         "'^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*\\\\.md(?![\\\\n\\\\r])$'"),
        (lambda m: edge(m, "begin").pop("check"), "schema: edges[0]: 'check' is a required property"),
        (lambda m: node(m, "work").update({"deliver": "later"}),
         "schema: nodes[1].deliver: 'later' is not one of ['inline', 'on-entry']"),
    ],
)
def test_schema_problems_are_named_and_stop_the_check(sample, mutate, expected):
    change(sample, mutate)
    assert check.problems(sample) == [expected]


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda m: node(m, "done").update({"id": "work"}), "node work: duplicate id"),
        (lambda m: edge(m, "approve").update({"id": "begin"}), "edge begin: duplicate id"),
        (lambda m: edge(m, "approve").update({"to": "finished"}), "edge approve: unknown to node 'finished'"),
        (lambda m: edge(m, "approve").update({"from": "nowhere"}), "edge approve: unknown from node 'nowhere'"),
        (lambda m: m.update({"entry": "begin"}), "entry 'begin' is not a node"),
        (lambda m: edge(m, "rework").pop("back"),
         'edge rework: target work does not follow its source review in nodes; an edge that goes back says "back": true and a why'),
        (lambda m: edge(m, "begin").update({"to": "start"}),
         'edge begin: target start does not follow its source start in nodes; an edge that goes back says "back": true and a why'),
        (lambda m: edge(m, "rework").pop("why"), "edge rework: a back edge needs a why"),
        (lambda m: edge(m, "approve").update({"back": True, "why": "x"}),
         "edge approve: back edge target done is not earlier in nodes than its source review"),
        (lambda m: m["edges"].remove(edge(m, "approve")), "node done: not reachable from entry start over forward edges"),
        (lambda m: m.update({"entry": "work"}), "node start: not reachable from entry work over forward edges"),
    ],
)
def test_structure_problems_are_named(sample, mutate, expected):
    change(sample, mutate)
    assert expected in check.problems(sample)


def test_a_flow_needs_a_node_with_no_way_out():
    flow = {"entry": "a", "nodes": [{"id": "a"}, {"id": "b"}], "edges": [
        {"id": "ab", "from": "a", "to": "b"}, {"id": "ba", "from": "b", "to": "a"}]}
    assert "no node is without a way out: every node has a forward edge leaving it" in manifest_module.structure_problems(flow)
    flow["edges"][1].update({"back": True, "why": "again"})
    assert manifest_module.structure_problems(flow) == []


def test_a_back_edge_does_not_make_a_node_reachable(sample):
    def cut(m):
        m["edges"].remove(edge(m, "submit"))
        m["edges"].remove(edge(m, "give-up-work"))
        m["nodes"].append(m["nodes"].pop(1))  # work now follows review: `rework` would be forward
        edge(m, "begin").update({"to": "review"})
        m["edges"].append({**edge(m, "rework"), "id": "again", "from": "work", "to": "review"})
        m["edges"].remove(edge(m, "rework"))
    change(sample, cut)
    assert "node work: not reachable from entry start over forward edges" in check.problems(sample)


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda m: edge(m, "approve").update({"judge": "reviewer"}),
         "edge approve: judge 'reviewer' is not one of the flow's judges (model, human)"),
        (lambda m: edge(m, "approve")["record"].update({"kind": "science-note"}),
         "edge approve: record kind 'science-note' is not one of log, artifact, exchange, derived"),
        (lambda m: edge(m, "begin")["record"].pop("write"), "edge begin: log record: 'write' is a required property"),
        (lambda m: edge(m, "submit")["record"].pop("read_back"),
         "edge submit: artifact record: 'read_back' is a required property"),
        (lambda m: edge(m, "approve")["record"].pop("what"), "edge approve: exchange record: 'what' is a required property"),
        (lambda m: edge(m, "rework")["record"].pop("from"), "edge rework: derived record: 'from' is a required property"),
        (lambda m: edge(m, "approve")["record"].update({"read_back": "x"}),
         "edge approve: exchange record: Additional properties are not allowed ('read_back' was unexpected)"),
        (lambda m: edge(m, "submit")["record"].update({"mint": "note"}),
         "edge submit: artifact record: Additional properties are not allowed ('mint' was unexpected)"),
    ],
)
def test_judge_and_record_problems_are_named(sample, mutate, expected):
    change(sample, mutate)
    assert expected in check.problems(sample)


def test_an_unknown_profile_is_refused(sample):
    change(sample, lambda m: m.update({"profile": "unshipped"}))
    assert check.problems(sample) == ["profile 'unshipped' is not one flows ships (discussion, task)"]


def test_a_profile_adds_fields_the_core_refuses(sample, discuss):
    # `cause` is the discussion profile's: without the profile it is an unknown field.
    change(sample, lambda m: edge(m, "give-up-work").update({"cause": "write"}))
    assert check.problems(sample) == [
        "schema: edges[2]: Additional properties are not allowed ('cause' was unexpected)"
    ]
    # With the profile its fields are required, and a field neither defines is still refused.
    change(discuss, lambda m: m.pop("source"))
    assert check.problems(discuss) == ["schema: manifest: 'source' is a required property"]


def test_a_profile_cannot_restate_or_loosen_the_core():
    def profile(additions):
        return Profile("x", additions, False, lambda m: [], lambda e: None)

    with pytest.raises(ValueError, match="restates core field"):
        manifest_module.composed_schema(profile({"edge": {"properties": {"judge": {"type": "string"}}}}))
    with pytest.raises(ValueError, match="may add only properties and required"):
        manifest_module.composed_schema(profile({"edge": {"additionalProperties": True}}))
    with pytest.raises(ValueError, match="no core definition 'step'"):
        manifest_module.composed_schema(profile({"step": {"required": ["x"]}}))
    core = manifest_module.composed_schema(None)["$defs"]
    composed = manifest_module.composed_schema(profiles.named("discussion"))["$defs"]
    for name, definition in core.items():
        if definition.get("type") != "object":
            continue
        assert composed[name]["additionalProperties"] is definition.get("additionalProperties", True)
        assert set(definition["required"]) <= set(composed[name]["required"])
        for field, rule in definition["properties"].items():
            assert composed[name]["properties"][field] == rule


def _duplicate_node(m):
    m["nodes"][-1]["id"] = m["nodes"][0]["id"]


def _edge_to_earlier_node(m):
    m["edges"][0].update({"from": m["edges"][0]["to"], "to": m["edges"][0]["from"]})


def _undeclared_judge(m):
    m["edges"][0]["judge"] = "oracle"


def _unknown_record_kind(m):
    m["edges"][0]["record"]["kind"] = "ledger"


def _unknown_field(m):
    m["edges"][0]["weight"] = 3


def _no_budget(m):
    m["render"] = {}


CORE_BREAKS = {
    "duplicate node": (_duplicate_node, ": duplicate id"),
    "edge to an earlier node": (_edge_to_earlier_node, "does not follow its source"),
    "undeclared judge": (_undeclared_judge, "is not one of the flow's judges"),
    "unknown record kind": (_unknown_record_kind, "record kind 'ledger' is not one of"),
    "unknown field": (_unknown_field, "('weight' was unexpected)"),
    "no entry budget": (_no_budget, "'entry_max_bytes' is a required property"),
}


@pytest.mark.parametrize("which", ["sample", "discuss", "task_flow"])
@pytest.mark.parametrize("name", list(CORE_BREAKS))
def test_a_core_rule_fails_with_and_without_a_profile(request, which, name):
    flow_dir = request.getfixturevalue(which)
    mutate, expected = CORE_BREAKS[name]
    change(flow_dir, mutate)
    assert any(expected in p for p in check.problems(flow_dir)), check.problems(flow_dir)


def test_a_profile_is_loaded_only_when_a_manifest_names_it(tmp_path):
    """Without the discussion profile's schema file, flows with no profile still check;
    a flow that names the profile gets a problem line, not a traceback."""
    tree = tmp_path / "tree"
    shutil.copytree(ROOT / "src" / "flows", tree / "src" / "flows", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "flow" / "schemas", tree / "flow" / "schemas")
    (tree / "flow" / "schemas" / "flow-profile-discussion.schema.json").unlink()
    sample = build_sample(tmp_path)
    discuss = shutil.copytree(ROOT / "flow" / "discuss", tmp_path / "discuss")
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from flows.flow_format import check\n"
        "print(json.dumps([check.problems(Path(p)) for p in sys.argv[1:]]))\n"
    )
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(tree / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
    run = subprocess.run([sys.executable, "-c", code, str(sample), str(discuss)], env=env, capture_output=True, text=True)
    assert run.returncode == 0, run.stderr
    without_profile, with_profile = json.loads(run.stdout)
    assert without_profile == []
    assert len(with_profile) == 1 and with_profile[0].startswith("profile discussion: ")
    assert "flow-profile-discussion.schema.json" in with_profile[0]
