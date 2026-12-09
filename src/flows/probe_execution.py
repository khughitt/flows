"""Offline checks and canonical encoding for guard-probe execution evidence."""

import hashlib
import json
import math
from pathlib import PurePosixPath

__all__ = ["check_execution", "mapping_digest", "registry_bytes"]

TOLERANCE = 0.002
PREPARATION_STAGES = ("discovery", "enumeration", "fingerprint", "selection", "materialization")
COMPLETED = {
    "baseline": {"passed"},
    "canary": {"loaded", "not_loaded"},
    "mutant": {"killed", "passed", "survived_behavior_change", "equivalent_or_redundant", "invalid_mutant"},
}


def mapping_digest(mapping: dict) -> str:
    encoded = json.dumps(mapping, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hashlib.sha256(encoded).hexdigest()


def registry_bytes(prefix: str, root: str, records: str | None) -> bytes:
    # JSON string literals are also TOML basic strings for these absolute paths.
    quoted = lambda value: json.dumps(value, ensure_ascii=False)
    registry = f"[projects]\n{quoted(prefix)} = {quoted(root)}\n"
    if records is not None:
        registry += f"\n[records]\n{quoted(prefix)} = {quoted(records)}\n"
    return registry.encode()


def _copy_path(path: str) -> bool:
    return path == "$COPY" or path.startswith("$COPY/")


def _normalized_path(path: str) -> bool:
    return path.startswith("/") or (
        _copy_path(path) and ".." not in PurePosixPath(path).parts and str(PurePosixPath(path)) == path)


def _launch_problems(launch: dict, cwd_label: str) -> list[str]:
    env = launch["env"]
    problems = []
    if mapping_digest(env) != launch["env_sha256"]:
        problems.append("launch env_sha256 does not match the launch mapping")
    if not all(_normalized_path(p) for p in env["PATH"].split(":")):
        problems.append("launch PATH must contain absolute or copy-relative entries")
    cwd = "$COPY" if cwd_label == "." else f"$COPY/{cwd_label}"
    if launch["cwd"] != cwd or not _normalized_path(cwd):
        problems.append("launch cwd does not match the requested copy directory")
    resolved = launch["resolution"]
    if "error" not in resolved and (
        launch["argv"][0] != resolved["invocation"]
        or not all(_normalized_path(resolved[k]) for k in ("invocation", "target"))
        or _copy_path(resolved["invocation"]) != (resolved["origin"] == "copy")
    ):
        problems.append("resolved executable disagrees with launch argv or origin")
    return problems


def _timing_problems(phase: dict, previous_end: float, limit: int) -> list[str]:
    start, remaining, duration = (phase[k] for k in ("start_s", "remaining_s", "duration_s"))
    child = phase["child"]
    values = [value for value in (start, remaining, duration) if value is not None]
    if child:
        values.extend((child["start_s"], child["duration_s"]))
    if any(not math.isfinite(v) or round(v, 3) != v for v in values):
        return ["phase timing must use finite millisecond observations"]
    if phase["result"] == "blocked":
        if any(v is not None for v in (start, remaining, child, phase["launch"])) or duration != 0:
            return ["blocked phase carries observations for work that was never entered"]
        return []
    if start is None or remaining is None:
        return ["entered phase is missing start or remaining allowance"]
    if start + TOLERANCE < previous_end or abs(remaining - max(0, limit - start)) > TOLERANCE:
        return ["phase ordering or remaining allowance disagrees with the shared deadline"]
    if child and (
        child["start_s"] + TOLERANCE < start or child["start_s"] > limit + TOLERANCE
        or child["start_s"] + child["duration_s"] > start + duration + TOLERANCE
    ):
        return ["child timing is outside the phase or deadline"]
    return []


def _phase_problems(phase: dict, cwd_label: str) -> list[str]:
    kind, stage, result = (phase[k] for k in ("kind", "stage", "result"))
    launch, child, blocker = (phase[k] for k in ("launch", "child", "blocker"))
    if result == "blocked":
        return [] if stage == "blocked" and blocker is not None else ["blocked phase needs a blocker"]
    if blocker is not None:
        return ["entered phase cannot have a blocker"]
    if kind == "preparation":
        if launch or child or not (
            (stage, result) == ("complete", "ready")
            or (stage in PREPARATION_STAGES and result in {"infra_error", "timeout"})
        ):
            return ["invalid preparation observation"]
        return []
    problems = _launch_problems(launch, cwd_label) if launch else []
    resolved = bool(launch and "invocation" in launch["resolution"])
    if child and not resolved:
        problems.append("child requires an observed executable resolution")
    if result in COMPLETED[kind]:
        if stage != "complete" or child is None:
            problems.append("completed result requires a launched child")
        elif result in {"passed", "not_loaded", "survived_behavior_change"} and child["exit_code"] != 0:
            problems.append(f"{result} requires exit 0")
        elif result in {"loaded", "killed"} and child["exit_code"] == 0:
            problems.append(f"{result} requires nonzero exit")
    elif result in {"infra_error", "timeout"}:
        if stage not in {"setup", "resolution", "child", "verification", "complete"}:
            problems.append("invalid check stop stage")
        if (stage in {"setup", "resolution"} and child) or (stage in {"verification", "complete"} and not child):
            problems.append("child observation disagrees with the check stop stage")
        if stage == "resolution" and resolved and result != "timeout":
            problems.append("resolution failure carries an executable")
        if stage == "complete" and (result != "infra_error" or (child and child["exit_code"] == 0)):
            problems.append("completed infrastructure failure requires nonzero child exit")
    else:
        problems.append(f"invalid {kind} result {result}")
    return problems


def _result_link(phase: dict, row: dict) -> bool:
    result = row["result"]
    if phase["result"] != result and not (
        result in {"equivalent_or_redundant", "invalid_mutant"} and phase["result"] in COMPLETED["mutant"]
    ):
        return False
    child = phase["child"]
    expected_exit = 124 if result == "timeout" else child["exit_code"] if child else 127
    duration = child["duration_s"] if child else 0
    return row["exit_code"] == expected_exit and abs(row["elapsed_s"] - duration) <= TOLERANCE


def _schedule_problems(doc: dict, execution: dict) -> list[str]:
    phases = execution["phases"]
    prep = phases[0]
    prep_timeout = doc.get("preparation_timeout")
    if prep["kind"] != "preparation" or prep["subject"] is not None or prep["start_s"] != 0:
        return ["first phase must be preparation starting at the budget origin"]
    verified = execution["verified_tree"]
    if verified not in (None, doc["head_tree"]) or (
        (not prep_timeout or prep_timeout == "selection") and verified is None
    ) or (prep_timeout in {"discovery", "enumeration", "fingerprint"} and verified is not None):
        return ["verified_tree disagrees with the covered tree or the last preparation milestone"]
    if prep_timeout and (prep["result"], prep["stage"]) != ("timeout", prep_timeout):
        return ["preparation timeout disagrees with its phase"]
    if not doc["chosen"]:
        if len(phases) != 1 or doc["canaries"]:
            return ["a probe without selection must have only its preparation observation"]
        if not prep_timeout and prep["result"] != "ready":
            return ["empty selection requires completed preparation"]
        return []

    if len(phases) < 2 or (phases[1]["kind"], phases[1]["subject"]) != ("baseline", None):
        return ["a selected probe requires its baseline phase"]
    baseline = phases[1]
    canary_rows = doc["canaries"]
    outcomes = doc["outcomes"]
    if (len(set(doc["chosen"])) != len(doc["chosen"]) or
            any(not o["id"].startswith(o["location"] + ":") for o in outcomes)):
        return ["mutant IDs must be unique and agree with their selected locations"]
    expected = ([("canary", c["file"]) for c in canary_rows]
                + [("mutant", o["id"]) for o in outcomes])
    if [(p["kind"], p["subject"]) for p in phases[2:]] != expected:
        return ["phase order or identity disagrees with canaries and selected outcomes"]
    files = list(dict.fromkeys(o["location"].rsplit(":", 1)[0] for o in outcomes))
    if [c["file"] for c in canary_rows] != files[:len(canary_rows)]:
        return ["canary phases must follow selected file order"]

    problems = []
    if prep["result"] != "ready" and (baseline["result"], baseline["blocker"]) != ("blocked", "preparation"):
        problems.append("failed preparation must block the baseline")
    if prep["result"] == "ready" and baseline["blocker"] not in (None, "deadline"):
        problems.append("prepared probe has an invalid baseline blocker")
    if baseline["result"] != "passed" and canary_rows:
        problems.append("a canary requires a passing baseline")
    for phase, row in zip(phases[2:], canary_rows):
        if not _result_link(phase, row):
            problems.append(f"canary observation disagrees with {row['file']}")
    canaries = {c["file"]: c["result"] for c in canary_rows}
    for phase, row in zip(phases[2 + len(canary_rows):], outcomes):
        canary = canaries.get(row["location"].rsplit(":", 1)[0])
        if prep["result"] != "ready":
            blocker = "preparation"
            result = prep["result"]
        elif baseline["result"] != "passed":
            blocker = "baseline"
            result = "timeout" if baseline["result"] in {"timeout", "blocked"} else "infra_error"
        elif canary is None:
            blocker, result = "deadline", "timeout"
        elif canary != "loaded":
            blocker, result = "canary", "timeout" if canary == "timeout" else "infra_error"
        elif phase["result"] == "blocked":
            blocker, result = "deadline", "timeout"
        else:
            if not _result_link(phase, row):
                problems.append(f"mutant observation disagrees with {row['id']}")
            continue
        if (phase["result"], phase["blocker"], row["result"]) != ("blocked", blocker, result):
            problems.append(f"mutant {row['id']} must be blocked by {blocker}")
    if doc["status"] != ("incomplete" if any(o["result"] in {"timeout", "infra_error"} for o in outcomes)
                         else "complete"):
        problems.append("status disagrees with execution outcomes")
    return problems


def check_execution(doc: dict) -> list[str]:
    """Check evidence relationships without consulting Git, the filesystem or the environment."""
    execution = doc["execution"]
    problems = _schedule_problems(doc, execution)
    registration = execution["registration"]
    if registration:
        prefix, root, records = (registration[k] for k in ("prefix", "root", "records"))
        if any(str(PurePosixPath(p)) != p or ".." in PurePosixPath(p).parts
               for p in (root, records) if p is not None):
            problems.append("registration paths must be normalized")
        if hashlib.sha256(registry_bytes(prefix, root, records)).hexdigest() != registration["registry_sha256"]:
            problems.append("registration digest disagrees with routing paths")
    previous_end = 0.0
    for phase in execution["phases"]:
        label = f"{phase['kind']} {phase['subject'] or ''}".strip()
        problems.extend(f"{label}: {p}" for p in (
            _phase_problems(phase, doc["environment"]["cwd"])
            + _timing_problems(phase, previous_end, doc["budget"]["max_seconds"])))
        if phase["start_s"] is not None:
            previous_end = phase["start_s"] + phase["duration_s"]
    return problems
