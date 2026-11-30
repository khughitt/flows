"""Call the local Band command and verify its admitted binding and publication evidence."""

import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

__all__ = [
    "BandError", "admission", "call", "cancel", "digest", "fence", "handoff",
    "require_namespace", "submit", "validate", "validate_work",
]

_HASH = re.compile(r"[0-9a-f]{64}")
_OID = re.compile(r"[0-9a-f]{40}")
_TOKEN = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,191}")
_ROOT = Path(__file__).resolve().parents[3]


class BandError(ValueError):
    """Band evidence is unavailable or fails to bind this source request."""


def digest(value):
    # The Band contract uses sorted JSON keys and literal UTF-8 for structured evidence.
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return sha256(canonical.encode()).hexdigest()


def _object(value, fields, description):
    if not isinstance(value, dict) or not fields <= value.keys():
        raise BandError(f"invalid {description}")
    return value


def _match(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value)


def _command(argv, cwd, timeout, env=None):
    try:
        result = subprocess.run(argv, cwd=cwd, timeout=timeout, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, env=env)
        reply = json.loads(result.stdout)
        if not isinstance(reply, dict):
            raise ValueError("response must be an object")
    except (OSError, subprocess.TimeoutExpired, ValueError) as error:
        raise BandError(f"{Path(argv[0]).name} {argv[1]} did not return verifiable evidence: {error}") from error
    if result.returncode:
        detail = reply.get("detail") or result.stderr.strip() or reply.get("status")
        raise BandError(f"{Path(argv[0]).name} {argv[1]} refused: {detail}")
    return reply


def _check_trials(task, checkout):
    executable = os.environ.get("FLOW_GATE_TASKS", "tasks")
    env = {**os.environ, "TRIAL_ARM_TASKS": executable, "REVIEW_EFFORT_TASKS": executable}
    for command in ("review-effort", "trial-arm"):
        reply = _command([str(_ROOT / "bin" / command), "protect", task], checkout, 45, env)
        if reply.get("protected") is not False:
            raise BandError(f"Band dispatch is disabled while {command} protects {task}")


def _git(checkout, *args):
    try:
        result = subprocess.run(["git", *args], cwd=checkout, check=True, stdin=subprocess.DEVNULL,
                                capture_output=True)
    except (OSError, subprocess.CalledProcessError) as error:
        raise BandError(f"cannot verify the review repository at {checkout}") from error
    return result.stdout


