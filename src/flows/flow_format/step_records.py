"""Step records: a node's provenance and revision history, checked against its prose and contract digests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import jsonschema

from . import directory
from .manifest import SCHEMAS, outgoing

__all__ = [
    "check_step_sidecar", "contract_sha256", "problems", "prose_sha256", "record_problems", "refresh",
    "shape_problems",
]


def _check_subject(
    subj: dict,
    owner_label: str,
    atom_id: str,
    revisions: list[dict],
    source_ids: set[str],
    out: list[str],
) -> None:
    if subj.get("id") != atom_id:
        out.append(f"{owner_label}: subject id {subj.get('id')!r} != step atom_id {atom_id!r}")
    p_hash = subj.get("prose_sha256")
    c_hash = subj.get("contract_sha256")
    if p_hash is not None or c_hash is not None:
        matched = any(
            (p_hash is None or r["prose_sha256"] == p_hash)
            and (c_hash is None or r["contract_sha256"] == c_hash)
            for r in revisions
        )
        if not matched:
            out.append(
                f"{owner_label}: subject references non-retained revision (prose_sha256={p_hash}, contract_sha256={c_hash})"
            )
    if subj.get("binding") == "historical-excerpt":
        src = subj.get("source")
        if src not in source_ids:
            out.append(f"{owner_label}: historical-excerpt unknown source {src!r}")


def check_step_sidecar(
    sidecar: dict,
    step: dict,
    prose_sha256: str,
    exp_contract_sha256: str,
    step_schema: dict,
    *,
    prose_from: str = "marker",
    contract_from: str = "graph",
) -> list[str]:
    """A step record against its schema, its step's identity and the active digests.

    `prose_from` and `contract_from` name where the expected digests were taken, for the
    messages: a marker block and a graph (schema 2), or a fragment and a manifest.
    """
    out: list[str] = []
    sid = step["id"]
    try:
        jsonschema.validate(sidecar, step_schema)
    except jsonschema.ValidationError as e:
        return [f"step {sid} sidecar schema: {e.message}"]

    if sidecar["id"] != step["atom_id"]:
        out.append(f"step {sid} sidecar id {sidecar['id']!r} != step atom_id {step['atom_id']!r}")
    if sidecar["step_id"] != sid:
        out.append(f"step {sid} sidecar step_id {sidecar['step_id']!r} != {sid!r}")

    revs = sidecar["revisions"]
    active = revs[-1]
    if active["prose_sha256"] != prose_sha256:
        out.append(
            f"step {sid} sidecar active prose_sha256 {active['prose_sha256']} != {prose_from} prose_sha256 {prose_sha256}"
        )
    if active["contract_sha256"] != exp_contract_sha256:
        out.append(
            f"step {sid} sidecar active contract_sha256 {active['contract_sha256']} != {contract_from} contract_sha256 {exp_contract_sha256}"
        )

    source_ids: set[str] = set()
    for src in sidecar["sources"]:
        if src["id"] in source_ids:
            out.append(f"step {sid} sidecar duplicate source id {src['id']!r}")
        source_ids.add(src["id"])
        for loc in (src.get("locator"), src.get("preservation")):
            if isinstance(loc, dict) and isinstance(loc.get("path"), str) and loc["path"].startswith("/"):
                out.append(f"step {sid} sidecar source {src['id']!r} uses absolute path {loc['path']!r}")

    search_ids = {s["id"] for s in sidecar["searches"]}

    for src_ref in sidecar["purpose"]["sources"]:
        if src_ref not in source_ids:
            out.append(f"step {sid} sidecar purpose references unknown source {src_ref!r}")

    for evt in sidecar["events"]:
        _check_subject(evt["subject"], f"step {sid} event {evt['id']}", step["atom_id"], revs, source_ids, out)
        for src_ref in evt["evidence"]:
            if src_ref not in source_ids:
                out.append(f"step {sid} event {evt['id']} references unknown source {src_ref!r}")
        for srch_ref in evt["searches"]:
            if srch_ref not in search_ids:
                out.append(f"step {sid} event {evt['id']} references unknown search {srch_ref!r}")
        adoption = evt["claim"]["adoption"]
        for src_ref in adoption["evidence"]:
            if src_ref not in source_ids:
                out.append(f"step {sid} event {evt['id']} adoption references unknown source {src_ref!r}")
        if isinstance(adoption.get("target"), dict) and adoption["target"].get("binding") == "revision":
            _check_subject(
                adoption["target"],
                f"step {sid} event {evt['id']} adoption.target",
                step["atom_id"],
                revs,
                source_ids,
                out,
            )
        for eq in evt["claim"]["evidence_quality"]:
            if eq["source"] not in source_ids:
                out.append(f"step {sid} event {evt['id']} evidence_quality references unknown source {eq['source']!r}")

    for inc in sidecar["incidents"]:
        _check_subject(inc["subject"], f"step {sid} incident {inc['id']}", step["atom_id"], revs, source_ids, out)
        for src_ref in inc["evidence"]:
            if src_ref not in source_ids:
                out.append(f"step {sid} incident {inc['id']} references unknown source {src_ref!r}")

    for asmt in sidecar["assessments"]:
        _check_subject(asmt["subject"], f"step {sid} assessment {asmt['id']}", step["atom_id"], revs, source_ids, out)
        for src_ref in asmt["evidence"]:
            if src_ref not in source_ids:
                out.append(f"step {sid} assessment {asmt['id']} references unknown source {src_ref!r}")
        if asmt["kind"] == "approval":
            tgt = asmt["result"]["target"]
            if isinstance(tgt, dict) and tgt.get("binding") == "revision":
                _check_subject(
                    tgt,
                    f"step {sid} assessment {asmt['id']} result.target",
                    step["atom_id"],
                    revs,
                    source_ids,
                    out,
                )
        elif asmt["kind"] == "effectiveness":
            res = asmt["result"]
            if not res["outcome"].startswith("unknown") and not res["cases"]:
                out.append(f"step {sid} assessment {asmt['id']} has empty cases for non-unknown outcome")

    return out


def _schema() -> dict:
    return json.loads((SCHEMAS / "step-record.schema.json").read_text())


def prose_sha256(flow_dir: Path, node: dict) -> str:
    """The digest of a node's prose: its fragment file's bytes."""
    return hashlib.sha256((flow_dir / node["prose"]).read_bytes()).hexdigest()


def contract_sha256(manifest: dict, node_id: str) -> str:
    """The digest of a node's contract: the node object and its outgoing edges, in manifest
    order, as canonical JSON (sorted keys, no spaces, UTF-8)."""
    node = next(n for n in manifest["nodes"] if n["id"] == node_id)
    payload = {"node": node, "edges": outgoing(manifest, node_id)}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def record_problems(flow_dir: Path, manifest: dict, node: dict, record: dict) -> list[str]:
    """One step record against its node's current fragment and contract."""
    return check_step_sidecar(
        record, {"id": node["id"], "atom_id": node["atom_id"]}, prose_sha256(flow_dir, node),
        contract_sha256(manifest, node["id"]), _schema(), prose_from="fragment", contract_from="manifest",
    )


