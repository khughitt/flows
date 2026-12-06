"""A small flow directory with no profile, built for tests to change, and the helpers that change one."""

import copy
import json
from pathlib import Path

from flows.flow_format import check

ROOT = Path(__file__).resolve().parents[2]
DISCUSS = ROOT / "flow" / "discuss"


def _node(node_id: str, title: str, outcome: str, **extra) -> dict:
    return {
        "id": node_id, "title": title, "prose": f"nodes/{node_id}.md", "produces": None,
        "outcome_contract": {
            "intended_outcome": outcome, "produced_artifact": f"the {node_id} artifact",
            "expected_effect": "none", "verification_receipt": f"exchange:{node_id}",
        },
        "footprint": {"touches": [], "needs": []},
        **extra,
    }


# Every core feature once: the four record kinds, an edge with its own fragment, two edges
# sharing one, a back edge, a node delivered on entry and two nodes that end the flow.
SAMPLE = {
    "schema": 3,
    "flow": "sample",
    "title": "Sample flow",
    "description": "Use when a test needs a flow.",
    "entry": "start",
    "judges": ["model", "human"],
    "prose": "flow.md",
    "render": {"entry_max_bytes": 4000},
    "nodes": [
        _node("start", "Start", "Begin the work"),
        _node("work", "Do the work", "Produce the draft."),
        _node("review", "Review", "Get the draft judged", deliver="on-entry"),
        _node("done", "Done", "Report the result"),
        _node("stopped", "Stopped", "Say why the work ended"),
    ],
    "edges": [
        {"id": "begin", "from": "start", "to": "work", "artifact": "the start note", "check": "the note names the task",
         "judge": "model", "record": {"kind": "log", "write": "note: started <task>", "example": "note: started t-1"}},
        {"id": "submit", "from": "work", "to": "review", "artifact": "the draft", "check": "the draft reads back whole",
         "judge": "model", "record": {"kind": "artifact", "what": "the draft file", "read_back": "`cat draft.md`"},
         "prose": "edges/submit.md"},
        {"id": "give-up-work", "from": "work", "to": "stopped", "artifact": "the reason the work cannot go on",
         "check": "the person was told", "judge": "model", "record": {"kind": "exchange", "what": "the closing message"},
         "prose": "edges/stop.md"},
        {"id": "approve", "from": "review", "to": "done", "artifact": "the reviewed draft", "check": "the person accepted it!",
         "judge": "human", "record": {"kind": "exchange", "what": "the person's acceptance"}},
        {"id": "rework", "from": "review", "to": "work", "back": True, "why": "the review found a defect",
         "artifact": "the review's findings", "check": "a finding is open", "judge": "human",
         "record": {"kind": "derived", "from": "the open finding in the review"}},
        {"id": "give-up-review", "from": "review", "to": "stopped", "artifact": "the reason the review cannot go on",
         "check": "the person was told", "judge": "human", "record": {"kind": "exchange", "what": "the closing message"},
         "prose": "edges/stop.md"},
    ],
}

FRAGMENTS = {
    "flow.md": "These rules hold in every node.\n",
    "nodes/start.md": "Name the task.\n",
    "nodes/work.md": "Write the draft.\n\n### Detail\n\nKeep it short.\n",
    "nodes/review.md": "Read the draft against the task.\n",
    "nodes/done.md": "Report what was accepted.\n",
    "nodes/stopped.md": "Stop and write nothing more.\n",
    "edges/submit.md": "Submit only a draft that reads back whole.\n",
    "edges/stop.md": "Give the reason in one line.\n",
}


def write_manifest(flow_dir: Path, manifest: dict) -> None:
    (flow_dir / "flow.json").write_text(json.dumps(manifest, indent=2) + "\n")


def read_manifest(flow_dir: Path) -> dict:
    return json.loads((flow_dir / "flow.json").read_text())


def change(flow_dir: Path, mutate) -> None:
    """Apply `mutate` to the directory's manifest in place."""
    manifest = read_manifest(flow_dir)
    mutate(manifest)
    write_manifest(flow_dir, manifest)


def build_sample(parent: Path) -> Path:
    flow_dir = parent / "sample"
    for rel, text in FRAGMENTS.items():
        path = flow_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    write_manifest(flow_dir, copy.deepcopy(SAMPLE))
    check.write_skill(flow_dir)
    return flow_dir
