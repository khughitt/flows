"""Step records in a flow directory: digests, the per-node check and the refresh that appends revisions."""

import hashlib
import json

from flow_samples import ROOT, change, read_manifest
from flows.flow_format import check, directory, step_records


def record(flow_dir, node_id: str) -> dict:
    return json.loads((flow_dir / "steps" / f"{node_id}.json").read_text())


def snapshot(flow_dir) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted((flow_dir / "steps").glob("*.json"))}


def test_digests_cover_the_fragment_and_the_node_with_its_outgoing_edges(discuss):
    manifest = read_manifest(discuss)
    focus = next(n for n in manifest["nodes"] if n["id"] == "focus")
    assert step_records.prose_sha256(discuss, focus) == hashlib.sha256((discuss / "nodes" / "focus.md").read_bytes()).hexdigest()
    payload = {"node": focus, "edges": [e for e in manifest["edges"] if e["from"] == "focus"]}
    assert len(payload["edges"]) == 6
    by_hand = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()
    assert step_records.contract_sha256(manifest, "focus") == by_hand
    active = record(discuss, "focus")["revisions"][-1]
    assert (active["prose_sha256"], active["contract_sha256"]) == (step_records.prose_sha256(discuss, focus), by_hand)


def test_refresh_is_a_no_op_on_a_clean_flow(discuss):
    before = snapshot(discuss)
    assert check.refresh_steps(discuss, discuss.parent) == []
    assert snapshot(discuss) == before


def test_a_prose_change_appends_one_revision_with_the_inputs_digest(discuss):
    before = snapshot(discuss)
    history = record(discuss, "agent")["revisions"]
    fragment = discuss / "nodes" / "agent.md"
    fragment.write_text(fragment.read_text() + "\nOne more sentence.\n")
    assert any(p.startswith("step agent sidecar active prose_sha256") for p in check.problems(discuss))

    assert check.refresh_steps(discuss, discuss.parent) == ["agent"]
    after = record(discuss, "agent")["revisions"]
    assert after[:-1] == history  # recorded history is not rewritten
    assert after[-1] == {
        "prose_sha256": hashlib.sha256(fragment.read_bytes()).hexdigest(),
        "contract_sha256": history[-1]["contract_sha256"],
        "inputs_sha256": directory.inputs_sha256(discuss),
        "prose_locator": {"kind": "git", "owner": "flows", "path": "discuss/nodes/agent.md", "revision": None,
                          "reference": "node agent fragment"},
        "contract_locator": {"kind": "git", "owner": "flows", "path": "discuss/flow.json", "revision": None,
                             "reference": "nodes[id=agent] and outgoing edges"},
    }
    assert after[-1]["inputs_sha256"] != history[-1]["inputs_sha256"]
    assert {name: data for name, data in snapshot(discuss).items() if name != "agent.json"} == {
        name: data for name, data in before.items() if name != "agent.json"}
    assert check.refresh_steps(discuss, discuss.parent) == []
    check.write_skill(discuss)
    assert check.problems(discuss) == []


def test_an_outgoing_edge_change_appends_a_contract_revision_on_its_source_only(discuss):
    def reword(m):
        next(e for e in m["edges"] if e["id"] == "agent-stopped-write")["artifact"] = "a failed write, and closing message"
    change(discuss, reword)
    assert check.refresh_steps(discuss, discuss.parent) == ["agent"]
    old, new = record(discuss, "agent")["revisions"][-2:]
    assert new["prose_sha256"] == old["prose_sha256"] and new["contract_sha256"] != old["contract_sha256"]


def test_an_edit_to_flow_md_alone_changes_the_inputs_digest_and_no_revision(discuss):
    before, inputs = snapshot(discuss), directory.inputs_sha256(discuss)
    (discuss / "flow.md").write_text((discuss / "flow.md").read_text() + "\nAnd one rule more.\n")
    assert directory.inputs_sha256(discuss) != inputs
    assert check.refresh_steps(discuss, discuss.parent) == []
    assert snapshot(discuss) == before
    # The node's revision still names the inputs it was written with, not the directory's.
    assert record(discuss, "focus")["revisions"][-1]["inputs_sha256"] == inputs


def test_locator_paths_are_relative_to_the_given_base(discuss):
    committed = record(ROOT / "flow" / "discuss", "focus")["revisions"][-1]
    assert committed["prose_locator"]["path"] == "flow/discuss/nodes/focus.md"
    assert committed["contract_locator"]["path"] == "flow/discuss/flow.json"
    (discuss / "nodes" / "focus.md").write_text("Agree one focus.\n")
    assert check.refresh_steps(discuss, discuss.parent.parent) == ["focus"]
    written = record(discuss, "focus")["revisions"][-1]
    assert written["prose_locator"]["path"] == f"{discuss.parent.name}/discuss/nodes/focus.md"
    assert written["contract_locator"]["path"] == f"{discuss.parent.name}/discuss/flow.json"


def test_a_missing_fragment_is_named_by_the_binding_rules_and_its_step_record_is_not_read(discuss):
    (discuss / "nodes" / "focus.md").unlink()
    found = check.problems(discuss)
    assert "node focus: fragment nodes/focus.md does not exist" in found
    assert not [p for p in found if "sidecar" in p or "steps/" in p]


def test_refresh_names_a_malformed_record_and_writes_nothing(discuss):
    for node_id in ("agent", "focus"):
        fragment = discuss / "nodes" / f"{node_id}.md"
        fragment.write_text(fragment.read_text() + "\nOne more sentence.\n")
    for broken, problem in (("[]", "steps/focus.json: "), ('{"revisions": []}', "steps/focus.json: "), ("{not json", "steps/focus.json: ")):
        (discuss / "steps" / "focus.json").write_text(broken)
        before = snapshot(discuss)
        try:
            check.refresh_steps(discuss, discuss.parent)
        except check.FlowProblems as refused:
            assert len(refused.found) == 1 and refused.found[0].startswith(problem)
        else:
            raise AssertionError("refresh wrote despite a malformed record")
        assert snapshot(discuss) == before  # agent comes first in nodes and was not rewritten


def test_a_missing_step_record_and_a_shared_atom_are_named(discuss):
    (discuss / "steps" / "refused.json").unlink()
    assert "node refused: missing step record steps/refused.json" in check.problems(discuss)
    try:
        check.refresh_steps(discuss, discuss.parent)
    except check.FlowProblems as refused:
        assert refused.found == ["node refused: missing step record steps/refused.json"]
    else:
        raise AssertionError("refresh wrote despite a missing record")

    def share(m):
        m["nodes"][1]["atom_id"] = m["nodes"][0]["atom_id"]
    change(discuss, share)
    assert f"duplicate atom_id {read_manifest(discuss)['nodes'][0]['atom_id']} on node focus" in check.problems(discuss)


def test_a_record_for_another_node_or_an_unparseable_one_is_named(discuss):
    doc = record(discuss, "agent")
    (discuss / "steps" / "focus.json").write_text(json.dumps(doc))
    found = check.problems(discuss)
    assert any(p.startswith("step focus sidecar id 'atom:41ce") for p in found)
    assert "step focus sidecar step_id 'agent' != 'focus'" in found
    (discuss / "steps" / "focus.json").write_text("{")
    assert any(p.startswith("steps/focus.json: Expecting property name") for p in check.problems(discuss))


def test_a_flow_without_a_profile_keeps_no_step_records(sample):
    try:
        check.refresh_steps(sample, sample.parent)
    except check.FlowProblems as refused:
        assert refused.found == ["flow sample keeps no step records: no profile requires them"]
    else:
        raise AssertionError("refresh accepted a flow without step records")