def _repository(checkout):
    git_directory = _git(checkout, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(os.fsdecode(git_directory.rstrip(b"\n"))).resolve(strict=True)


def validate_work(task, request, checkout):
    """Check the common frozen inputs before admitting either review route."""
    work = _object(request.get("work"), {"source", "invocation", "tree", "base", "repository", "packet",
                                         "rubric", "role", "kindRev", "flowRev", "authorityRef", "requiredReads"},
                   "frozen review work")
    if (work["source"] != task or work["tree"] != request["tree"] or not _match(_OID, work["base"])
            or not all(_match(_HASH, work[k]) for k in ("kindRev", "flowRev"))
            or not all(_match(_TOKEN, work[k]) for k in ("invocation", "authorityRef"))
            or not isinstance(work["repository"], str) or not Path(work["repository"]).is_absolute()
            or not isinstance(work["requiredReads"], list) or not work["requiredReads"]
            or any(not isinstance(name, str) for name in work["requiredReads"])):
        raise BandError("review work does not bind the source task and frozen inputs")
    if _repository(work["repository"]) != _repository(checkout):
        raise BandError("pinned review repository differs from the source checkout")
    for name in ("packet", "rubric", "role"):
        pin = _object(work[name], {"path", "sha256"}, f"{name} pin")
        if not _match(_HASH, pin["sha256"]) or not isinstance(pin["path"], str) or not Path(pin["path"]).is_absolute():
            raise BandError(f"invalid {name} pin")
        path = Path(pin["path"])
        try:
            file = path.lstat()
            if not stat.S_ISREG(file.st_mode) or not 0 < file.st_size <= 1024 * 1024:
                raise BandError(f"invalid pinned {name} file")
            if sha256(path.read_bytes()).hexdigest() != pin["sha256"]:
                raise BandError(f"pinned {name} bytes differ from the review work")
        except OSError as error:
            raise BandError(f"cannot read the pinned {name} file: {error.strerror}") from error
    actual = _git(checkout, "diff", "--no-ext-diff", "--no-textconv", "--binary", work["base"], work["tree"], "--")
    if sha256(actual).hexdigest() != request.get("diff_sha256"):
        raise BandError("review request does not pin the current diff against its base")


def validate(task, request, checkout):
    """Check exclusions before touching a Band route, then validate the frozen request."""
    _check_trials(task, checkout)
    if not isinstance(request.get("band_namespace"), str) or re.fullmatch(r"[0-9a-f]{32}", request["band_namespace"]) is None:
        raise BandError("Band dispatch requires a pinned journal namespace")
    validate_work(task, request, checkout)
    work = request["work"]
    authority = _object(request.get("authority"),
                        {"attended", "invocation", "source", "deadlineMs", "launches", "concurrency",
                         "maxChargeMicros", "routes"}, "attended grant")
    if (authority["attended"] is not True or authority["source"] != task
            or authority["invocation"] != work["invocation"] or authority["maxChargeMicros"] != 0
            or any(type(authority[k]) is not int or authority[k] < 1
                   for k in ("deadlineMs", "launches", "concurrency"))
            or not isinstance(authority["routes"], list) or not authority["routes"]
            or any(not _match(_TOKEN, name) for name in authority["routes"])):
        raise BandError("this integration requires a matching attended zero-charge grant")
    participants = request.get("participants")
    if not isinstance(participants, list) or not 1 <= len(participants) <= 2:
        raise BandError("Band dispatch needs one lead and at most one specialist")
    assignment = request.get("assignment")
    if assignment is not None:
        _object(assignment, {"ref", "level"}, "lead assignment")
        if not _match(_TOKEN, assignment["ref"]) or assignment["level"] not in ("medium", "high"):
            raise BandError("invalid lead assignment")
    names = _team(request)
    slots = ["lead"] if len(participants) == 1 else ["testEvidenceSpecialist", "lead"]
    if not isinstance(names, dict) or set(names) != set(slots):
        raise BandError("requested team does not match the pinned participants")
    for participant, slot in zip(participants, slots, strict=True):
        _object(participant, {"route", "slot", "effort"}, "Band participant")
        route = _object(participant["route"], {"name", "harness", "model", "digest", "maxChargeMicros"},
                        "Band participant route")
        if (participant["slot"] != slot or route["name"] != names[slot]
                or route["maxChargeMicros"] != 0 or not _match(_HASH, route["digest"])
                or not _match(_TOKEN, route["harness"]) or not isinstance(route["model"], str)
                or participant["effort"] != (assignment["level"] if slot == "lead" and assignment else "high")):
            raise BandError("Band participant differs from the pinned route or effort")


def _team(request):
    return request.get("team", {"lead": "pi-hyper-readonly"})


def call(checkout, action, *args):
    executable = os.environ.get("FLOW_REVIEW_BAND", "band")
    return _command([executable, "artifact-review", action, *map(str, args)], checkout,
                    900 if action == "submit" else 45)


def submit(slot, checkout):
    request = slot["request"]
    submission = {name: request[name] for name in ("work", "team", "assignment") if name in request}
    binding = _binding(slot)
    submission.update(dispatchKey=slot["key"], expectedNamespace=binding["namespace"],
                      expectedBindingDigest=binding["bindingDigest"])
    with tempfile.TemporaryDirectory(prefix="flows-band-submit-") as directory:
        path = Path(directory) / "request.json"
        path.write_text(json.dumps(submission))
        return call(checkout, "submit", path)


def _binding(slot):
    request = slot["request"]
    work = request["work"]
    assignment = request.get("assignment")
    request_digest = digest({"work": work, "dispatchKey": slot["key"], "team": _team(request),
                             "assignment": assignment})
    grant = {k: v for k, v in request["authority"].items() if k != "attended"}
    grant.update(dispatchKey=slot["key"], workDigest=digest(work), assignment=assignment)
    grant_digest = digest(grant)
    binding_digest = digest({"requestDigest": request_digest, "authorityDigest": grant_digest,
                             "participants": request["participants"]})
    return {"key": slot["key"], "source": slot["task"], "authorityRef": work["authorityRef"],
                "namespace": request["band_namespace"],
                "deadlineMs": grant["deadlineMs"], "authorityDigest": grant_digest, "requestDigest": request_digest,
                "participants": request["participants"], "bindingDigest": binding_digest}



def require_namespace(slot, row):
    if row.get("namespace") != slot["request"]["band_namespace"]:
        raise BandError("Band receipt does not belong to the pinned journal namespace")


def cancel(slot, checkout):
    binding = _binding(slot)
    return call(checkout, "cancel", slot["key"], binding["namespace"], binding["bindingDigest"])


def fence(slot, row):
    """Verify a terminal stop recorded before Band admitted an attempt."""
    require_namespace(slot, row)
    if (row.get("status") != "cancelled-before-admission" or row.get("dispatchKey") != slot["key"]
            or row.get("bindingDigest") != _binding(slot)["bindingDigest"]
            or type(row.get("sequence")) is not int or row["sequence"] < 1):
        raise BandError("Band cancellation does not fence the exact dispatch binding")
    return {field: row[field] for field in ("status", "dispatchKey", "bindingDigest", "namespace", "sequence")}


def admission(slot, row):
    """Confirm the durable journal describes the exact pre-launch binding."""
    expected = _binding(slot)
    if not _match(_TOKEN, row.get("attempt")) or any(row.get(k) != v for k, v in expected.items()):
        raise BandError("Band admission receipt does not match the bound request, grant and participants")
    return {"attempt": row["attempt"], **expected}


def _bytes(value, expected):
    if not _match(_HASH, expected):
        raise BandError("Band did not supply an output digest")
    try:
        raw = base64.b64decode(value, validate=True)
    except (ValueError, TypeError) as error:
        raise BandError("Band did not supply sealed output bytes") from error
    if not raw or len(raw) > 1024 * 1024 or sha256(raw).hexdigest() != expected:
        raise BandError("sealed output bytes differ from Band's digest")
    return raw


def handoff(slot, row, require_permit=True):
    """Read and authenticate the sealed lead bytes and evidence from the local journal."""
    admitted = admission(slot, row)
    children = row.get("children")
    participants = slot["request"]["participants"]
    if not isinstance(children, list) or len(children) != len(participants):
        raise BandError("Band children differ from the admitted team")
    delivered = []
    for child, participant in zip(children, participants, strict=True):
        child = _object(child, {"slot", "route", "effort", "started", "native", "completion"}, "Band child")
        if child["started"] is not True or any(child[k] != participant[k] for k in ("slot", "route", "effort")):
            raise BandError("Band child differs from the admitted participant")
        native = _object(child["native"], {"session", "model", "effort"}, "observed native session")
        completion = _object(child["completion"], {"readPaths", "outputDigest", "specialistDigest", "exit", "usage"},
                             "Band completion")
        if (not _match(_TOKEN, native["session"]) or native["model"] != participant["route"]["model"]
                or native["effort"] != participant["effort"] or not _match(_HASH, completion["outputDigest"])
                or not isinstance(completion["readPaths"], list)
                or not set(slot["request"]["work"]["requiredReads"]).issubset(completion["readPaths"])):
            raise BandError("Band completion lacks the bound native or required-read evidence")
        delivered.append((native, completion))
    native, completion = delivered[-1]
    lead = participants[-1]["route"]["harness"]
    output_digest = completion["outputDigest"]
    sealed = _object(row.get("handoff"), {"native", "harness", "outputDigest", "outputBase64", "specialist"}, "Band handoff")
    if sealed["native"] != native or sealed["harness"] != lead or sealed["outputDigest"] != output_digest:
        raise BandError("Band handoff does not match the lead completion")
    raw = _bytes(sealed["outputBase64"], output_digest)
    specialist = None
    if len(delivered) == 2:
        specialist_native, evidence = delivered[0]
        sealed_specialist = _object(sealed["specialist"], {"digest", "outputBase64"}, "specialist handoff")
        sd = evidence["outputDigest"]
        if (sealed_specialist["digest"] != sd or completion["specialistDigest"] != sd or sd.encode() not in raw):
            raise BandError("lead output does not bind the specialist's sealed evidence")
        _bytes(sealed_specialist["outputBase64"], sd)
        specialist = {"native": specialist_native, "sha256": sd, "usage": evidence["usage"]}
    permit = row.get("permit")
    if require_permit:
        permit = _object(permit, {"namespace", "sequence", "key", "attempt", "bindingDigest", "lead", "outputDigest"},
                         "Band publication permit")
        if (permit["namespace"] != slot["request"]["band_namespace"]
                or type(permit["sequence"]) is not int or permit["sequence"] < 1
                or permit["key"] != slot["key"] or permit["attempt"] != admitted["attempt"]
                or permit["bindingDigest"] != admitted["bindingDigest"] or permit["lead"] != native
                or permit["outputDigest"] != output_digest):
            raise BandError("Band permit does not bind the exact attempt, lead and output")
    return raw, {"attempt": admitted["attempt"], "session": f"{lead}:{native['session']}",
                 "native": native, "permit": permit, "specialist": specialist}
