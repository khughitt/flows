"""Source acceptance through the real Band journal on scripted local routes."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import socket
import subprocess

import pytest

from review_fixtures import VERIFIED, attached, executable, pinned_work, record, review_notes, session, submission, write_input

_BAND_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "band_review.ts"
_BUN = shutil.which("bun")
_BAND = os.environ.get("FLOW_REVIEW_TEST_BAND")
pytestmark = pytest.mark.skipif(not (_BAND and _BUN), reason="set FLOW_REVIEW_TEST_BAND to the pinned Band checkout and install Bun")


def digest(data):
    return sha256(data).hexdigest()


@pytest.fixture
def attended(scratch, project):
    checkout, task = project["checkout"], project["task"]
    scratch.tasks(checkout, "start", task)
    scratch.tasks(checkout, "note", task, "gate: implementing .worktrees/fixture")
    scratch.project("tack")
    scratch.project("obs")
    frozen = pinned_work(scratch, checkout, task)
    tree = frozen["tree"]
    root = scratch.root / "band"
    root.mkdir()
    (root / "clock").write_text("1760000000000")
    policy = scratch.root / "dispatch-policy.json"
    policy.write_text(json.dumps({task: {"host": socket.gethostname(), "occurrence": "impl-1",
                                         "admit": True, "band": True}}))
    runtime = executable(scratch.root / "band-fixture", f'#!/bin/sh\nexec "{_BUN}" "{_BAND_FIXTURE}" "$@"\n')
    env = {**scratch.reviewer(), "FLOW_REVIEW_DISPATCH_POLICY": str(policy), "FLOW_REVIEW_BAND": str(runtime),
           "FIXTURE_BAND_CHECKOUT": _BAND, "FIXTURE_BAND_HOME": str(root), "GIT_CONFIG_GLOBAL": os.devnull}
    result = scratch.review(checkout, "dispatch", "inspect", task, env=env)
    assert result.returncode == 0, result.stderr
    result = subprocess.run([runtime, "init"], cwd=checkout, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    designation = json.loads(policy.read_bytes())
    designation[task]["band_namespace"] = (root / "namespace").read_text()
    policy.write_text(json.dumps(designation))
    (root / "review.json").write_text(json.dumps(submission(task, "impl", {"tree": tree},
                                                           verdict="accept", findings=[],
                                                           regime={"stages": {"flows": "pre-release", "band": "experimental"},
                                                                   "process": "planned", "rubric": "early-1"})))
    return root, checkout, task, frozen, env


def route(slot, name, harness):
    return {"slot": slot, "route": {"name": name, "harness": harness, "model": name,
                                    "digest": digest(name.encode()), "maxChargeMicros": 0}, "effort": "high"}


def make_request(scratch, attended, team=None, assignment=None):
    root, _, task, frozen, _ = attended
    work = frozen["work"]
    lead = "pi-hyper-readonly" if team is None else team["lead"]
    participants = [route("lead", lead, "pi" if lead.startswith("pi") else "claude-code")]
    if assignment:
        participants[0]["effort"] = assignment["level"]
    if team and team.get("testEvidenceSpecialist"):
        participants.insert(0, route("testEvidenceSpecialist", "pi-hyper-readonly", "pi"))
    authority = {"attended": True, "invocation": work["invocation"], "source": task,
                 "deadlineMs": 1760000010000, "launches": 2, "concurrency": 1, "maxChargeMicros": 0,
                 "routes": ["pi-hyper-readonly", "claude-sonnet-included"]}
    request = {"occurrence": "impl-1", "selector": "band", **frozen,
               "band_namespace": (root / "namespace").read_text(),
               "participants": participants, "authority": authority}
    if team is not None:
        request["team"] = team
    if assignment is not None:
        request["assignment"] = assignment
        request["authority"]["assignment"] = assignment
    return save_request(scratch, root, request)


def save_request(scratch, root, request):
    path = write_input(scratch, request, "attended.json")
    (root / "draft.json").write_bytes(path.read_bytes())
    return path


def band_command(attended, *args):
    _, checkout, _, _, env = attended
    result = subprocess.run([env["FLOW_REVIEW_BAND"], "artifact-review", *map(str, args)],
                            cwd=checkout, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr or result.stdout
    return json.loads(result.stdout)


def stage_attempt(scratch, attended, path):
    _, checkout, task, frozen, env = attended
    opening = scratch.review(checkout, "dispatch", "open", task, path, env=env)
    assert opening.returncode == 0, opening.stderr
    key = json.loads(opening.stdout)["key"]
    request = json.loads(path.read_bytes())
    submission = {name: request[name] for name in ("team", "assignment") if name in request}
    work = frozen["work"]
    def canonical(document):
        return digest(json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode())

    request_digest = canonical({"work": work, "dispatchKey": key, "team": request.get("team", {"lead": "pi-hyper-readonly"}),
                                "assignment": request.get("assignment")})
    grant = {name: value for name, value in request["authority"].items() if name != "attended"}
    authority_digest = canonical({**grant, "dispatchKey": key, "workDigest": canonical(work),
                                  "assignment": request.get("assignment")})
    binding = canonical({"requestDigest": request_digest, "authorityDigest": authority_digest,
                         "participants": request["participants"]})
    band_request = write_input(scratch, {"work": work, "dispatchKey": key, **submission,
                                         "expectedNamespace": request["band_namespace"],
                                         "expectedBindingDigest": binding}, "band.json")
    return key, band_command(attended, "submit", band_request)


@pytest.mark.parametrize("team,harness,count", [
    (None, "pi", 1),
    ({"lead": "claude-sonnet-included"}, "claude-code", 1),
    ({"lead": "claude-sonnet-included", "testEvidenceSpecialist": "pi-hyper-readonly"}, "claude-code", 2),
])
def test_route_alternatives_use_one_source_round(scratch, attended, team, harness, count):
    root, checkout, task, _, env = attended
    lead = "pi-hyper-readonly" if team is None else team["lead"]
    assignment = {"ref": "test-assignment", "level": "medium"} if count == 2 else None
    path = make_request(scratch, attended, team, assignment)
    first = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert first.returncode == 0, first.stderr
    result = json.loads(first.stdout)
    assert result["outcome"] == "published"
    repeated = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert repeated.returncode == 0 and json.loads(repeated.stdout) == result, repeated.stderr
    launches = (root / "launches").read_text().splitlines()
    assert len(launches) == count and launches[-1].startswith(f"lead {lead} ")
    assert (root / "wrapper").read_text().splitlines() == ["3"] * count
    if count == 2:
        assert launches == ["testEvidenceSpecialist pi-hyper-readonly high", "lead claude-sonnet-included medium"]
        assert result["specialist"]["sha256"] == digest(b"Check report")
    show = scratch.show(checkout, task)
    assert len(review_notes(show, "impl")) == 1
    assert sum(n["text"].startswith("review regime: impl ") for n in show["task"]["notes"]) == 1
    record = json.loads(attached(show, "review-impl-1.json"))
    assert record["reviewer"]["label"] == harness
    assert record["reviewer"]["session"] == f"{harness}:fixture-lead"
    assert record["recorded"]["recorder"]["session"].startswith("codex:")
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture", env=env)
    assert gate.returncode == 0, gate.stderr


@pytest.mark.parametrize("stop,permit_first", [(stop, permit_first)
    for stop in ("cancel", "deadline", "revoked") for permit_first in (False, True)])
def test_stops_arbitrate_the_exact_permitted_digest(scratch, attended, stop, permit_first):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    key, sealed = stage_attempt(scratch, attended, path)
    digest = sealed["handoff"]["outputDigest"]
    permit_args = ("permit", key, sealed["attempt"], digest)
    if permit_first:
        permit = band_command(attended, *permit_args)
    if stop == "cancel":
        # Cancellation through the source calls the same trusted journal path.
        result = scratch.review(checkout, "dispatch", "cancel", task, key, env=env)
    else:
        if stop == "deadline":
            (root / "clock").write_text("1760000010001")
        else:
            (root / "revoked").touch()
        if permit_first:
            assert band_command(attended, *permit_args) == permit
        result = scratch.review(checkout, "dispatch", "inspect", task, "--resume", env=env)
        if not permit_first:
            assert result.returncode == 1 and "stopped before a permit" in result.stderr
            result = scratch.review(checkout, "dispatch", "inspect", task, "--resume", env=env)
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["outcome"] == ("published" if permit_first else "stopped")
    if permit_first:
        assert receipt["permit"] == permit
        assert receipt["input_sha256"] == digest
    assert len(review_notes(scratch.show(checkout, task), "impl")) == permit_first
    row = band_command(attended, "inspect", key)
    assert row["executionHeld"] is False and row["reviewHeld"] is False
    assert len((root / "launches").read_text().splitlines()) == 1


def test_committed_result_survives_controller_death_before_ack(scratch, attended):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    key, sealed = stage_attempt(scratch, attended, path)
    tasks = executable(scratch.root / "lost-result-ack", f"""#!{sys.executable}
