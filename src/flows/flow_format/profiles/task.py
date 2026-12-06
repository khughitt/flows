"""The task profile binds the manifest's transitions and gate notes to flow-state."""

from __future__ import annotations

import json

from flows import gate_state

from ..manifest import SCHEMAS
from ..profile import Profile

__all__ = ["load"]

_DIRECT = ["captured", "scoped", "implementing", "verified", "closed"]
_PLANNED = ["captured", "scoped", "designed", "planned", "implementing", "verified", "closed"]
_HUMAN = [("scoped", "designed"), ("designed", "planned")]
_REVIEWER = [("implementing", "verified", "document:review-record")]
_BACK = [("implementing", "scoped"), ("verified", "implementing"), ("closed", "implementing")]
_DERIVED = {("planned", "implementing"), ("verified", "implementing")}
_VARIANTS = [("implementing", "verified", "deferred-review", "planned-step", "model", "artifact")]


def _verified_write_problem(write: str, deferred: bool) -> str | None:
    # Exercise the displayed form with concrete gate values, independently of its example.
    parent = "parent-000001"
    filled = (write.replace("<f>", "0" * 40).replace("<parent-id>", parent)
              .replace("review: …", "review: none").replace("reviewer: …", "reviewer: model"))
    note = gate_state.parse_note(filled)
    if note.kind != "gate" or note.tree is None or note.verdict is None:
        return f"invalid verified write form {write!r}: {note.why or 'missing tree or verdict'}"
    if deferred and ("<parent-id>" not in write or note.verdict.deferred_to != parent):
        return "the deferred write form must pass the review to <parent-id> with reviewer: none"
    if not deferred and note.verdict.deferred_to is not None:
        return "the ordinary verified write form must record its own review"
    return None


def _note_problems(record: dict, edge: dict, where: str, *, deferred: bool = False) -> list[str]:
    target = edge["to"]
    # The write form contains placeholders; the example supplies concrete field values.
    template = gate_state.parse_note(record["write"])
    if template.state != target:
        return [f"{where}: write form {record['write']!r} does not name the {target} gate"]
    if target == "verified":
        problem = _verified_write_problem(record["write"], deferred)
        if problem:
            return [f"{where}: {problem}"]
    if "example" not in record:
        return [f"{where}: a gate note requires an example"]
    example = record["example"]
    parsed = gate_state.parse_note(example)
    if parsed.kind != "gate" or parsed.state != target:
        return [f"{where}: example {example!r} is not a {target} gate ({parsed.kind}: {parsed.why or parsed.state})"]
    for note, field in ((template, "write"), (parsed, "example")):
        back = gate_state.is_back_edge(gate_state.Gate(target, note.detail, ""))
        if back != edge.get("back", False):
            return [f"{where}: {field} {record[field]!r}: back-edge marker is {back}"]
    is_deferred = parsed.verdict is not None and parsed.verdict.deferred_to is not None
    if deferred and not is_deferred:
        return [f"{where}: example {example!r} does not defer its review"]
    if is_deferred and not deferred:
        return [f"{where}: example {example!r} defers the review the edge requires"]
    return []


def _edge_problems(edge: dict) -> list[str]:
    ends = (edge["from"], edge["to"])
    where = f"{'back edge' if edge.get('back') else 'edge'} {ends[0]}→{ends[1]}"
    judge, closes, record = edge["judge"], edge["closes_on"], edge["record"]
    kind = record["kind"]
    out = []
    if ":" in closes and not (SCHEMAS / f"{closes.split(':', 1)[1]}.schema.json").is_file():
        out.append(f"{where}: closes_on {closes}: no schema file under flow/schemas")
    if judge == "human" and closes != "message:gate-question":
        out.append(f"{where}: human edge closes on {closes}")
    if (judge == "none") != (kind == "derived"):
        out.append(f"{where}: judge {judge} with record kind {kind!r}")
    if edge.get("back") and ends not in _BACK:
        out.append(f"{where}: not one of the task flow's back edges")
    expected_kind = "derived" if ends in _DERIVED else "log"
    if kind != expected_kind:
        out.append(f"{where}: expected a {expected_kind} record, got {kind!r}")
    elif kind == "log":
        if ends[1] == "closed":
            if record["write"] != "tasks done":
                out.append(f"{where}: closing the task requires the tasks done command")
        else:
            out.extend(_note_problems(record, edge, where))
    return out