def shape_problems(flow_dir: Path, manifest: dict) -> list[str]:
    """Every node has a step record that parses and fits the step-record schema: what a
    refresh needs before it writes any of them."""
    out: list[str] = []
    schema = _schema()
    for node in manifest["nodes"]:
        rel = f"{directory.STEPS}/{node['id']}.json"
        path = flow_dir / rel
        if not path.is_file():
            out.append(f"node {node['id']}: missing step record {rel}")
            continue
        try:
            jsonschema.validate(json.loads(path.read_text(encoding="utf-8")), schema)
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            out.append(f"{rel}: {e}")
        except jsonschema.ValidationError as e:
            out.append(f"{rel}: {e.message}")
    return out


def problems(flow_dir: Path, manifest: dict) -> list[str]:
    """Every node has one step record under steps/, each agreeing with its node; atom ids are unique."""
    out: list[str] = []
    seen: set[str] = set()
    for node in manifest["nodes"]:
        if node["atom_id"] in seen:
            out.append(f"duplicate atom_id {node['atom_id']} on node {node['id']}")
        seen.add(node["atom_id"])
        rel = f"{directory.STEPS}/{node['id']}.json"
        path = flow_dir / rel
        if not path.is_file():
            out.append(f"node {node['id']}: missing step record {rel}")
            continue
        if not (flow_dir / node["prose"]).is_file():
            continue  # the binding rules name the missing fragment
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            out.append(f"{rel}: {e}")
            continue
        out.extend(record_problems(flow_dir, manifest, node, record))
    return out


def refresh(flow_dir: Path, manifest: dict, locator_base: Path) -> list[str]:
    """Append a revision to each step record whose node's prose or contract changed, and
    return those node ids. A new revision also records the flow's inputs digest as it is
    when the revision is written. Locator paths are relative to `locator_base`. The caller
    has found no `shape_problems`."""
    inputs = directory.inputs_sha256(flow_dir)
    where = flow_dir.resolve().relative_to(locator_base.resolve()).as_posix()
    changed: list[str] = []
    for node in manifest["nodes"]:
        path = flow_dir / directory.STEPS / f"{node['id']}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        last = record["revisions"][-1]
        prose, contract = prose_sha256(flow_dir, node), contract_sha256(manifest, node["id"])
        if last["prose_sha256"] == prose and last["contract_sha256"] == contract:
            continue
        record["revisions"].append({
            "prose_sha256": prose,
            "contract_sha256": contract,
            "inputs_sha256": inputs,
            "prose_locator": {
                "kind": "git", "owner": "flows", "path": f"{where}/{node['prose']}", "revision": None,
                "reference": f"node {node['id']} fragment",
            },
            "contract_locator": {
                "kind": "git", "owner": "flows", "path": f"{where}/flow.json", "revision": None,
                "reference": f"nodes[id={node['id']}] and outgoing edges",
            },
        })
        path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        changed.append(node["id"])
    return changed
