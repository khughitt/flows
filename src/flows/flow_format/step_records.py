"""Step records: a node's provenance and revision history, checked against its prose and contract digests."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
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
) -> list[str]:
    """A step record against its schema, node identity, fragment and manifest digests."""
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
            f"step {sid} sidecar active prose_sha256 {active['prose_sha256']} != fragment prose_sha256 {prose_sha256}"
        )
    if active["contract_sha256"] != exp_contract_sha256:
        out.append(
            f"step {sid} sidecar active contract_sha256 {active['contract_sha256']} != manifest contract_sha256 {exp_contract_sha256}"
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
        record, node, prose_sha256(flow_dir, node),
        contract_sha256(manifest, node["id"]), _schema(),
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


_REPO_GIT_ENV = frozenset({
    "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR",
    "GIT_DIR",
    "GIT_GRAFT_FILE",
    "GIT_IMPLICIT_WORK_TREE",
    "GIT_INDEX_FILE",
    "GIT_NAMESPACE",
    "GIT_NO_REPLACE_OBJECTS",
    "GIT_OBJECT_DIRECTORY",
    "GIT_PREFIX",
    "GIT_QUARANTINE_PATH",
    "GIT_REPLACE_REF_BASE",
    "GIT_SHALLOW_FILE",
    "GIT_SUPER_PREFIX",
    "GIT_WORK_TREE",
})


def _git_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items() if k not in _REPO_GIT_ENV}


def _run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=_git_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=False,
        )
    except OSError as e:
        raise ValueError(f"refresh-steps requires git: {e}") from e


def _git_work_tree(flow_dir: Path) -> tuple[Path, bool]:
    """Return `(git_root, has_head_commit)` for `flow_dir`, or raise ValueError outside a git work tree."""
    resolved = flow_dir.resolve()
    rev = _run_git(resolved, "rev-parse", "--is-inside-work-tree", "--show-toplevel")
    lines = rev.stdout.splitlines()
    if rev.returncode != 0 or len(lines) != 2 or lines[0] != b"true":
        raise ValueError(f"refresh-steps requires a git work tree: {flow_dir}")
    git_root = Path(os.fsdecode(lines[1])).resolve()
    head = _run_git(git_root, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    if head.returncode == 0:
        return git_root, True
    unborn = _run_git(git_root, "symbolic-ref", "--quiet", "HEAD")
    if unborn.returncode == 0 and _run_git(git_root, "rev-parse", "--verify", "--quiet", "HEAD").returncode != 0:
        return git_root, False
    raise ValueError(f"refresh-steps could not resolve HEAD in {git_root}")


def _head_revisions(git_root: Path, has_head: bool, rel_path: str) -> list[dict]:
    """Return the `revisions` list of `rel_path` as committed at HEAD, or `[]` when absent."""
    if not has_head:
        return []
    ls = _run_git(git_root, "--literal-pathspecs", "ls-tree", "-z", "HEAD", "--", rel_path)
    if ls.returncode != 0:
        raise ValueError(f"HEAD:{rel_path}: git ls-tree failed: {ls.stderr.decode('utf-8', 'replace').strip()}")
    if not ls.stdout:
        return []
    meta, _ = ls.stdout.split(b"\0", 1)[0].split(b"\t", 1)
    mode, obj_type, oid = meta.decode("ascii").split()
    if mode not in ("100644", "100755") or obj_type != "blob":
        raise ValueError(f"HEAD:{rel_path}: expected regular file, got {mode} {obj_type}")
    blob = _run_git(git_root, "cat-file", "blob", oid)
    if blob.returncode != 0:
        raise ValueError(f"HEAD:{rel_path}: git cat-file failed: {blob.stderr.decode('utf-8', 'replace').strip()}")
    try:
        doc = json.loads(blob.stdout.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"HEAD:{rel_path}: {e}") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("revisions"), list):
        raise ValueError(f"HEAD:{rel_path}: step record has no revisions list")
    revs = doc["revisions"]
    if not all(
        isinstance(r, dict)
        and isinstance(r.get("prose_sha256"), str)
        and isinstance(r.get("contract_sha256"), str)
        for r in revs
    ):
        raise ValueError(f"HEAD:{rel_path}: step record revisions are malformed")
    return revs


def _record_subjects(record: dict) -> list[dict]:
    subjects: list[dict] = []
    for evt in record["events"]:
        subjects.append(evt["subject"])
        target = evt["claim"]["adoption"].get("target")
        if isinstance(target, dict) and target.get("binding") == "revision":
            subjects.append(target)
    for inc in record["incidents"]:
        subjects.append(inc["subject"])
    for asmt in record["assessments"]:
        subjects.append(asmt["subject"])
        if asmt["kind"] == "approval":
            target = asmt["result"].get("target")
            if isinstance(target, dict) and target.get("binding") == "revision":
                subjects.append(target)
    return subjects


def _subject_matches_digests(subj: dict, rev: dict) -> bool:
    p_hash = subj.get("prose_sha256")
    c_hash = subj.get("contract_sha256")
    return (
        (p_hash is not None or c_hash is not None)
        and (p_hash is None or rev["prose_sha256"] == p_hash)
        and (c_hash is None or rev["contract_sha256"] == c_hash)
    )


def _last_revision_is_cited(record: dict) -> bool:
    """True when an event, incident, assessment or retro in `record` cites the last revision
    and no earlier revision in `record` already satisfies that citation."""
    revs = record["revisions"]
    prior, last = revs[:-1], revs[-1]
    last_inputs = last.get("inputs_sha256")
    for subj in _record_subjects(record):
        if _subject_matches_digests(subj, last) and not any(_subject_matches_digests(subj, r) for r in prior):
            return True
        run_rev = subj.get("run_revision")
        if (
            isinstance(run_rev, dict)
            and run_rev.get("kind") == "stamp"
            and last_inputs is not None
            and run_rev.get("inputs_sha256") == last_inputs
            and not any(r.get("inputs_sha256") == last_inputs for r in prior)
        ):
            return True
    return False


def _last_revision_in_head(revs: list[dict], head_revs: list[dict]) -> bool:
    """True when replacing `revs[-1]` would drop a revision committed at HEAD."""
    last_key = (revs[-1]["prose_sha256"], revs[-1]["contract_sha256"])
    head_count = sum(1 for r in head_revs if (r["prose_sha256"], r["contract_sha256"]) == last_key)
    prior_count = sum(1 for r in revs[:-1] if (r["prose_sha256"], r["contract_sha256"]) == last_key)
    return prior_count < head_count


def refresh(flow_dir: Path, manifest: dict, locator_base: Path) -> list[str]:
    """Update each step record whose node's prose or contract changed, and return those
    node ids. When a record's last revision is not committed at HEAD and nothing in the
    record cites it, replace that revision (or drop it when the edit reverted to the
    previous revision); otherwise append. A new revision also records the flow's inputs
    digest as it is when the revision is written. Locator paths are relative to
    `locator_base`. Requires `flow_dir` to lie inside a git work tree; the caller has
    found no `shape_problems`."""
    git_root, has_head = _git_work_tree(flow_dir)
    resolved_flow = flow_dir.resolve()
    inputs = directory.inputs_sha256(flow_dir)
    where = resolved_flow.relative_to(locator_base.resolve()).as_posix()
    updates: list[tuple[Path, dict, str]] = []
    for node in manifest["nodes"]:
        path = flow_dir / directory.STEPS / f"{node['id']}.json"
        record = json.loads(path.read_text(encoding="utf-8"))
        revs = record["revisions"]
        last = revs[-1]
        prose, contract = prose_sha256(flow_dir, node), contract_sha256(manifest, node["id"])
        if last["prose_sha256"] == prose and last["contract_sha256"] == contract:
            continue
        rel_git = (resolved_flow / directory.STEPS / f"{node['id']}.json").relative_to(git_root).as_posix()
        head_revs = _head_revisions(git_root, has_head, rel_git)
        replaceable = not _last_revision_in_head(revs, head_revs) and not _last_revision_is_cited(record)
        if replaceable and len(revs) >= 2 and (revs[-2]["prose_sha256"], revs[-2]["contract_sha256"]) == (prose, contract):
            revs.pop()
        else:
            new_rev = {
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
            }
            if replaceable:
                revs[-1] = new_rev
            else:
                revs.append(new_rev)
        updates.append((path, record, node["id"]))
    for path, record, _ in updates:
        path.write_text(json.dumps(record, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return [node_id for _, _, node_id in updates]