import os, signal, subprocess, sys
real = {scratch.executable!r}
args = sys.argv[1:]
env = {{name: os.environ[name] for name in {tuple(scratch.env)!r}}}
if args[:1] != ["attach"] or not any(arg.endswith("dispatch-result-1.json") for arg in args):
    os.execve(real, [real, *args], env)
result = subprocess.run([real, *args], env=env, capture_output=True)
if result.returncode == 0:
    os.kill(os.getppid(), signal.SIGKILL)
sys.exit(result.returncode)
""")
    lost = scratch.review(checkout, "dispatch", "inspect", task, "--resume",
                          env={**env, "FLOW_GATE_TASKS": str(tasks)})
    assert lost.returncode == -signal.SIGKILL
    show = scratch.show(checkout, task)
    receipt = attached(show, "dispatch-result-1.json")
    assert json.loads(receipt)["input_sha256"] == sealed["handoff"]["outputDigest"]
    assert band_command(attended, "inspect", key)["status"] == "publishing"
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture", env=env)
    assert gate.returncode == 1 and "outstanding dispatch" in gate.stderr
    (checkout / "changed.txt").write_text("new tree")
    policy = Path(env["FLOW_REVIEW_DISPATCH_POLICY"])
    pin = json.loads(policy.read_bytes())
    pin[task].update(admit=False, band=False)
    policy.write_text(json.dumps(pin))
    recovered = scratch.review(checkout, "dispatch", "inspect", task, "--resume", env=env)
    assert recovered.returncode == 0, recovered.stderr
    assert json.loads(recovered.stdout) == json.loads(receipt)
    assert band_command(attended, "inspect", key)["status"] == "published"
    assert len(review_notes(scratch.show(checkout, task), "impl")) == 1
    assert len((root / "launches").read_text().splitlines()) == 1


@pytest.mark.parametrize("failure", ["malformed", "stale"])
def test_exact_permitted_output_is_fenced_on_source_refusal(scratch, attended, failure):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    if failure == "malformed":
        (root / "review.json").write_text('{"bad": true}')
    key, row = stage_attempt(scratch, attended, path)
    if failure == "stale":
        (checkout / "changed.txt").write_text("new tree")
    result = scratch.review(checkout, "dispatch", "inspect", task, "--resume", env=env)
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["outcome"] == "refused"
    assert receipt["input_sha256"] == row["handoff"]["outputDigest"]
    assert band_command(attended, "inspect", key)["status"] == "refused"
    assert not review_notes(scratch.show(checkout, task), "impl")


def test_drain_restarts_without_relaunching(scratch, attended):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    (root / "hold-drain").touch()
    result = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert result.returncode == 1
    show = scratch.show(checkout, task)
    key = json.loads(attached(show, "dispatch-slot-1.json"))["key"]
    assert band_command(attended, "inspect", key)["status"] == "draining"
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture", env=env)
    assert gate.returncode == 1 and "outstanding dispatch" in gate.stderr
    (root / "hold-drain").unlink()
    result = scratch.review(checkout, "dispatch", "inspect", task, "--resume", env=env)
    assert result.returncode == 0 and json.loads(result.stdout)["outcome"] == "stopped", result.stderr
    assert len((root / "launches").read_text().splitlines()) == 1


def test_raw_writer_after_open_persists_incident_even_after_drain(scratch, project, attended):
    root, checkout, task, _, env = attended
    record(scratch, project, "impl", env=scratch.reviewer(session(1)), verdict="accept", findings=[])
    (root / "raw-mutation").write_text("review: impl round 2 — verdict: accept; findings: none; reviewer: pi")
    path = make_request(scratch, attended)
    key, row = stage_attempt(scratch, attended, path)
    assert row["status"] == "sealed"
    result = scratch.review(checkout, "dispatch", "inspect", task, "--resume", env=env)
    assert result.returncode == 1 and "changed impl history" in result.stderr
    stop = scratch.review(checkout, "dispatch", "cancel", task, key, env=env)
    assert stop.returncode == 1 and "changed impl history" in stop.stderr
    assert band_command(attended, "inspect", key)["executionHeld"] is False
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture", env=env)
    assert gate.returncode == 1 and "changed impl history" in gate.stderr
    show = scratch.show(checkout, task)
    assert json.loads(attached(show, "dispatch-incident-1.json"))["key"] == key
    names = {item["name"] for item in show["files"]}
    assert "review-impl-1.json" in names and "review-impl-2.json" not in names
    assert len(review_notes(show, "impl")) == 2


@pytest.mark.parametrize("failure", ["disabled", "denied route", "missing packet", "background",
                                     "expired grant", "launch limit", "missing reads"])
def test_denied_or_incomplete_admissions_leave_no_review_round(scratch, attended, failure):
    root, checkout, task, _, env = attended
    team = {"lead": "claude-sonnet-included", "testEvidenceSpecialist": "pi-hyper-readonly"}
    path = make_request(scratch, attended, team)
    request = json.loads(path.read_bytes())
    if failure == "disabled":
        policy = Path(env["FLOW_REVIEW_DISPATCH_POLICY"])
        pins = json.loads(policy.read_bytes())
        del pins[task]["band"]
        policy.write_text(json.dumps(pins))
    elif failure == "denied route":
        request["authority"]["routes"] = ["pi-hyper-readonly"]
    elif failure == "missing packet":
        Path(request["work"]["packet"]["path"]).unlink()
    elif failure == "background":
        request["authority"]["attended"] = False
    elif failure == "expired grant":
        request["authority"]["deadlineMs"] = 1760000000000
    elif failure == "launch limit":
        request["authority"]["launches"] = 1
    else:
        (root / "omit-reads").touch()
    path = save_request(scratch, root, request)
    result = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert result.returncode == 1, (result.stdout, result.stderr)
    if failure == "missing reads":
        assert len((root / "launches").read_text().splitlines()) == 1
    else:
        assert not (root / "launches").exists()
    assert not review_notes(scratch.show(checkout, task), "impl")


def test_non_designated_host_cannot_mutate_visible_band_attempt(scratch, attended):
    _, checkout, task, _, env = attended
    key, row = stage_attempt(scratch, attended, make_request(scratch, attended))
    assert row["status"] == "sealed"
    policy = Path(env["FLOW_REVIEW_DISPATCH_POLICY"])
    designation = json.loads(policy.read_bytes())
    designation[task]["host"] = "some-other-host"
    policy.write_text(json.dumps(designation))
    for command in (("inspect", task, "--resume"), ("cancel", task, key)):
        result = scratch.review(checkout, "dispatch", *command, env=env)
        assert result.returncode == 1 and "designated host" in result.stderr
        row = band_command(attended, "inspect", key)
        assert row["status"] == "sealed" and row["permit"] is None and row["stop"] is None


def test_wrong_artifact_kind_fences_permitted_output(scratch, project, attended):
    root, checkout, task, _, env = attended
    spec = project["spec"]
    plan = submission(task, "plan", {"path": str(spec), "sha256": digest(spec.read_bytes())},
                      verdict="accept", findings=[])
    (root / "review.json").write_text(json.dumps(plan))
    key, _ = stage_attempt(scratch, attended, make_request(scratch, attended))
    result = scratch.review(checkout, "dispatch", "inspect", task, "--resume", env=env)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["outcome"] == "refused"
    assert band_command(attended, "inspect", key)["status"] == "refused"
    assert not review_notes(scratch.show(checkout, task))


def test_wrong_repository_refuses_before_submission(scratch, attended):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    request = json.loads(path.read_bytes())
    elsewhere = scratch.repository("different-repository")
    scratch.commit(elsewhere)
    request["work"]["repository"] = str(elsewhere)
    path = save_request(scratch, root, request)
    result = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert result.returncode == 1 and "repository" in result.stderr
    assert not (root / "launches").exists()


def test_native_control_binds_same_packet_role_and_rubric(scratch, attended):
    root, checkout, task, frozen, env = attended
    request = make_request(scratch, attended)
    native = {"occurrence": "impl-1", "selector": "native", **frozen, "session": f"codex:{env['CODEX_THREAD_ID']}"}
    nfile = write_input(scratch, native, "native-control.json")
    opened = scratch.review(checkout, "dispatch", "open", task, nfile, env=env)
    assert opened.returncode == 0, opened.stderr
    slot = json.loads(opened.stdout)
    band = json.loads(request.read_bytes())
    assert slot["request"]["work"] == band["work"]
    result = scratch.review(checkout, "record", task, root / "review.json", "--dispatch-key", slot["key"], env=env)
    assert result.returncode == 0, result.stderr
    show = scratch.show(checkout, task)
    record = json.loads(attached(show, "review-impl-1.json"))
    assert record["reviewer"]["label"] == "codex/gpt-6.2-astra@xhigh"
    assert not (root / "launches").exists()
    gate = scratch.gate(checkout, "verdict", "note", task, "--checks", "fixture", env=env)
    assert gate.returncode == 0, gate.stderr


@pytest.mark.parametrize("effort", ["medium", "high"])
def test_protected_band_swap_leaves_native_control_available(scratch, attended, binding_environment, monkeypatch, effort):
    from flows import cli
    from flows.review import band

    root, checkout, task, frozen, env = attended
    path = make_request(scratch, attended, {"lead": "claude-sonnet-included"})
    commands = []

    def protection_answer(argv, cwd, timeout, env=None):
        commands.append(Path(argv[0]).name)
        return {"protected": True}

    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(checkout)
    monkeypatch.setattr(band, "_command", protection_answer)
    assert cli.main(["dispatch", "run", task, str(path)]) == 1
    assert commands == ["review-effort"]
    assert not (root / "launches").exists()

    observed = {**VERIFIED, "agent": f"codex/gpt-6.1-sol@{effort}", "model": "gpt-6.1-sol", "effort": effort}
    native_env = {**env, **scratch.reviewer(answer=observed)}
    request = {"occurrence": "impl-1", "selector": "native", **frozen,
               "session": f"codex:{native_env['CODEX_THREAD_ID']}"}
    nfile = write_input(scratch, request, "protected-native.json")
    opened = scratch.review(checkout, "dispatch", "open", task, nfile, env=native_env)
    assert opened.returncode == 0, opened.stderr
    key = json.loads(opened.stdout)["key"]
    result = scratch.review(checkout, "record", task, root / "review.json", "--dispatch-key", key, env=native_env)
    assert result.returncode == 0, result.stderr
    review = json.loads(attached(scratch.show(checkout, task), "review-impl-1.json"))
    assert review["reviewer"]["label"] == f"codex/gpt-6.1-sol@{effort}"


def test_cancel_absent_band_key_before_late_submission(scratch, attended):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    opened = scratch.review(checkout, "dispatch", "open", task, path, env=env)
    assert opened.returncode == 0, opened.stderr
    key = json.loads(opened.stdout)["key"]
    assert band_command(attended, "inspect", key)["status"] == "absent"
    cancelled = scratch.review(checkout, "dispatch", "cancel", task, key, env=env)
    assert cancelled.returncode == 0, cancelled.stderr
    fence = json.loads(cancelled.stdout)["fence"]
    assert fence["status"] == "cancelled-before-admission" and band_command(attended, "inspect", key) == fence
    policy = Path(env["FLOW_REVIEW_DISPATCH_POLICY"])
    designation = json.loads(policy.read_bytes())
    designation[task].update(admit=False, band=False)
    policy.write_text(json.dumps(designation))
    _, late = stage_attempt(scratch, attended, path)
    assert late == fence
    resumed = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert resumed.returncode == 0 and json.loads(resumed.stdout) == json.loads(cancelled.stdout), resumed.stderr
    assert not (root / "launches").exists()


def test_request_cannot_override_the_designated_band_namespace(scratch, attended):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    correct = json.loads(path.read_bytes())
    path = save_request(scratch, root, {**correct, "band_namespace": "a" * 32})
    refused = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert refused.returncode == 1 and "journal namespace" in refused.stderr
    snap = scratch.show(checkout, task)
    assert "dispatch-slot-1.json" not in {item["name"] for item in snap.get("files", [])}
    assert not (root / "launches").exists()
    path = save_request(scratch, root, correct)
    recovered = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert recovered.returncode == 0 and json.loads(recovered.stdout)["outcome"] == "published", recovered.stderr


def test_duplicate_lead_session_settles_as_final_source_refusal(scratch, attended):
    root, checkout, task, _, env = attended
    path = make_request(scratch, attended)
    published = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert published.returncode == 0 and json.loads(published.stdout)["outcome"] == "published", published.stderr
    path = make_request(scratch, attended)
    request = json.loads(path.read_bytes())
    request["occurrence"] = "impl-2"
    path = save_request(scratch, root, request)
    policy = Path(env["FLOW_REVIEW_DISPATCH_POLICY"])
    pin = json.loads(policy.read_bytes())
    pin[task]["occurrence"] = "impl-2"
    policy.write_text(json.dumps(pin))
    (root / "authority.json").unlink()
    output = root / "review.json"
    updated = json.loads(output.read_bytes())
    updated["summary"] += "\nSecond report on the same tree."
    output.write_text(json.dumps(updated))
    result = scratch.review(checkout, "dispatch", "run", task, path, env=env)
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert receipt["outcome"] == "refused"
    journal = band_command(attended, "inspect", receipt["key"])
    assert journal["status"] == "refused" and journal["reviewHeld"] is False
    assert len(review_notes(scratch.show(checkout, task), "impl")) == 1
