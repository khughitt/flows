"""Serialize the source of one attended implementation review and its gate."""

from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import tempfile
from uuid import uuid4

from flows import flow_state, task_records
from flows.review import band, rounds
from flows.review.contracts import encode

__all__ = [
    "DispatchError", "abort_native", "band_evidence", "band_state", "binding", "inspect", "open_slot", "record_receipt", "refuse_revision_conflict",
    "refuse_band", "replay", "require_admission", "require_band_host", "require_unbound", "settle_band", "source",
]

_SLOT = re.compile(r"dispatch-slot-([1-9]\d*)\.json")
_IMPL_FILE = re.compile(r"(?:round-impl-\d+\.json|review-impl-\d+\.(?:json|md)|verdict-\d+(?:-dispositions)?\.json)")
_GATE = re.compile(r"gate:\s*(\S+)")
_KEY = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,191}")


class DispatchError(ValueError):
    """The source cannot admit, publish or settle a dispatch."""


def _digest(document):
    return sha256(encode(document)).hexdigest()


def _read(path):
    try:
        data = json.loads(path.read_bytes())
    except (OSError, ValueError) as error:
        raise DispatchError(f"cannot read {path}: {error}") from error
    if not isinstance(data, dict):
        raise DispatchError(f"{path} must contain a JSON object")
    return data


def _policy(task):
    configured = os.environ.get("FLOW_REVIEW_DISPATCH_POLICY")
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    path = Path(configured) if configured else config / "flows" / "review-dispatch.json"
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        if not configured:
            return None
        raise
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid not in (0, os.geteuid()) or metadata.st_mode & 0o022:
        raise DispatchError(f"untrusted review host designation file {path}")
    policy = _read(path)
    if task not in policy:
        return None
    pin = policy[task]
    if not (
        isinstance(pin, dict) and {"host", "occurrence", "admit"} <= pin.keys() <= {"host", "occurrence", "admit", "band", "band_namespace"}
        and isinstance(pin["host"], str) and pin["host"].strip()
        and isinstance(pin["occurrence"], str) and _KEY.fullmatch(pin["occurrence"])
        and type(pin["admit"]) is bool and type(pin.get("band", False)) is bool
        and ("band_namespace" not in pin or isinstance(pin["band_namespace"], str)
             and re.fullmatch(r"[0-9a-f]{32}", pin["band_namespace"]))
    ):
        raise DispatchError(f"invalid review host designation for {task} in {path}")
    if pin["host"] != socket.gethostname():
        raise DispatchError(f"impl review for {task} must use designated host {pin['host']}")
    return pin


def _lock_path(task):
    records = task_records.records_directory(task)
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=records, stdin=subprocess.DEVNULL, capture_output=True, check=True, text=True,
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise DispatchError(f"cannot resolve the records Git directory for {task}: {error}") from error
    common = str(Path(result.stdout.strip()).resolve(strict=True))
    state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state")
    return state / "flows" / "review-dispatch" / f"{_digest([common, task, 'impl'])}.lock"


def _files(show):
    return {entry["name"]: Path(entry["path"]) for entry in show.get("files", [])}


