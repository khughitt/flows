"""Observe who runs the recorder and decide what the projection may credit to the reviewer."""

import json
import os
import re
import subprocess

__all__ = ["IdentityError", "credit", "label", "observe_identity"]

RESOLVE_SECONDS = 2
SESSION = re.compile(r"[a-z][a-z0-9-]*:\S+")
HARNESS_ENV = {"codex": "CODEX_THREAD_ID", "agy": "ANTIGRAVITY_CONVERSATION_ID",
               "claude-code": "CLAUDE_CODE_SESSION_ID"}
SESSION_WIDE = "session-wide: may be the parent's model"


class IdentityError(ValueError):
    """A fallback names a reviewer session that the recorder cannot store."""


class _Unresolved(Exception):
    """relay gave no answer within the bound."""


def _resolve(harness):
    """relay's answer for this call; _Unresolved when it gives none within the bound."""
    executable = os.environ.get("FLOW_GATE_RELAY", "relay")
    try:
        result = subprocess.run([executable, "model", "--harness", harness, "--json"],
                                capture_output=True, text=True, timeout=RESOLVE_SECONDS,
                                stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise _Unresolved(f"relay model timed out after {RESOLVE_SECONDS} s")
    except OSError as error:
        raise _Unresolved(f"relay model could not run ({executable}): {error.strerror}")
    if result.returncode:
        try:
            detail = json.loads(result.stderr)["error"]["detail"]
        except (ValueError, KeyError, TypeError):
            detail = result.stderr.strip() or result.stdout.strip()
        raise _Unresolved(f"relay model failed (exit {result.returncode}): {detail}")
    try:
        answer = json.loads(result.stdout)
        if not isinstance(answer, dict) or not isinstance(answer["verified"], bool):
            raise TypeError("verified is not a boolean")
    except (ValueError, KeyError, TypeError) as error:
        raise _Unresolved(f"relay model gave an unreadable answer: {error}")
    return answer


def _resolved(harness, session):
    """The recorder for a harness that relay resolves per call (Codex, agy)."""
    recorder = {"harness": harness, "session": session, "source": f"relay model --harness {harness}"}
    try:
        answer = _resolve(harness)
    except _Unresolved as failure:
        return {**recorder, "binding": "none", "reason": str(failure)}, {}
    stamp = answer.get("agent")
    if not answer["verified"]:
        return {**recorder, "binding": "none", "reason": f"model unverified: {answer.get('reason')}"}, answer
    if answer.get("harness") != harness or not isinstance(stamp, str) or not stamp.startswith(f"{harness}/"):
        return {**recorder, "binding": "none",
                "reason": f"relay verified {stamp!r}, which is not a {harness} stamp"}, answer
    recorder.update(stamp=stamp, model=answer["model"])
    if answer.get("effort"):
        recorder["effort"] = answer["effort"]
    recorder["binding"] = "call"
    if answer.get("effortReason"):
        recorder["reason"] = "effort not recorded"
    return recorder, answer


def _claude(session_id):
    recorder = {"harness": "claude-code", "session": f"claude-code:{session_id}"}
    stamp, model = os.environ.get("TASKS_AGENT"), os.environ.get("TASKS_MODEL")
    if stamp:
        recorder["stamp"] = stamp
    if model:
        recorder["model"] = model
    recorder["source"] = "TASKS_AGENT"
    recorder["binding"] = "session" if stamp else "none"
    recorder["reason"] = SESSION_WIDE
    return recorder


def observe_identity() -> dict:
    """The recorder as observed, never as claimed (design: Identity). A harness started from
    another's shell inherits its session variable; with several set, the recorder is the
    harness relay names for this process, and none when relay names none of them."""
    harnesses = [name for name, variable in HARNESS_ENV.items() if os.environ.get(variable)]
    if not harnesses:
        return {"harness": "none", "source": "none", "binding": "none",
                "reason": "no harness session in the environment"}
    if harnesses == ["claude-code"]:
        return _claude(os.environ[HARNESS_ENV["claude-code"]])
    if len(harnesses) == 1:
        harness = harnesses[0]
        return _resolved(harness, f"{harness}:{os.environ[HARNESS_ENV[harness]]}")[0]
    unnamed = []
    for harness in harnesses:
        if harness == "claude-code":
            continue
        recorder, answer = _resolved(harness, f"{harness}:{os.environ[HARNESS_ENV[harness]]}")
        nearest = harness if recorder["binding"] == "call" else (answer.get("source") or {}).get("nearest")
        if nearest == harness:
            return recorder
        if nearest == "claude-code" and "claude-code" in harnesses:
            return _claude(os.environ[HARNESS_ENV["claude-code"]])
        unnamed.append(f"{harness}: {recorder['reason']}" + (f", nearest {nearest}" if nearest else ""))
    variables = ", ".join(HARNESS_ENV[name] for name in harnesses)
    return {"harness": "none", "source": "none", "binding": "none",
            "reason": f"several harness sessions in the environment ({variables}) and relay named none "
                      f"of them as this process's harness ({'; '.join(unnamed)})"}


def label(recorder: dict) -> str:
    """What a recorder may be credited as: its stamp only when relay bound it to this call."""
    return recorder["stamp"] if recorder["binding"] == "call" else recorder["harness"]


def credit(recorder: dict, fallback_for: str | None) -> tuple[str, dict]:
    """(mode, reviewer): a stamp is credited only when it is bound to this call."""
    if fallback_for is None:
        reviewer = {"harness": recorder["harness"]}
        if "session" in recorder:
            reviewer["session"] = recorder["session"]
        reviewer["label"] = label(recorder)
        return "self", reviewer
    if not SESSION.fullmatch(fallback_for):
        raise IdentityError(f"--fallback-for {fallback_for!r} is not <harness>:<session>")
    harness = fallback_for.split(":", 1)[0]
    by = recorder.get("stamp") or recorder["harness"]
    if by == "none":
        by = "an unidentified recorder"
    return "fallback", {
        "harness": harness, "session": fallback_for, "label": harness,
        "limit": f"recorded by {by} on the reviewer's behalf; reviewer model not observed",
    }
