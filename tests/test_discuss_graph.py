"""The prospective draft-first discussion flow directory agrees with its manifest, fragments and step records."""

import copy
import json
import shutil
from pathlib import Path

import pytest

from flows.flow_format import check
from flows.flow_format.profiles.discussion import FACTS, TERMINALS, rules

ROOT = Path(__file__).resolve().parents[1]
FLOW = ROOT / "flow" / "discuss"
DEV_GRAPH = json.loads((ROOT / "skills" / "flow" / "flow.json").read_text())
STEP_IDS = ["request", "focus", "agent", "participant", "synthesis", "refused", "stopped"]
SUCCESS = ["request", "focus", "agent", "participant", "synthesis"]

# (from, to, cause) for every edge the design names; nothing else may appear.
EXPECTED_EDGES = {
    ("request", "focus", None),
    ("focus", "agent", None),
    ("agent", "participant", None),
    ("participant", "synthesis", None),
    ("request", "refused", None),
    ("focus", "refused", None),
    ("request", "stopped", "prerequisite"),
    ("focus", "stopped", "focus-change"),
    ("focus", "stopped", "write"),
    ("focus", "stopped", "mismatch"),
    ("focus", "stopped", "handoff"),
    ("agent", "stopped", "focus-change"),
    ("agent", "stopped", "write"),
    ("agent", "stopped", "mismatch"),
    ("participant", "stopped", "focus-change"),
    ("participant", "stopped", "write"),
    ("participant", "stopped", "mismatch"),
}


def duplicate_atoms(manifest: dict, dev: dict) -> list[str]:
    atoms = [n["atom_id"] for n in manifest["nodes"]] + [s["atom_id"] for s in dev["nodes"]]
    return sorted({a for a in atoms if atoms.count(a) > 1})


def load_manifest() -> dict:
    return json.loads((FLOW / "flow.json").read_text())


@pytest.fixture
def flow_copy(tmp_path) -> Path:
    """The committed flow directory, copied so a test may change it."""
    return Path(shutil.copytree(FLOW, tmp_path / "discuss"))