def _slot(show, key=None):
    files = _files(show)
    numbered = []
    for name in files.keys() | rounds.ledger_positions(show).keys():
        if match := _SLOT.fullmatch(name):
            if name not in files:
                raise DispatchError(f"dispatch slot attachment {name} is missing")
            numbered.append((int(match[1]), files[name]))
    for n, path in sorted(numbered, reverse=True):
        slot = _read(path)
        if (slot.get("schema") != 1 or slot.get("slot") != n or slot.get("task") != show["task"]["id"]
                or not {"key", "host", "gate", "history", "children_revision", "request"} <= slot.keys()
                or not isinstance(slot["children_revision"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", slot["children_revision"])
                or not isinstance(slot["request"], dict) or not {"selector", "occurrence", "tree"} <= slot["request"].keys()):
            raise DispatchError(f"{path.name} is not a valid dispatch slot for this task")
        if key is None or slot["key"] == key:
            return slot
    return None


def _receipt(show, slot):
    name = f"dispatch-result-{slot['slot']}.json"
    path = _files(show).get(name)
    if path is None:
        if name in rounds.ledger_positions(show):
            raise DispatchError(f"dispatch result attachment {name} is missing")
        return None
    receipt = _read(path)
    if receipt.get("schema") != 1 or receipt.get("key") != slot["key"]:
        raise DispatchError(f"{name} does not bind the dispatch slot")
    if receipt.get("outcome") not in ("published", "stopped", "refused"):
        raise DispatchError(f"{name} has an unknown disposition")
    if receipt["outcome"] == "published":
        pointer = receipt.get("record")
        if not isinstance(pointer, dict) or set(pointer) != {"name", "sha256"}:
            raise DispatchError(f"{name} has no valid review pointer")
        record_path = _files(show).get(pointer["name"])
        if (record_path is None or not re.fullmatch(r"review-impl-[1-9]\d*\.json", pointer["name"])
                or sha256(record_path.read_bytes()).hexdigest() != pointer["sha256"]):
            raise DispatchError(f"{name} does not match the attached review")
    return receipt


def _settled(show, slot):
    receipt = _receipt(show, slot)
    if receipt is None:
        return False
    if slot["request"]["selector"] != "band" or receipt["outcome"] == "stopped":
        return True
    path = _files(show).get(f"dispatch-settled-{slot['slot']}.json")
    if path is None:
        return False
    settled = _read(path)
    if settled != {"schema": 1, "key": slot["key"], "receipt_digest": _digest(receipt)}:
        raise DispatchError("Band settlement does not bind the source receipt")
    return True


def _gate(show, state):
    task = show["task"]
    if state["state"] != "implementing" or state["inconsistent"]:
        raise DispatchError("the implementation gate occurrence is closed or missing")
    for index, note in reversed(list(enumerate(task.get("notes", [])))):
        text = note["text"].strip()
        if not text.startswith("gate:"):
            continue
        match = _GATE.match(text)
        if match and match[1] in ("planned", "implementing") and task["status"] not in ("done", "dropped", "moved"):
            if flow_state.check_note(text) == (0, f"gate {match[1]}"):
                return _digest([index, note])
        break
    raise DispatchError("the implementation gate occurrence is closed or missing")


def _history(show):
    files = _files(show)
    notes = [note for note in show["task"].get("notes", [])
             if note["text"].lstrip().startswith(("review: impl ", "review regime: impl "))]
    digests = {name: sha256(path.read_bytes()).hexdigest() for name, path in files.items()
               if _IMPL_FILE.fullmatch(name)}
    positions = {name: pos for name, pos in rounds.ledger_positions(show).items() if _IMPL_FILE.fullmatch(name)}
    return _digest([notes, digests, positions])


@contextmanager
def source(task):
    """Hold the designated host's lock through the source check and write."""
    try:
        show = task_records.show(task)
        task = show["task"]["id"]
        pin = _policy(task)
        if pin is None:
            if (slot := _slot(show)) is not None and not _settled(show, slot):
                raise DispatchError("dispatch history exists but host designation is unavailable")
            yield show, None
            return
        path = _lock_path(task)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if pin != _policy(task):
                raise DispatchError("review host designation changed while acquiring the lock")
            show = task_records.show(task)
            if (slot := _slot(show)) is not None and not _settled(show, slot):
                if slot["host"] != pin["host"] or slot["request"]["occurrence"] != pin["occurrence"]:
                    raise DispatchError("outstanding dispatch belongs to a different host designation")
            yield show, pin
    except (task_records.TasksError, flow_state.FlowStateError, OSError) as error:
        raise DispatchError(str(error)) from error


def _check_history(show, slot):
    name = f"dispatch-incident-{slot['slot']}.json"
    if name in _files(show):
        raise DispatchError("outstanding dispatch has changed impl history or gate; reconcile the incident")
    state, revisions = flow_state.evaluated(show)
    history = _history(show)
    try:
        gate = _gate(show, state)
    except DispatchError:
        gate = None
    if (slot["gate"] != gate or slot["history"] != history
            or slot["children_revision"] != revisions.children):
        _attach(show, name, {"schema": 1, "key": slot["key"], "observed_gate": gate,
                             "observed_history": history, "observed_children_revision": revisions.children}, revisions)
        raise DispatchError("outstanding dispatch has changed impl history or gate; reconcile the incident")
    return revisions


def refuse_revision_conflict(error, task, slot=None):
    """A failed compare never advances a round. Preserve actual history changes for reconciliation."""
    subjects = {"task_revision_mismatch": "task", "task_children_revision_mismatch": "direct children",
                "task_parent_revision_mismatch": "parent"}
    if error.kind not in subjects:
        return
    if slot is not None:
        fresh = task_records.show(task)
        if _slot(fresh) != slot:
            raise DispatchError("dispatch binding changed; reconcile it before retrying") from error
        _check_history(fresh, slot)
    subject = subjects[error.kind]
    raise DispatchError(f"{subject} changed after validation; reevaluate before retrying the same occurrence") from error


def require_unbound(show):
    """Ordinary impl writers and verified closure must leave an open slot alone."""
    if (slot := _slot(show)) is not None and not _settled(show, slot):
        if _receipt(show, slot) is None:
            _check_history(show, slot)
        raise DispatchError(f"outstanding dispatch {slot['key']}; reconcile it before writing")


def band_state(task, key=None):
    try:
        show = task_records.show(task)
        slot = _slot(show, key)
        if slot is None:
            return None, None, False
        return slot, _receipt(show, slot), _settled(show, slot)
    except (task_records.TasksError, OSError) as error:
        raise DispatchError(str(error)) from error


def band_evidence(task, key, checkout):
    slot, receipt, _ = band_state(task, key)
    if not slot or slot["request"]["selector"] != "band" or receipt is not None:
        return None
    row = band.call(checkout, "inspect", key)
    raw, evidence = band.handoff(slot, row)
    return evidence | {"input_sha256": sha256(raw).hexdigest(), "admission": band.admission(slot, row)}


def binding(show, key, reviewer, mode, input_digest, evidence):
    """Validate the origin of a keyed publication, which may be a retry."""
    slot = _slot(show, key)
    if slot is None:
        raise DispatchError("unknown review dispatch key")
    request = slot["request"]
    receipt = _receipt(show, slot)
    expected_mode = "self" if request["selector"] == "native" else "fallback"
    if request["selector"] == "band":
        if receipt is None:
            if evidence is None or evidence["input_sha256"] != input_digest:
                raise DispatchError("output differs from the authenticated Band handoff")
            session = evidence["session"]
        else:
            session = receipt.get("session")
    else:
        session = request.get("session")
    if not session or reviewer.get("session") != session or mode != expected_mode:
        raise DispatchError("reviewer origin does not match the dispatch binding")
    revisions = None
    if receipt is None:
        revisions = _check_history(show, slot)
        if evidence is not None:
            show, revisions = _bind_attempt(show, slot, evidence["admission"], revisions)
    return slot, receipt, show, revisions


def _bind_attempt(show, slot, admission, revisions):
    name = f"dispatch-attempt-{slot['slot']}.json"
    document = {"schema": 1, **admission}
    if path := _files(show).get(name):
        if _read(path) != document:
            raise DispatchError("Band attempt differs from the stored admission")
        return show, revisions
    try:
        _attach(show, name, document, revisions)
    except task_records.TasksError as error:
        refuse_revision_conflict(error, slot["task"], slot)
        raise
    fresh = task_records.show(slot["task"])
    if _slot(fresh) != slot or _receipt(fresh, slot) is not None:
        raise DispatchError("source binding changed while saving the Band attempt")
    return fresh, _check_history(fresh, slot)


def replay(receipt, stored, input_digest):
    """Return the same record and exact bytes once the atomic result exists."""
    if receipt["outcome"] != "published":
        raise DispatchError(f"dispatch publication already {receipt['outcome']}")
    pointer = receipt["record"]
    if receipt["input_sha256"] != input_digest:
        raise DispatchError("dispatch output differs from the published submission")
    for review in stored:
        if (f"review-impl-{review.round}.json" == pointer["name"]
                and sha256(review.raw).hexdigest() == pointer["sha256"]
                and review.document["input_sha256"] == input_digest
                and review.session == receipt["session"]):
            return review
    raise DispatchError("the published dispatch record does not match its receipt")


def record_receipt(slot, document, data, evidence):
    """The result attachment included in the recorder's existing atomic write."""
    return f"dispatch-result-{slot['slot']}.json", {
        "schema": 1, "outcome": "published", "key": slot["key"],
        "input_sha256": document["input_sha256"], "session": document["reviewer"]["session"],
        "record": {"name": f"review-impl-{document['round']}.json", "sha256": sha256(data).hexdigest()},
        **({"attempt": evidence["attempt"], "permit": evidence["permit"], "lead": evidence["native"],
            "specialist": evidence["specialist"]} if evidence else {}),
    }


def _attach(show, name, document, revisions):
    with tempfile.TemporaryDirectory(prefix="review-dispatch-") as directory:
        path = Path(directory) / name
        path.write_bytes(encode(document))
        task_records.attach_round(show["task"]["id"], [path], [], revisions=revisions)


def open_slot(task, path, checkout, *, required_selector=None):
    """Open one immutable slot and replay identical inputs without reserving a round."""
    request = _read(path)
    if required_selector is not None and request.get("selector") != required_selector:
        raise DispatchError("dispatch run requires the Band selector")
    if not (
        isinstance(request.get("occurrence"), str) and _KEY.fullmatch(request["occurrence"])
        and request.get("selector") in ("native", "manual", "band")
        and isinstance(request.get("tree"), str) and re.fullmatch(r"[0-9a-f]{40}", request["tree"])
    ):
        raise DispatchError("invalid dispatch occurrence, selector or tree")
    with source(task) as (show, pin):
        if show["task"]["id"] != task:
            raise DispatchError("open the dispatch under the canonical task id")
        if pin is None or pin["occurrence"] != request["occurrence"]:
            raise DispatchError("a matching review host designation is required")
        if request["selector"] == "band":
            namespace = pin.get("band_namespace")
            if not namespace or request.get("band_namespace", namespace) != namespace:
                raise DispatchError("Band request does not match the operator's pinned journal namespace")
            request = {**request, "band_namespace": namespace}
        previous = _slot(show)
        if previous is not None:
            receipt = _receipt(show, previous)
            if previous["request"]["occurrence"] == request["occurrence"]:
                if previous["request"] != request:
                    raise DispatchError("outstanding dispatch has different bindings")
                if receipt is None:
                    _check_history(show, previous)
                return previous
            if not _settled(show, previous):
                raise DispatchError("reconcile the outstanding dispatch before opening a successor")
        if not pin["admit"]:
            raise DispatchError("review dispatch admission is disabled")
        if request["selector"] == "band":
            if not pin.get("band", False):
                raise DispatchError("Band dispatch admission is disabled")
            band.validate(task, request, checkout)
        else:
            band.validate_work(task, request, checkout)
            if not isinstance(request.get("session"), str) or not _KEY.fullmatch(request["session"]):
                raise DispatchError("native and manual dispatches require the originating session")
        state, revisions = flow_state.evaluated(show)
        gate = _gate(show, state)
        history = _history(show)
        try:
            current = flow_state.fingerprint(checkout)
        except flow_state.FlowStateError as error:
            raise DispatchError(str(error)) from error
        if current != request["tree"]:
            raise DispatchError("dispatch tree differs from the current covered fingerprint")
        n = 1 if previous is None else previous["slot"] + 1
        slot = {"schema": 1, "task": task, "host": pin["host"], "slot": n,
                "key": f"flows-{uuid4().hex}", "gate": gate, "history": history, "request": request,
                "children_revision": revisions.children, "predecessor": previous["key"] if previous else None}
        try:
            _attach(show, f"dispatch-slot-{n}.json", slot, revisions)
        except task_records.TasksError as error:
            refuse_revision_conflict(error, task)
            raise
        return slot


def inspect(task, key=None):
    """Read the recorded slot and disposition without changing source state."""
    slot, receipt, settled = band_state(task, key)
    return None if slot is None else {"slot": slot, "result": receipt, "settled": settled}


def require_band_host(task, slot):
    """Check the source host before changing Band's journal outside the source lock."""
    with source(task) as (show, pin):
        if (pin is None or pin["host"] != slot["host"] or pin["occurrence"] != slot["request"]["occurrence"]
                or pin.get("band_namespace") != slot["request"]["band_namespace"] or _slot(show) != slot):
            raise DispatchError("the Band attempt is outside the current host designation")


def require_admission(task, slot, checkout):
    """A definitive absent Band attempt may only be submitted with admission still enabled."""
    with source(task) as (show, pin):
        if (pin is None or not pin["admit"] or not pin.get("band", False)
                or _slot(show) != slot or _receipt(show, slot) is not None):
            raise DispatchError("new Band admissions are closed for this occurrence")
        _check_history(show, slot)
        band.validate(task, slot["request"], checkout)
        if flow_state.fingerprint(checkout) != slot["request"]["tree"]:
            raise DispatchError("dispatch tree differs from the current covered fingerprint")


def refuse_band(slot, row, detail):
    """Fence a final source refusal for a permit; source-history incidents stay unresolved."""
    raw, evidence = band.handoff(slot, row)
    with source(slot["task"]) as (show, _):
        if _slot(show) != slot:
            raise DispatchError("dispatch binding changed during publication")
        if receipt := _receipt(show, slot):
            return receipt
        revisions = _check_history(show, slot)
        show, revisions = _bind_attempt(show, slot, band.admission(slot, row), revisions)
        receipt = {"schema": 1, "outcome": "refused", "key": slot["key"], "attempt": evidence["attempt"],
                   "permit": evidence["permit"], "input_sha256": sha256(raw).hexdigest(), "detail": detail}
        _attach(show, f"dispatch-result-{slot['slot']}.json", receipt, revisions)
        return receipt


def abort_native(task, key, proof_path):
    """Record the named operator's confirmed abort without claiming to stop a native session."""
    try:
        raw = proof_path.read_bytes()
        proof = json.loads(raw)
    except (OSError, ValueError) as error:
        raise DispatchError(f"cannot read native abort proof: {error}") from error
    with source(task) as (show, pin):
        slot = _slot(show)
        if pin is None or slot is None or slot["key"] != key or slot["request"]["selector"] not in ("native", "manual"):
            raise DispatchError("no designated native or manual dispatch matches this key")
        if (not isinstance(proof, dict) or proof.get("key") != key
                or proof.get("session") != slot["request"]["session"]
                or proof.get("outcome") not in ("never-started", "drained")
                or not isinstance(proof.get("evidence"), str) or not proof["evidence"].strip()):
            raise DispatchError("native abort proof must bind the exact key, session and observed disposition")
        receipt = {"schema": 1, "outcome": "stopped", "key": key, "operator_evidence": proof,
                   "proof_sha256": sha256(raw).hexdigest()}
        previous = _receipt(show, slot)
        if previous is not None:
            if previous != receipt:
                raise DispatchError("the dispatch already has a different result")
            return previous
        revisions = _check_history(show, slot)
        try:
            _attach(show, f"dispatch-result-{slot['slot']}.json", receipt, revisions)
        except task_records.TasksError as error:
            refuse_revision_conflict(error, task, slot)
            raise
        return receipt


def settle_band(slot, row):
    """Record drained cancellation, or the journal's acknowledgement of our exact result."""
    fence = band.fence(slot, row) if row.get("status") == "cancelled-before-admission" else None
    admission = None if fence else band.admission(slot, row)
    with source(slot["task"]) as (show, _):
        if _slot(show) != slot:
            raise DispatchError("dispatch binding changed during settlement")
        receipt = _receipt(show, slot)
        if _settled(show, slot):
            return receipt
        if fence is not None:
            if receipt is not None or f"dispatch-attempt-{slot['slot']}.json" in _files(show):
                raise DispatchError("pre-admission cancellation contradicts a source attempt")
            revisions = _check_history(show, slot)
            receipt = {"schema": 1, "outcome": "stopped", "key": slot["key"], "fence": fence}
            _attach(show, f"dispatch-result-{slot['slot']}.json", receipt, revisions)
            return receipt
        if row.get("executionHeld") is not False or row.get("reviewHeld") is not False:
            return None
        if receipt is None:
            if row.get("status") != "stopped" or row.get("permit") is not None or not row.get("stop"):
                raise DispatchError("Band cancellation has no terminal drain evidence")
            revisions = _check_history(show, slot)
            show, revisions = _bind_attempt(show, slot, admission, revisions)
            receipt = {"schema": 1, "outcome": "stopped", "key": slot["key"], "attempt": admission["attempt"],
                       "stop": row["stop"], "drain_digest": row.get("drainDigest")}
            _attach(show, f"dispatch-result-{slot['slot']}.json", receipt, revisions)
        else:
            if row.get("publication") != {"outcome": receipt["outcome"], "receiptDigest": _digest(receipt)}:
                raise DispatchError("Band acknowledgement does not bind the source result")
            _, revisions = flow_state.evaluated(show)
            _attach(show, f"dispatch-settled-{slot['slot']}.json",
                    {"schema": 1, "key": slot["key"], "receipt_digest": _digest(receipt)}, revisions)
        return receipt