def _rules(manifest: dict) -> list[str]:
    out = []
    states = [s for s in gate_state.STATES if s != "outside"]
    ids = [node["id"] for node in manifest["nodes"]]
    if ids != states:
        out.append(f"nodes {ids} are not flow-state's STATES {states}")

    judges = {"none", "model", "human", "reviewer"}
    if set(manifest["judges"]) != judges:
        out.append(f"task judges must be {sorted(judges)}")

    edges = manifest["edges"]
    forward = [edge for edge in edges if not edge.get("back")]
    gate_to = [e["to"] for e in forward if e["record"]["kind"] == "log" and e["to"] != "closed"]
    if gate_to != list(gate_state.GATE_STATES):
        out.append(f"note-recorded edges lead to {gate_to}, not GATE_STATES {list(gate_state.GATE_STATES)}")
    for path, chain in (("direct", _DIRECT), ("planned", _PLANNED)):
        got = [(e["from"], e["to"]) for e in forward if path in e["paths"]]
        if sorted(got) != sorted(zip(chain, chain[1:])):
            out.append(f"{path} path is {got}, not the chain {chain}")

    backs = [(e["from"], e["to"]) for e in edges if e.get("back")]
    if sorted(backs) != sorted(_BACK):
        out.append(f"back edges are {backs}, not {_BACK}")
    human = [(e["from"], e["to"]) for e in edges if e["judge"] == "human"]
    if human != _HUMAN:
        out.append(f"human-judged edges are {human}, not {_HUMAN}")
    reviewed = [(e["from"], e["to"], e["closes_on"]) for e in edges if e["judge"] == "reviewer"]
    if reviewed != _REVIEWER:
        out.append(f"reviewer edges are {reviewed}, not {_REVIEWER}")

    variants = []
    for edge in edges:
        out.extend(_edge_problems(edge))
        for v in edge.get("variants", []):
            variants.append((edge["from"], edge["to"], v["id"], v["path"], v["judge"], v["closes_on"]))
            where = f"variant {v['id']} of {edge['from']}→{edge['to']}"
            if "planned" not in edge["paths"]:
                out.append(f"{where}: the edge is not on the planned path")
            out.extend(_note_problems(v["record"], edge, where, deferred=True))
            ob = v["obligation"]
            if (ob["from"], ob["to"], ob["closes_on"]) not in reviewed:
                out.append(f"{where}: obligation {ob['from']}→{ob['to']} ({ob['closes_on']}) is not a reviewer edge")
    if variants != _VARIANTS:
        out.append(f"edge variants are {variants}, not {_VARIANTS}")
    return out


def _exit_note(edge: dict) -> str:
    return f"{' / '.join(edge['paths'])}; closes on {edge['closes_on']}"


def _exit_details(edge: dict) -> list[str]:
    lines = []
    for variant in edge.get("variants", []):
        ob = variant["obligation"]
        lines.append(
            f"  - **{variant['path']} ({variant['id']})**: {variant['artifact']}. "
            f"Check: {variant['check']}. Judged by {variant['judge']}. Closes on {variant['closes_on']}. "
            f"Write `{variant['record']['write']}`. The parent owes the {ob['from']} → {ob['to']} "
            f"review ({ob['closes_on']})."
        )
    return lines


def load() -> Profile:
    return Profile(
        name="task",
        additions=json.loads((SCHEMAS / "flow-profile-task.schema.json").read_text())["$defs"],
        step_records=True,
        rules=_rules,
        exit_note=_exit_note,
        exit_details=_exit_details,
    )