def problems_after(flow_copy: Path, mutate) -> list[str]:
    manifest = load_manifest()
    mutate(manifest)
    (flow_copy / "flow.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return check.problems(flow_copy)


def test_committed_discussion_flow_checks_clean():
    assert check.problems(FLOW) == []


def test_discussion_flow_matches_fragments_and_step_records():
    manifest = load_manifest()
    assert (manifest["schema"], manifest["flow"], manifest["profile"]) == (3, "discuss", "discussion")
    assert [n["id"] for n in manifest["nodes"]] == STEP_IDS
    assert sorted(p.stem for p in (FLOW / "steps").glob("*.json")) == sorted(STEP_IDS)
    assert sorted(p.stem for p in (FLOW / "nodes").glob("*.md")) == sorted(STEP_IDS)
    assert not [e for e in manifest["edges"] if e.get("back")]
    for node in manifest["nodes"]:
        assert node["prose"] == f"nodes/{node['id']}.md"
        record = json.loads((FLOW / "steps" / f"{node['id']}.json").read_text())
        assert record["id"] == node["atom_id"]
        # The prompt the records cite was removed with the migration; its locator names the last commit holding it.
        prompt = next(s for s in record["sources"] if s["id"] == "src:candidate-prompt")["locator"]
        assert (prompt["path"], prompt["revision"]) == (
            "skills/discuss/SKILL.prospective.md", "000eb6479885edc8005396d8dddf956b2081f9ed")
        # The migration appended one revision; the marker-bound history before it is kept.
        assert not ["inputs_sha256" in r for r in record["revisions"][:-1]].count(True)
        assert len(record["revisions"][-1]["inputs_sha256"]) == 64
    assert duplicate_atoms(manifest, DEV_GRAPH) == []


def test_discussion_outcomes_are_reachable():
    edges = load_manifest()["edges"]
    assert {(e["from"], e["to"], e.get("cause")) for e in edges} == EXPECTED_EDGES
    assert len(edges) == len(EXPECTED_EDGES)
    forward = {e["from"]: e["to"] for e in edges if e["to"] not in ("refused", "stopped")}
    walk = ["request"]
    while walk[-1] in forward:
        walk.append(forward[walk[-1]])
    assert walk == SUCCESS
    for terminal in TERMINALS:
        assert not [e for e in edges if e["from"] == terminal]
    for unfinished in SUCCESS[:-1]:
        assert any(e["from"] == unfinished and e["to"] == "stopped" for e in edges)
    # Waiting for the draft has no closing event: only the draft (or a stop) leaves agent.
    assert {e["to"] for e in edges if e["from"] == "agent"} == {"participant", "stopped"}


def test_every_edge_passes_static_validation():
    assert rules(load_manifest()) == []


def edge(manifest: dict, edge_id: str) -> dict:
    return next(e for e in manifest["edges"] if e["id"] == edge_id)


def test_a_mistyped_fact_on_an_unexercised_edge_fails_static_validation():
    manifest = load_manifest()
    target = edge(manifest, "participant-stopped-write")
    target["predicates"][0] = [target["predicates"][0][0], "synthesis.write.failur"]
    assert rules(manifest) == [
        "edge participant-stopped-write: [present] operand 'synthesis.write.failur' is not a recognized fact"
    ]


@pytest.mark.parametrize(
    "mutate, expected",
    [
        # The profile's own rules: the predicate language and the stop causes.
        (lambda m: edge(m, "agent-stopped-write")["predicates"].append(["differs", "focus.assent", "focus.change"]),
         "edge agent-stopped-write: requirement ['differs', 'focus.assent', 'focus.change'] has no known predicate"),
        (lambda m: edge(m, "agent-stopped-write")["predicates"].append([["present"], "focus.assent"]),
         "edge agent-stopped-write: requirement [['present'], 'focus.assent'] has no known predicate"),
        (lambda m: edge(m, "agent-stopped-write")["predicates"].append(["before", "focus.assent"]),
         "edge agent-stopped-write: [before] takes 2 operand(s), got 1"),
        (lambda m: edge(m, "agent-stopped-write")["predicates"].append(["before", "stop.minted", "stop.message"]),
         "edge agent-stopped-write: [before] operand 'stop.minted' has no timeline position"),
        (lambda m: edge(m, "agent-stopped-write").pop("cause"),
         "edge agent-stopped-write: a cause is required exactly on edges to stopped"),
        (lambda m: edge(m, "focus-agent").update({"cause": "write"}),
         "edge focus-agent: a cause is required exactly on edges to stopped"),
        (lambda m: edge(m, "agent-stopped-write").update({"cause": "weather"}),
         "edge agent-stopped-write: unknown cause 'weather'"),
        (lambda m: edge(m, "agent-stopped-write").update({"from": "refused"}),
         "edge agent-stopped-write: leaves terminal step 'refused'"),
        # The core's rules, which the profile leaves in force.
        (lambda m: edge(m, "agent-stopped-write").update({"to": "stoped"}),
         "edge agent-stopped-write: unknown to node 'stoped'"),
        (lambda m: edge(m, "agent-stopped-write").pop("record"),
         "schema: edges[12]: 'record' is a required property"),
        (lambda m: edge(m, "agent-stopped-write").pop("predicates"),
         "schema: edges[12]: 'predicates' is a required property"),
        (lambda m: edge(m, "agent-stopped-mismatch").update({"id": "agent-stopped-write"}),
         "edge agent-stopped-write: duplicate id"),
        (lambda m: edge(m, "focus-agent")["record"].pop("mint"),
         "edge focus-agent: artifact record: 'mint' is a required property"),
        (lambda m: edge(m, "focus-agent").update({"judge": "reviewer"}),
         "edge focus-agent: judge 'reviewer' is not one of the flow's judges (participant, agent)"),
    ],
)
def test_malformed_edges_are_named(flow_copy, mutate, expected):
    assert expected in problems_after(flow_copy, mutate)


def test_stale_prose_is_detected(flow_copy):
    fragment = flow_copy / "nodes" / "agent.md"
    fragment.write_text("An added sentence.\n" + fragment.read_text())
    found = check.problems(flow_copy)
    stale = [p for p in found if "sidecar" in p]
    assert len(stale) == 1 and stale[0].startswith("step agent sidecar active prose_sha256")
    assert any(p.startswith("SKILL.md stamp inputs") for p in found)


def test_changed_edge_is_detected(flow_copy):
    found = problems_after(flow_copy, lambda m: edge(m, "focus-agent")["predicates"].pop())
    stale = [p for p in found if "sidecar" in p]
    assert len(stale) == 1 and stale[0].startswith("step focus sidecar active contract_sha256")


def test_dev_and_discussion_atom_collision_is_detected():
    manifest = load_manifest()
    dev = copy.deepcopy(DEV_GRAPH)
    dev["nodes"][0]["atom_id"] = manifest["nodes"][2]["atom_id"]
    assert duplicate_atoms(manifest, dev) == [manifest["nodes"][2]["atom_id"]]


def test_facts_name_one_meaning_each():
    assert all(isinstance(ordered, bool) and meaning for ordered, meaning in FACTS.values())
