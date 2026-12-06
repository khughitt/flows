"""A flow manifest (`flow.json`): the core schema, what a profile adds, and the rules over nodes and edges."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import jsonschema

from .profile import Profile

__all__ = [
    "MANIFEST", "RECORD_KINDS", "SCHEMAS", "ManifestError", "composed_schema", "outgoing",
    "read", "record_problems", "schema_problems", "structure_problems",
]

SCHEMAS = Path(__file__).resolve().parents[3] / "flow" / "schemas"
MANIFEST = "flow.json"
RECORD_KINDS = ("log", "artifact", "exchange", "derived")


class ManifestError(ValueError):
    """The manifest cannot be read as a JSON object."""


def read(flow_dir: Path) -> dict:
    path = flow_dir / MANIFEST
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(f"{MANIFEST}: missing from {flow_dir}") from None
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ManifestError(f"{MANIFEST}: {e}") from None
    if not isinstance(manifest, dict):
        raise ManifestError(f"{MANIFEST}: not a JSON object")
    return manifest


def composed_schema(profile: Profile | None) -> dict:
    """The core schema with a profile's additions merged in.

    A profile contributes only new `properties` and further `required` names to a
    definition the core already has, so no composition can remove or loosen a core
    rule. Anything else in its additions is a programming error and raises.
    """
    schema = json.loads((SCHEMAS / "flow.schema.json").read_text())
    if profile is None:
        return schema
    defs = schema["$defs"]
    for name, added in profile.additions.items():
        if name not in defs or defs[name].get("type") != "object":
            raise ValueError(f"profile {profile.name}: no core definition {name!r} to add to")
        extra = set(added) - {"properties", "required"}
        if extra:
            raise ValueError(f"profile {profile.name}: {name} may add only properties and required, not {sorted(extra)}")
        target = defs[name]
        restated = set(added.get("properties", {})) & set(target["properties"])
        if restated:
            raise ValueError(f"profile {profile.name}: {name} restates core field(s) {sorted(restated)}")
        target["properties"].update(copy.deepcopy(added.get("properties", {})))
        target["required"] = target["required"] + [r for r in added.get("required", []) if r not in target["required"]]
    return schema


def _where(error: jsonschema.ValidationError) -> str:
    out = ""
    for part in error.absolute_path:
        out += f"[{part}]" if isinstance(part, int) else (f".{part}" if out else str(part))
    return out or "manifest"


def schema_problems(manifest: dict, profile: Profile | None) -> list[str]:
    """Check 1: the manifest validates against the core schema plus the profile's additions."""
    validator = jsonschema.Draft202012Validator(composed_schema(profile))
    errors = sorted(validator.iter_errors(manifest), key=lambda e: (list(map(str, e.absolute_path)), e.message))
    return [f"schema: {_where(e)}: {e.message}" for e in errors]


def outgoing(manifest: dict, node_id: str) -> list[dict]:
    return [e for e in manifest["edges"] if e["from"] == node_id]


def structure_problems(manifest: dict) -> list[str]:
    """Check 2: unique ids, declared endpoints, forward order, reachability and a way to end."""
    out: list[str] = []
    order: dict[str, int] = {}
    for i, node in enumerate(manifest["nodes"]):
        if node["id"] in order:
            out.append(f"node {node['id']}: duplicate id")
        else:
            order[node["id"]] = i
    if manifest["entry"] not in order:
        out.append(f"entry {manifest['entry']!r} is not a node")

    seen: set[str] = set()
    forward: dict[str, list[str]] = {n: [] for n in order}
    for edge in manifest["edges"]:
        eid = edge["id"]
        if eid in seen:
            out.append(f"edge {eid}: duplicate id")
        seen.add(eid)
        unknown = [end for end in ("from", "to") if edge[end] not in order]
        for end in unknown:
            out.append(f"edge {eid}: unknown {end} node {edge[end]!r}")
        if unknown:
            continue
        src, dst = order[edge["from"]], order[edge["to"]]
        if edge.get("back"):
            if "why" not in edge:
                out.append(f"edge {eid}: a back edge needs a why")
            if not dst < src:
                out.append(f"edge {eid}: back edge target {edge['to']} is not earlier in nodes than its source {edge['from']}")
        else:
            if not dst > src:
                out.append(
                    f"edge {eid}: target {edge['to']} does not follow its source {edge['from']} in nodes; "
                    'an edge that goes back says "back": true and a why'
                )
            forward[edge["from"]].append(edge["to"])

    if manifest["entry"] in order:
        reached, queue = {manifest["entry"]}, [manifest["entry"]]
        while queue:
            for nxt in forward[queue.pop()]:
                if nxt not in reached:
                    reached.add(nxt)
                    queue.append(nxt)
        for node_id in order:
            if node_id not in reached:
                out.append(f"node {node_id}: not reachable from entry {manifest['entry']} over forward edges")
    if all(forward[n] for n in order):
        out.append("no node is without a way out: every node has a forward edge leaving it")
    return out


def record_problems(manifest: dict, profile: Profile | None) -> list[str]:
    """Check 3: every judge is declared; every record has a known kind with that kind's fields."""
    out: list[str] = []
    schema = composed_schema(profile)
    judges = manifest["judges"]
    for edge in manifest["edges"]:
        eid = edge["id"]
        if edge["judge"] not in judges:
            out.append(f"edge {eid}: judge {edge['judge']!r} is not one of the flow's judges ({', '.join(judges)})")
        kind = edge["record"]["kind"]
        if kind not in RECORD_KINDS:
            out.append(f"edge {eid}: record kind {kind!r} is not one of {', '.join(RECORD_KINDS)}")
            continue
        validator = jsonschema.Draft202012Validator({"$ref": f"#/$defs/record-{kind}", "$defs": schema["$defs"]})
        for error in sorted(validator.iter_errors(edge["record"]), key=lambda e: e.message):
            out.append(f"edge {eid}: {kind} record: {error.message}")
    return out
