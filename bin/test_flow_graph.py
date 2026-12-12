import copy
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


import pytest

from flows import gate_state
from flows.flow_format import check, directory, manifest, step_records

pytestmark = pytest.mark.usefixtures("isolated_process_env")

SCRIPT = Path(__file__).with_name("flow-graph")
loader = importlib.machinery.SourceFileLoader("flow_graph", str(SCRIPT))
spec = importlib.util.spec_from_loader("flow_graph", loader)
fg = importlib.util.module_from_spec(spec)
sys.modules["flow_graph"] = fg
loader.exec_module(fg)
ROOT = Path(__file__).resolve().parents[1]
TASK_FLOW = ROOT / "skills" / "flow"


@pytest.fixture
def graph():
    return manifest.read(TASK_FLOW)


@pytest.fixture
def task_flow(tmp_path):
    """A private copy of the installed task skill for checks and retro writes."""
    return shutil.copytree(TASK_FLOW, tmp_path / "skills" / "flow")


def write_manifest(flow_dir, graph):
    (flow_dir / "flow.json").write_text(json.dumps(graph, ensure_ascii=False))


def test_committed_graph_checks_clean(isolated_process_env):
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "check", "--flow", "skills/flow"],
        cwd=ROOT, env=isolated_process_env, text=True, capture_output=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_graph_md_equals_render(graph):
    assert (ROOT / "flow" / "graph.md").read_text() == fg.render(graph)


def edge(g, frm, to):
    return next(e for e in g["edges"] if e["from"] == frm and e["to"] == to)


def mutate_human_judge_to_model(g):
    edge(g, "scoped", "designed")["judge"] = "model"


def mutate_remove_a_path_edge(g):
    g["edges"].remove(edge(g, "scoped", "implementing"))


def mutate_retarget_back_edge(g):
    edge(g, "implementing", "scoped")["to"] = "designed"


def mutate_second_reviewer_edge(g):
    edge(g, "verified", "closed")["judge"] = "reviewer"


def mutate_example_parses_as_another_state(g):
    edge(g, "scoped", "designed")["record"]["example"] = "gate: planned p"


@pytest.mark.parametrize("mutate, expect", [
    (mutate_human_judge_to_model, "human-judged edges are"),
    (mutate_remove_a_path_edge, "direct path is"),
    (mutate_retarget_back_edge, "back edge implementing→designed"),
    (mutate_second_reviewer_edge, "reviewer edges are"),
    (mutate_example_parses_as_another_state, "is not a designed gate"),
])
def test_check_rejects_each_mutation(task_flow, graph, mutate, expect):
    mutate(graph)
    write_manifest(task_flow, graph)
    found = check.problems(task_flow)
    assert any(expect in p for p in found), found


def test_check_rejects_a_record_that_disagrees_with_derived(task_flow, graph):
    edge(graph, "planned", "implementing")["record"] = {
        "kind": "log", "write": "gate: implementing <worktree>", "example": "gate: implementing w",
    }
    write_manifest(task_flow, graph)
    found = check.problems(task_flow)
    assert any("judge none with record kind 'log'" in p for p in found), found


def test_check_rejects_an_unknown_contract(task_flow, graph):
    edge(graph, "scoped", "designed")["closes_on"] = "message:nope"
    write_manifest(task_flow, graph)
    assert any("no schema file" in p for p in check.problems(task_flow))


def test_check_reports_schema_violations(task_flow, graph):
    graph["nodes"][0]["status"] = ["sideways"]
    write_manifest(task_flow, graph)
    assert any(p.startswith("schema:") for p in check.problems(task_flow))


def test_render_filters_by_path(graph):
    direct = fg.render(graph, path="direct")
    assert "designed" not in direct.split("flowchart", 1)[1].split("%% back edges")[0]
    assert "scoped -->|model, artifact| implementing" in direct


# --- the planned-child route: a child-only variant of implementing → verified ---------------

def child_variant(g):
    return edge(g, "implementing", "verified")["variants"][0]


def test_the_review_edge_carries_the_planned_child_variant_and_keeps_its_reviewer(graph):
    review = edge(graph, "implementing", "verified")
    assert (review["judge"], review["closes_on"]) == ("reviewer", "document:review-record")
    variant, = review["variants"]
    assert (variant["id"], variant["path"], variant["judge"], variant["closes_on"]) == (
        "deferred-review", "planned-step", "model", "artifact")
    assert variant["obligation"] == {"kind": "parent_review", "from": "implementing", "to": "verified",
                                     "closes_on": "document:review-record"}
    parsed = gate_state.parse_note(variant["record"]["example"])
    assert parsed.state == "verified" and parsed.verdict.deferred_to and parsed.verdict.reviewer == "none"


def mutate_drop_the_child_variant(g):
    del edge(g, "implementing", "verified")["variants"]


def mutate_child_variant_judged_by_a_reviewer(g):
    child_variant(g)["judge"] = "reviewer"


def mutate_child_variant_example_claims_a_review(g):
    child_variant(g)["record"]["example"] = "gate: verified tree:" + "0" * 40 + " — checks: x; review: none; reviewer: none"


def mutate_child_variant_passes_its_obligation_nowhere(g):
    child_variant(g)["obligation"]["to"] = "closed"


@pytest.mark.parametrize("mutate, expect", [
    (mutate_drop_the_child_variant, "edge variants are"),
    (mutate_child_variant_judged_by_a_reviewer, "edge variants are"),
    (mutate_child_variant_example_claims_a_review, "does not defer its review"),
    (mutate_child_variant_passes_its_obligation_nowhere, "obligation implementing→closed"),
])
def test_check_rejects_each_child_variant_mutation(task_flow, graph, mutate, expect):
    mutate(graph)
    write_manifest(task_flow, graph)
    found = check.problems(task_flow)
    assert any(expect in p for p in found), found


def test_render_shows_the_child_variant_on_the_planned_path_only(graph):
    line = "implementing -->|planned-step deferred-review: model, artifact| verified"
    assert line in fg.render(graph, path="planned")
    assert line not in fg.render(graph, path="direct")


def test_cli_check_and_render(task_flow, graph, isolated_process_env):
    r = subprocess.run([sys.executable, str(SCRIPT), "check"], cwd=ROOT, env=isolated_process_env)
    assert (r.returncode, r.stdout.strip()) == (0, "ok"), r.stderr
    mutate_human_judge_to_model(graph)
    write_manifest(task_flow, graph)
    r = subprocess.run([sys.executable, str(SCRIPT), "check", "--flow", str(task_flow)], cwd=ROOT, env=isolated_process_env)
    assert r.returncode == 1 and "human-judged edges are" in r.stdout
    r = subprocess.run([sys.executable, str(SCRIPT), "render"], cwd=ROOT, env=isolated_process_env)
    assert r.returncode == 0 and r.stdout == (ROOT / "flow" / "graph.md").read_text()
    r = subprocess.run([sys.executable, str(SCRIPT), "bogus"], cwd=ROOT, env=isolated_process_env)
    assert r.returncode == 2


def test_step_contract_hash_keeps_unicode_and_includes_back_edges():
    sample = {
        "nodes": [{"id": "scoped", "produces": "spec | worktree"}],
        "edges": [
            {"from": "scoped", "to": "designed", "record": {"kind": "log", "write": "gate: designed — revision: …"}},
            {"from": "scoped", "to": "captured", "back": True, "why": "scoped → captured"},
        ],
    }
    canonical = (
        '{"edges":[{"from":"scoped","record":{"kind":"log","write":"gate: designed — revision: …"},"to":"designed"},'
        '{"back":true,"from":"scoped","to":"captured","why":"scoped → captured"}],'
        '"node":{"id":"scoped","produces":"spec | worktree"}}'
    )
    assert step_records.contract_sha256(sample, "scoped") == hashlib.sha256(canonical.encode()).hexdigest()


def test_committed_task_step_records_match_fragment_and_contract(graph):
    assert (graph["schema"], graph["profile"]) == (3, "task")
    for node in graph["nodes"]:
        record = sidecar(TASK_FLOW, node["id"])
        assert (record["id"], record["step_id"]) == (node["atom_id"], node["id"])
        active = record["revisions"][-1]
        assert active["contract_sha256"] == step_records.contract_sha256(graph, node["id"])
        assert active["prose_sha256"] == hashlib.sha256((TASK_FLOW / node["prose"]).read_bytes()).hexdigest()


def test_check_rejects_duplicate_atom_ids(task_flow, graph):
    graph["nodes"][1]["atom_id"] = graph["nodes"][0]["atom_id"]
    write_manifest(task_flow, graph)
    assert any("duplicate atom_id" in p for p in check.problems(task_flow))


def test_fragment_refresh_preserves_event_and_records_new_revision(task_flow, tmp_path, init_git_repo):
    # Outside a git work tree, refresh fails clearly rather than silently appending.
    with pytest.raises(ValueError, match="git work tree"):
        check.refresh_steps(task_flow, tmp_path)

    repo = init_git_repo(tmp_path / "repo")
    flow_dir = shutil.copytree(TASK_FLOW, repo / "skills" / "flow")
    path = flow_dir / "steps" / "captured.json"
    before = sidecar(flow_dir, "captured")
    old = before["revisions"][-1]
    subject = before["events"][0]["subject"]
    subject.update(prose_sha256=old["prose_sha256"], contract_sha256=old["contract_sha256"])
    path.write_text(json.dumps(before))
    assert check.problems(flow_dir) == []
    subprocess.run(["git", "add", "skills/flow"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "initial task flow"], cwd=repo, check=True)

    prose = flow_dir / "nodes" / "captured.md"
    original = prose.read_text()
    prose.write_text(original + "\nA new capture rule.\n")
    assert any("prose_sha256" in p for p in check.problems(flow_dir))
    assert check.refresh_steps(flow_dir, repo) == ["captured"]
    after = sidecar(flow_dir, "captured")
    assert after["revisions"][:-1] == before["revisions"]
    assert after["events"] == before["events"]
    assert after["revisions"][-1]["prose_sha256"] != old["prose_sha256"]
    assert after["revisions"][-1]["inputs_sha256"] == directory.inputs_sha256(flow_dir)
    assert check.refresh_steps(flow_dir, repo) == []

    # Iterating again before commit replaces the uncommitted revision.
    prose.write_text(original + "\nA refined capture rule.\n")
    assert check.refresh_steps(flow_dir, repo) == ["captured"]
    refined = sidecar(flow_dir, "captured")
    assert refined["revisions"][:-1] == before["revisions"]
    assert len(refined["revisions"]) == len(before["revisions"]) + 1
    assert refined["revisions"][-1]["prose_sha256"] == hashlib.sha256(prose.read_bytes()).hexdigest()
    assert check.refresh_steps(flow_dir, repo) == []
    check.write_skill(flow_dir)
    assert check.problems(flow_dir) == []

    skill = flow_dir / "SKILL.md"
    skill.write_text(skill.read_text() + "\nInstructions outside the manifest.\n")
    assert any("edited after rendering" in p for p in check.problems(flow_dir))


def test_check_rejects_dangling_sidecar_references(task_flow):
    path = task_flow / "steps" / "verified.json"
    record = sidecar(task_flow, "verified")
    record["purpose"]["sources"].append("src:missing-source")
    path.write_text(json.dumps(record))
    assert any("src:missing-source" in p for p in check.problems(task_flow))

    record["purpose"]["sources"].pop()
    record["events"][0]["subject"]["prose_sha256"] = "f" * 64
    path.write_text(json.dumps(record))
    assert any("non-retained revision" in p for p in check.problems(task_flow))


EXAMPLE_RECEIPT = {
    "schema": 1,
    "kind": "stochastic-receipt",
    "task": "flows-d10001",
    "step": "verified",
    "base_commit": "7c1a90e2b4d68f0123456789abcdef0123456789",
    "head_tree": "8a4f2c109e3d4b5a6c7f8e9d0a1b2c3d4e5f6a7b",
    "corpus_basis": None,
    "mechanism": "randomized_sample",
    "pool": {
        "kind": "guard_mutations",
        "rule": "guard clauses added or modified in bin/flow-gate across base_commit..head_tree",
        "ordered_candidates": [
            "bin/flow-gate:612:f.get('disposition') is not None",
            "bin/flow-gate:615:not isinstance(f.get('text'), str)",
        ],
        "ordered_candidates_ref": None,
        "pool_sha256": "e4c321dc71ce90be5766ed91b24e4c8ca14d7aabb6e52fc0c2774193cebc7e0c",
    },
    "budget": {"requested_k": 3, "effective_k": 2, "max_seconds": 60, "metered_cost_usd": 0.0},
    "selection": {
        "algorithm": "sha256_ranking_v1",
        "seed": "flows-d10001:8a4f2c109e3d4b5a6c7f8e9d0a1b2c3d4e5f6a7b:e4c321dc71ce90be5766ed91b24e4c8ca14d7aabb6e52fc0c2774193cebc7e0c",
        "requested_k": 3,
        "effective_k": 2,
    },
    "command": ["just", "test-one", "bin/test_flow_gate.py"],
    "environment": {"cwd": ".worktrees/flows-d10001"},
    "status": "complete",
    "disposition": None,
    "chosen": [
        "bin/flow-gate:612:f.get('disposition') is not None",
        "bin/flow-gate:615:not isinstance(f.get('text'), str)",
    ],
    "outcomes": [
        {
            "id": "bin/flow-gate:612:f.get('disposition') is not None",
            "location": "bin/flow-gate:612",
            "mutation": {"before": 'if f.get("disposition") is not None:', "after": "if False:"},
            "result": "killed",
            "test_or_check": "test_record_rejects_non_null_disposition_before_attach",
            "exit_code": 1,
            "elapsed_s": 0.42,
            "rationale": None,
            "counterexample": None,
        },
        {
            "id": "bin/flow-gate:615:not isinstance(f.get('text'), str)",
            "location": "bin/flow-gate:615",
            "mutation": {"before": 'if not isinstance(f.get("text"), str):', "after": "if False:"},
            "result": "equivalent_or_redundant",
            "test_or_check": "bin/test_flow_gate.py",
            "exit_code": 0,
            "elapsed_s": 0.39,
            "rationale": "Dominated by jsonschema.validate(doc, VERDICT_SCHEMA) at line 608.",
            "counterexample": None,
        },
    ],
}


def _execution_receipt():
    receipt = copy.deepcopy(EXAMPLE_RECEIPT)
    target = "bin/flow-gate"
    env = {
        "PATH": "/bin", "HOME": "$HOME", "TMPDIR": "$TMP", "LC_ALL": "C", "TZ": "UTC",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": "$BYTECODE",
        "PYTHONPATH": "$COPY:$COPY/src", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
    }
    launch = {
        "cwd": "$COPY", "argv": ["/bin/just", *receipt["command"][1:]], "env": env,
        "env_sha256": hashlib.sha256(json.dumps(
            env, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest(),
        "resolution": {"invocation": "/bin/just", "target": "/usr/bin/just",
                       "sha256": "b" * 64, "origin": "external"},
    }
    outcomes = receipt["outcomes"]
    phases = [
        {"kind": "preparation", "subject": None, "start_s": 0, "remaining_s": 60,
         "duration_s": 0.1, "stage": "complete", "result": "ready", "blocker": None,
         "launch": None, "child": None},
    ]
    for i, (kind, subject, result, rc, elapsed) in enumerate([
        ("baseline", None, "passed", 0, 0.2),
        ("canary", target, "loaded", 1, 0.3),
        ("mutant", outcomes[0]["id"], "killed", 1, 0.42),
        ("mutant", outcomes[1]["id"], "equivalent_or_redundant", 0, 0.39),
    ], 1):
        phases.append({
            "kind": kind, "subject": subject, "start_s": i, "remaining_s": 60 - i,
            "duration_s": 0.5, "stage": "complete", "result": result, "blocker": None,
            "launch": copy.deepcopy(launch), "child": {"start_s": i + 0.04, "duration_s": elapsed, "exit_code": rc},
        })
    receipt.update(schema=3, environment={"cwd": "."},
                   canaries=[{"file": target, "result": "loaded", "exit_code": 1, "elapsed_s": 0.3}],
                   execution={"runner": {"name": "flow-graph", "procedure": 1, "source_sha256": "a" * 64,
                                         "python": {"implementation": "CPython", "version": "3.14.10",
                                                    "executable": "/usr/bin/python3"}},
                              "verified_tree": receipt["head_tree"], "registration": None,
                              "budget_rule": "shared_monotonic_deadline", "phases": phases})
    return receipt


@pytest.mark.parametrize("case", ["success", "blocked", "empty", "before_selection",
                                  "absolute", "relative", "manual", "registered"])
def test_execution_receipt_accepts_observed_phases(case):
    doc = _execution_receipt()
    phases = doc["execution"]["phases"]
    if case == "blocked":
        phases[1].update(result="infra_error", stage="resolution", child=None)
        phases[1]["launch"]["resolution"] = {"error": "missing program"}
        del phases[2]
        for row, outcome in zip(phases[2:], doc["outcomes"]):
            row.update(result="blocked", stage="blocked", blocker="baseline", start_s=None,
                       remaining_s=None, duration_s=0, launch=None, child=None)
            outcome.update(result="infra_error", exit_code=127, elapsed_s=0)
        doc.update(canaries=[], status="incomplete", disposition="deferred_with_reason: missing program")
    if case in {"empty", "before_selection"}:
        del phases[1:]
        doc.update(canaries=[], chosen=[], outcomes=[])
        if case == "empty":
            digest = hashlib.sha256(b"[]").hexdigest()
            doc["pool"].update(ordered_candidates=[], pool_sha256=digest)
            doc["selection"].update(effective_k=0, seed=f"{doc['task']}:{doc['head_tree']}:{digest}")
            doc["budget"]["effective_k"] = 0
            doc["status"] = "not-applicable"
        else:
            doc.update(preparation_timeout="discovery", pool=None, selection=None,
                       status="incomplete", disposition="deferred_with_reason: discovery expired")
            doc["budget"]["effective_k"] = None
            doc["execution"]["verified_tree"] = None
            phases[0].update(duration_s=60, result="timeout", stage="discovery")
    if case in {"absolute", "relative"}:
        doc["command"][0] = "/bin/just" if case == "absolute" else "bin/just"
        if case == "relative":
            for phase in phases[1:]:
                phase["launch"]["argv"][0] = "$COPY/bin/just"
                phase["launch"]["resolution"].update(invocation="$COPY/bin/just", origin="copy")
    elif case == "manual":
        doc["outcomes"][0].update(result="equivalent_or_redundant", rationale="unobservable difference")
    elif case == "registered":
        registry = '[projects]\n"example" = "/code"\n\n[records]\n"example" = "/records"\n'
        doc["execution"]["registration"] = {
            "prefix": "example", "root": "/code", "records": "/records",
            "registry_sha256": hashlib.sha256(registry.encode()).hexdigest(),
        }
    assert fg.check_stochastic_receipt(doc) == []


@pytest.mark.parametrize("tamper", [
    "env", "digest", "uv_settings", "chosen", "verified_tree", "runner", "order",
    "remaining", "child_exit", "child_start", "missing_phase", "version", "missing_baseline",
])
def test_execution_receipt_rejects_inconsistent_observations(tamper):
    doc = _execution_receipt()
    execution = doc["execution"]
    phases = execution["phases"]
    launch = phases[1]["launch"]
    changes = {
        "env": lambda: launch["env"].update(SECRET="fake"),
        "digest": lambda: launch.update(env_sha256="0" * 64),
        "uv_settings": lambda: launch["env"].update(UV_CACHE_DIR="/warm"),
        "chosen": lambda: doc["chosen"].reverse(),
        "verified_tree": lambda: execution.update(verified_tree=None),
        "runner": lambda: execution["runner"].update(source_sha256="no digest"),
        "order": lambda: phases.reverse(),
        "remaining": lambda: phases[1].update(remaining_s=60),
        "child_exit": lambda: phases[3]["child"].update(exit_code=0),
        "child_start": lambda: phases[1]["child"].update(start_s=3),
        "missing_phase": lambda: phases.pop(),
        "version": lambda: doc.update(schema=2),
        "missing_baseline": lambda: phases.pop(1),
    }
    changes[tamper]()
    assert fg.check_stochastic_receipt(doc)


@pytest.mark.parametrize(("case", "diagnostic"), [
    ("registry_digest", "registration digest"),
    ("empty_failed_preparation", "empty selection requires completed preparation"),
    ("verification_without_child", "child observation disagrees"),
    ("canary_time", "canary observation disagrees"),
    ("different_request", "launch argv disagrees"),
    ("extra_argument", "launch argv disagrees"),
    ("incorrect_baseline_blocker", "invalid baseline blocker"),
    ("failed_preparation_still_launches", "failed preparation must block the baseline"),
    ("outcome_location", "agree with their selected locations"),
    ("preselected_discovery", "selection milestone"),
    ("invented_blocked_exit", "blocked outcome disagrees"),
    ("wrong_cwd", "launch cwd does not match"),
    ("relative_path_entry", "launch PATH must contain"),
    ("mutant_elapsed", "mutant observation disagrees"),
    ("child_without_resolution", "child requires an observed executable"),
    ("launch_from_preparation", "invalid preparation observation"),
    ("observations_for_blocked_phase", "blocked phase carries observations"),
    ("blocked_without_blocker", "blocked phase needs a blocker"),
    ("entered_with_blocker", "entered phase cannot have a blocker"),
    ("unknown_check_stage", "invalid check stop stage"),
    ("passed_with_failure", "passed requires exit 0"),
    ("killed_with_success", "killed requires nonzero exit"),
    ("missing_remaining", "missing start or remaining allowance"),
    ("fractional_millisecond", "finite millisecond observations"),
    ("canary_after_baseline_failure", "a canary requires a passing baseline"),
    ("wrong_canary_order", "canary phases must follow selected file order"),
    ("incorrect_status", "status disagrees with execution outcomes"),
    ("unnormalized_registration", "registration paths must be normalized"),
    ("empty_additional_phases", "without selection must have only its preparation observation"),
    ("resolved_failure", "resolution failure carries an executable"),
    ("different_resolved_executable", "resolved executable disagrees"),
    ("failed_stop_milestone", "preparation stop disagrees with its phase"),
    ("successful_infrastructure_exit", "completed infrastructure failure requires nonzero child exit"),
])
def test_execution_receipt_rejects_impossible_phase_claims(case, diagnostic):
    doc = _execution_receipt()
    execution = doc["execution"]
    prep, baseline, canary, first, last = execution["phases"]
    if case == "registry_digest":
        execution["registration"] = {
            "prefix": "example", "root": "/worktrees/project", "records": None, "registry_sha256": "0" * 64,
        }
    elif case == "empty_failed_preparation":
        digest = hashlib.sha256(b"[]").hexdigest()
        doc.update(chosen=[], canaries=[], outcomes=[], status="not-applicable")
        doc["pool"].update(ordered_candidates=[], pool_sha256=digest)
        doc["selection"].update(effective_k=0, seed=f"{doc['task']}:{doc['head_tree']}:{digest}")
        doc["budget"]["effective_k"] = 0
        execution["phases"] = [prep]
        prep.update(stage="materialization", result="timeout", duration_s=60)
    elif case == "verification_without_child":
        last.update(stage="verification", result="infra_error", child=None)
        doc["outcomes"][1].update(result="infra_error", exit_code=127, elapsed_s=0)
        doc.update(status="incomplete", disposition="deferred_with_reason: broken fixture")
    elif case == "canary_time":
        doc["canaries"][0]["elapsed_s"] += 0.1
    elif case == "different_request":
        doc["command"][1] = "unrelated"
    elif case == "extra_argument":
        baseline["launch"]["argv"].append("unrequested")
    elif case == "incorrect_baseline_blocker":
        baseline.update(stage="blocked", result="blocked", blocker="canary", start_s=None, remaining_s=None,
                        duration_s=0, launch=None, child=None)
    elif case == "failed_preparation_still_launches":
        prep.update(stage="materialization", result="infra_error")
    elif case == "outcome_location":
        doc["outcomes"][0]["location"] = "unselected:4"
    elif case == "preselected_discovery":
        prep.update(result="timeout", stage="discovery", duration_s=60)
    elif case == "invented_blocked_exit":
        last.update(result="blocked", stage="blocked", blocker="deadline", launch=None,
                    child=None, start_s=None, remaining_s=None, duration_s=0)
        doc["outcomes"][1].update(result="timeout", exit_code=7456, elapsed_s=2000)
        doc.update(status="incomplete", disposition="deferred_with_reason: deadline expired")
    elif case == "wrong_cwd":
        baseline["launch"]["cwd"] = "$COPY/other"
    elif case == "relative_path_entry":
        baseline["launch"]["env"]["PATH"] = "bin"
    elif case == "mutant_elapsed":
        doc["outcomes"][0]["elapsed_s"] += 0.1
    elif case == "child_without_resolution":
        first["launch"]["resolution"] = {"error": "missing command"}
    elif case == "launch_from_preparation":
        prep["launch"] = baseline["launch"]
    elif case == "observations_for_blocked_phase":
        baseline.update(stage="blocked", result="blocked", blocker="deadline")
    elif case == "blocked_without_blocker":
        baseline.update(stage="blocked", result="blocked")
    elif case == "entered_with_blocker":
        baseline["blocker"] = "deadline"
    elif case == "unknown_check_stage":
        last.update(stage="enumeration", result="infra_error")
    elif case == "passed_with_failure":
        baseline["child"]["exit_code"] = 1
    elif case == "killed_with_success":
        first["child"]["exit_code"] = doc["outcomes"][0]["exit_code"] = 0
    elif case == "missing_remaining":
        first["remaining_s"] = None
    elif case == "fractional_millisecond":
        first["duration_s"] = 0.5001
    elif case == "canary_after_baseline_failure":
        baseline.update(result="infra_error")
        baseline["child"]["exit_code"] = 1
    elif case == "wrong_canary_order":
        canary["subject"] = doc["canaries"][0]["file"] = "other.py"
    elif case == "incorrect_status":
        doc.update(status="incomplete", disposition="deferred_with_reason: incorrect claim")
    elif case == "unnormalized_registration":
        execution["registration"] = {
            "prefix": "example", "root": "/worktrees/../project", "records": None, "registry_sha256": "0" * 64,
        }
    elif case == "empty_additional_phases":
        digest = hashlib.sha256(b"[]").hexdigest()
        doc.update(chosen=[], canaries=[], outcomes=[], status="not-applicable")
        doc["pool"].update(ordered_candidates=[], pool_sha256=digest)
        doc["selection"].update(effective_k=0, seed=f"{doc['task']}:{doc['head_tree']}:{digest}")
        doc["budget"]["effective_k"] = 0
    elif case == "resolved_failure":
        baseline.update(stage="resolution", result="infra_error", child=None)
    elif case == "different_resolved_executable":
        baseline["launch"]["resolution"]["origin"] = "copy"
    elif case == "failed_stop_milestone":
        execution["phases"] = [prep]
        execution["verified_tree"] = None
        doc.update(preparation_timeout="enumeration", pool=None, selection=None, chosen=[], canaries=[],
                   outcomes=[], status="incomplete", disposition="deferred_with_reason: incomplete")
        doc["budget"]["effective_k"] = None
    elif case == "successful_infrastructure_exit":
        baseline["result"] = "infra_error"
    assert any(diagnostic in p for p in fg.check_stochastic_receipt(doc))


@pytest.mark.parametrize("position", [0, 2])
@pytest.mark.parametrize("case", ["valid_alias", "copy_root", "other_filename", "other_parent", "other_is_absolute"])
def test_execution_receipt_binds_absolute_remap_across_phases(position, case):
    doc = _execution_receipt()
    doc["command"][position] = "/checkout-alias/bin/test_flow_gate.py"
    launches = [p["launch"] for p in doc["execution"]["phases"] if p["launch"]]
    for launch in launches:
        launch["argv"][position] = "$COPY/tests/test_flow_gate.py"
        if position == 0:
            launch["resolution"].update(invocation=launch["argv"][0], origin="copy")
    if case == "valid_alias":
        assert fg.check_stochastic_receipt(doc) == []
        return
    if case == "copy_root":
        doc["command"][position] = "/checkout-alias"
        for launch in launches:
            launch["argv"][position] = "$COPY"
            if position == 0:
                launch["resolution"]["invocation"] = "$COPY"
        problems = fg.check_stochastic_receipt(doc)
        if position == 0:
            assert any("launch argv disagrees" in item for item in problems)
        else:
            assert problems == []
        return

    changed = launches[0]
    changed["argv"][position] = {
        "other_filename": "$COPY/another_file.py",
        "other_parent": "$COPY/payload/test_flow_gate.py",
        "other_is_absolute": doc["command"][position],
    }[case]
    if position == 0:
        changed["resolution"].update(invocation=changed["argv"][0],
                                     origin="external" if case == "other_is_absolute" else "copy")
    diagnostic = "launch argv disagrees" if case == "other_filename" else "absolute argv mapping changed"
    assert any(diagnostic in item for item in fg.check_stochastic_receipt(doc))


def test_stochastic_receipt_validates_worked_example_and_empty_pool(tmp_path):
    assert fg.check_stochastic_receipt(EXAMPLE_RECEIPT) == []
    p = tmp_path / "receipt.json"
    p.write_text(json.dumps(EXAMPLE_RECEIPT))
    r = subprocess.run([sys.executable, str(SCRIPT), "check-receipt", str(p)], cwd=ROOT, text=True, capture_output=True)
    assert (r.returncode, r.stdout.strip()) == (0, "ok"), r.stderr

    # Minor 2 check: comma-separated --checks summary passes flow-state check_note
    note = (
        "gate: verified tree:8a4f2c109e3d4b5a6c7f8e9d0a1b2c3d4e5f6a7b — "
        "checks: just test-one bin/test_flow_gate.py 42 passed, just check ok, "
        "stochastic_probe 2/2 complete (1 killed, 1 equivalent_or_redundant, pool e4c321dc); "
        "review: none; reviewer: codex/gpt-6.1-sol"
    )
    assert fg.state_command.check_note(note) == (0, "gate verified")

    # Empty pool (|E| = 0) -> status: not-applicable, effective_k: 0
    empty = copy.deepcopy(EXAMPLE_RECEIPT)
    empty["pool"]["ordered_candidates"] = []
    empty["pool"]["pool_sha256"] = "4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945"
    empty["budget"]["effective_k"] = 0
    empty["selection"]["effective_k"] = 0
    empty["selection"]["seed"] = f"flows-d10001:{empty['head_tree']}:{empty['pool']['pool_sha256']}"
    empty["status"] = "not-applicable"
    empty["chosen"] = []
    empty["outcomes"] = []
    assert fg.check_stochastic_receipt(empty) == []


def test_stochastic_receipt_rejects_digest_ranking_and_basis_errors():
    # 1. Minor 1 negative check: synthetic/mismatched pool_sha256 is rejected
    bad_digest = copy.deepcopy(EXAMPLE_RECEIPT)
    bad_digest["pool"]["pool_sha256"] = "9f0e1d2c3b4a5968778695a4b3c2d1e0f9e8d7c6b5a4938271605f4e3d2c1b0a"
    bad_digest["selection"]["seed"] = f"flows-d10001:{bad_digest['head_tree']}:{bad_digest['pool']['pool_sha256']}"
    assert any("pool_sha256" in p for p in fg.check_stochastic_receipt(bad_digest))

    # 2. Wrong chosen order vs sha256_ranking_v1
    bad_order = copy.deepcopy(EXAMPLE_RECEIPT)
    bad_order["chosen"] = list(reversed(bad_order["chosen"]))
    assert any("chosen" in p for p in fg.check_stochastic_receipt(bad_order))

    # 3. live_corpus_records without corpus_basis is rejected
    live = copy.deepcopy(EXAMPLE_RECEIPT)
    live["pool"]["kind"] = "live_corpus_records"
    assert any("corpus_basis" in p for p in fg.check_stochastic_receipt(live))


def test_stochastic_receipt_enforces_outcome_triage_and_dispositions():
    # 1. survived_behavior_change blocks gate: verified (and requires counterexample)
    surv = copy.deepcopy(EXAMPLE_RECEIPT)
    surv["outcomes"][1]["result"] = "survived_behavior_change"
    surv["outcomes"][1]["rationale"] = None
    assert any("counterexample" in p for p in fg.check_stochastic_receipt(surv))
    surv["outcomes"][1]["counterexample"] = "verdict with integer text=123"
    assert any("survived_behavior_change blocks" in p for p in fg.check_stochastic_receipt(surv))

    # 2. equivalent_or_redundant without rationale is rejected
    no_rat = copy.deepcopy(EXAMPLE_RECEIPT)
    no_rat["outcomes"][1]["rationale"] = None
    assert any("rationale" in p for p in fg.check_stochastic_receipt(no_rat))

    # 3. timeout sets status="incomplete" and blocks unless disposition is recorded
    to_doc = copy.deepcopy(EXAMPLE_RECEIPT)
    to_doc["outcomes"][1]["result"] = "timeout"
    to_doc["outcomes"][1]["rationale"] = None
    to_doc["status"] = "incomplete"
    assert any("incomplete receipt requires disposition" in p for p in fg.check_stochastic_receipt(to_doc))
    to_doc["disposition"] = "retried_narrower: narrowed pytest filter after 60s fixture hang"
    assert fg.check_stochastic_receipt(to_doc) == []


def instructions_at_nodes(graph):
    """Read each rendered section and the fragment it tells the session to open."""
    skill = (TASK_FLOW / "SKILL.md").read_text()
    sections = re.split(r"^## \d+\. ", skill, flags=re.MULTILINE)[1:]
    assert len(sections) == len(graph["nodes"])
    instructions = {}
    for node, section in zip(graph["nodes"], sections):
        assert section.startswith(node["title"] + "\n")
        if node.get("deliver") == "on-entry":
            assert f"On entering this node, read `{node['prose']}`." in section
            section += (TASK_FLOW / node["prose"]).read_text()
        instructions[node["id"]] = section
    return instructions


def test_skill_contains_embedded_templates(graph):
    instructions = instructions_at_nodes(graph)
    assert "### Builder Check Subagent Prompt" in instructions["scoped"]
    assert "### Plan Reviewer Subagent Prompt" in instructions["designed"]
    for node, heading, kind in (("scoped", "### Builder Check Subagent Prompt", "spec"),
                                ("designed", "### Plan Reviewer Subagent Prompt", "plan")):
        lead, rest = instructions[node].split(heading, 1)[1].split("```text", 1)
        prompt = rest.split("```", 1)[0]
        assert f'"kind": "{kind}"' in prompt
        assert "review-record.schema.json" in prompt
        assert "bin/review record <TASK_ID> <JSON_PATH>" in prompt
        assert "<REPORT_PATH>" not in prompt
        for ref in re.findall(r"<(?:SPEC|PLAN)_(?:REPO|REPO_PATH|COMMIT|SHA256)>", prompt):
            assert ref in lead, f"{node}: {ref} is not defined before the prompt"
        assert "Git root" in lead
        assert "the saved JSON's path" in prompt and "fenced block" not in prompt
        assert f"--kind {kind}" in instructions[node] and "--fallback-for" in instructions[node]
    impl = instructions["implementing"].split("### Fresh-Context Code Reviewer Prompt", 1)[1]
    impl = impl.split("```text", 1)[1].split("```", 1)[0]
    assert '"kind": "impl"' in impl and "bin/review record <TASK_ID> <JSON_PATH>" in impl
    assert "<REPORT_PATH>" not in impl
    assert "the saved JSON's path" in impl and "fenced block" not in impl
    assert "Closure Boundary Check" in instructions["designed"]
    assert "Residual Scope Accounting" in instructions["designed"]
    filing = instructions["designed"].split("file one scoped child", 1)[0]
    assert "Planned parent and children" in filing and "`nodes/planned.md`" in filing
    assert "### Implementer Subagent Prompt" in instructions["planned"]
    assert "### Single-Subagent Batching Prompt" in instructions["planned"]
    entry = (TASK_FLOW / "SKILL.md").read_text()
    assert 'flow-state check <id> "$n"' in entry
    assert "`--dry-run`" in instructions["scoped"]
    assert "invalidated: <why>" in instructions["planned"]
    runbook = (ROOT / "docs" / "runbooks" / "tracked-gate.md").read_text()
    assert 'flow-state" check "$id" "$note"' in runbook
    assert "Look for `scoped`" in runbook
    # The deferral reads the parent's recorded plan base, never a supplied ref.
    for node in ("planned", "implementing"):
        assert "--defer-review" in instructions[node]
        assert "--defer-review --base" not in instructions[node]
    assert 'n="plan base: $(git -C .worktrees/<id> rev-parse HEAD) <full-base-ref>"' in instructions["scoped"]
    assert "tasks edit <id> --spec <path>" in instructions["scoped"]
    # The reviewer reads the covered tree, not the committed range.
    review = instructions["implementing"]
    assert "git diff <BASE_SHA> <TREE_F> --" in review
    assert "git diff <PREV_REVIEWED_TREE> <TREE_F> --" in review
    assert "### Fresh-Context Code Reviewer Prompt" in review
    assert "Python" in review
    assert "ast_if_guard_disable_v2" in review
    assert "Non-Python changes use targeted manual breaks" in review
    assert "(1 killed, 1 equivalent_or_redundant, pool e4c321dc)" in review
    assert "retro: [<step>]" in instructions["verified"]
    assert len(entry.encode()) <= graph["render"]["entry_max_bytes"]


def test_planned_execution_uses_the_lore_workspace_procedure(graph):
    """The planned node names the workspace scripts at the points a session uses them."""
    text = instructions_at_nodes(graph)["planned"]
    assert "Execution workspaces (active placement)" in text
    init = text.index('"$LORE_ROOT/bin/plan-workspace-init" "$WORKSPACE" "$PLAN"')
    start = text.index('"$LORE_ROOT/bin/plan-task-start" "$WORKSPACE" "$PLAN" "$N"')
    done = text.index('"$LORE_ROOT/bin/plan-task-done" "$WORKSPACE" "$PLAN" "$N" "$BASE"')
    assert init < start < done
    assert "```sh\n# Workspace setup and reuse" not in text


def test_enumerate_guard_mutations_and_run_probe_kills_and_restores_files(tmp_path):
    repo = tmp_path / "repo"
    (repo / "flow" / "schemas").mkdir(parents=True)
    (repo / "flow" / "schemas" / "stochastic-receipt.schema.json").write_text(
        (ROOT / "flow" / "schemas" / "stochastic-receipt.schema.json").read_text()
    )
    mod_file = repo / "mod.py"
    orig_code = (
        "def check_val(x, label='→'):\n"
        "    if x < 0:\n"
        "        raise ValueError('neg')\n"
        "    elif label == '→' and x == 0:\n"
        "        return 'zero'\n"
        "    if False:\n"
        "        return 'dead'\n"
        "    return 'pos'\n"
    )
    mod_file.write_text(orig_code)
    (repo / "README.md").write_text("# Not python\n")
    test_script = repo / "check_mod.py"
    test_script.write_text(
        "import mod, sys\n"
        "try:\n"
        "    mod.check_val(-1)\n"
        "    print('FAIL: test_neg_raises')\n"
        "    sys.exit(1)\n"
        "except ValueError:\n"
        "    pass\n"
        "assert mod.check_val(0) == 'zero', 'FAIL: test_zero_branch'\n"
        "assert mod.check_val(5) == 'pos'\n"
    )

    env = _init_isolated_git_repo(repo, tmp_path)
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base_sha = _git_out(["rev-parse", "HEAD"], repo, env)
    tree_sha = _git_out(["write-tree"], repo, env)
    cands = fg.enumerate_guard_mutations(["mod.py", "README.md"], repo, base_sha, tree_sha, diff_scope=False)
    assert [c["id"] for c in cands] == [
        "mod.py:2:x < 0",
        "mod.py:4:label == '→' and x == 0",
    ]
    assert cands[0]["location"] == "mod.py:2"
    assert cands[0]["mutation"] == {"before": "if x < 0:", "after": "if False:"}
    assert cands[1]["mutation"] == {"before": "elif label == '→' and x == 0:", "after": "elif False:"}
    assert fg.parse_unified_diff_added_lines("@@ -1,2 +4,1 @@\n+    elif label == '→' and x == 0:\n@@ -8,0 +10,2 @@\n") == {4, 10, 11}

    # Refuses --output inside the repository root so covered tree fingerprint cannot move
    r_in_tree = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            "1" * 40,
            "--head-tree",
            "2" * 40,
            "--output",
            str(repo / "in-tree-receipt.json"),
            "--file",
            "mod.py",
            "--",
            sys.executable,
            str(test_script),
        ],
        cwd=repo,
        text=True,
        capture_output=True,
    )
    assert r_in_tree.returncode == 2
    assert "outside the covered tree" in r_in_tree.stderr
    assert not (repo / "in-tree-receipt.json").exists()

    out_path = tmp_path / "receipt.json"
    r = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            base_sha,
            "--head-tree",
            tree_sha,
            "--output",
            str(out_path),
            "--k",
            "2",
            "--timeout-s",
            "15",
            "--no-git-diff",
            "--file",
            "mod.py",
            "--",
            sys.executable,
            str(test_script),
        ],
        cwd=repo,
        text=True,
        capture_output=True,
    )
    assert (r.returncode, r.stdout.strip()) == (0, "ok"), r.stderr + r.stdout
    assert mod_file.read_text() == orig_code
    doc = json.loads(out_path.read_text())
    assert fg.check_stochastic_receipt(doc, root=ROOT) == []
    assert doc["status"] == "complete"
    assert doc["budget"]["effective_k"] == 2
    assert [o["result"] for o in doc["outcomes"]] == ["killed", "killed"]


def test_multi_line_guards_enter_the_pool_when_any_condition_line_changes(tmp_path):
    repo = tmp_path / "repo"
    (repo / "flow" / "schemas").mkdir(parents=True)
    (repo / "flow" / "schemas" / "stochastic-receipt.schema.json").write_text(
        (ROOT / "flow" / "schemas" / "stochastic-receipt.schema.json").read_text()
    )
    gate = repo / "gate.py"
    template = (
        "def gate(a, b, c, d):\n"
        "    if a and b:\n"
        "        return 'both'\n"
        "    if (\n"
        "        a\n"
        "        or {or_term}\n"
        "    ):\n"
        "        return 'open'\n"
        "    elif (d and\n"
        "          {and_term}):\n"
        "        return 'side'\n"
        "    return 'shut'\n"
    )
    gate.write_text(template.format(or_term="b", and_term="b"))
    check = repo / "check_gate.py"
    check.write_text(
        "import gate\n"
        "assert gate.gate(1, 1, 0, 0) == 'both', 'FAIL: test_both'\n"
        "assert gate.gate(0, 0, 1, 0) == 'open', 'FAIL: test_open'\n"
        "assert gate.gate(0, 0, 0, 1) == 'side', 'FAIL: test_side'\n"
        "assert gate.gate(0, 0, 0, 0) == 'shut', 'FAIL: test_shut'\n"
    )
    env = _init_isolated_git_repo(repo, tmp_path)
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "base"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    # Only continuation lines of the two multi-line conditions change.
    head_source = template.format(or_term="c", and_term="not b")
    gate.write_text(head_source)
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "head"], repo, env)
    tree = _git_out(["write-tree"], repo, env)

    cands = fg.enumerate_guard_mutations(["gate.py"], repo, base, tree)
    assert [c["id"] for c in cands] == ["gate.py:4:a or c", "gate.py:9:d and (not b)"]
    assert [c["location"] for c in cands] == ["gate.py:4", "gate.py:9"]
    assert [c["span"] for c in cands] == [[4, 6], [9, 10]]
    assert cands[0]["mutation"] == {"before": "if ( a or c", "after": "if ( False"}
    assert cands[1]["mutation"] == {"before": "elif (d and not b):", "after": "elif (False):"}
    for cand in cands:
        with fg._mutated_probe_file(repo, cand):
            mutant = gate.read_text()
        compile(mutant, "gate.py", "exec")
        assert mutant.count("False") == 1
    assert gate.read_text() == head_source

    # The whole file: the unchanged single-line guard keeps its v1 id and mutation.
    whole = fg.enumerate_guard_mutations(["gate.py"], repo, base, tree, diff_scope=False)
    assert [c["id"] for c in whole] == ["gate.py:2:a and b", "gate.py:4:a or c", "gate.py:9:d and (not b)"]
    assert whole[0]["mutation"] == {"before": "if a and b:", "after": "if False:"}
    assert whole[0]["span"] == [2, 2]

    out_path = tmp_path / "receipt.json"
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-8271d5", "--base", base,
         "--head-tree", tree, "--output", str(out_path), "--k", "5", "--timeout-s", "30",
         "--", sys.executable, str(check)],
        cwd=repo, text=True, capture_output=True,
    )
    assert (r.returncode, r.stdout.strip()) == (0, "ok"), r.stderr + r.stdout
    assert gate.read_text() == head_source
    doc = json.loads(out_path.read_text())
    assert fg.check_stochastic_receipt(doc, root=ROOT) == []
    assert doc["pool"]["rule"] == fg.GUARD_POOL_RULE
    assert doc["pool"]["rule"].startswith("ast_if_guard_disable_v2:")
    assert doc["pool"]["ordered_candidates"] == ["gate.py:4:a or c", "gate.py:9:d and (not b)"]
    assert doc["status"] == "complete"
    assert sorted((o["location"], o["result"]) for o in doc["outcomes"]) == [
        ("gate.py:4", "killed"), ("gate.py:9", "killed"),
    ]


def test_guard_spans_follow_python_line_numbering_and_byte_offsets(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    source = (
        "LABEL = '→'\n"
        "\x0c\n"
        "def f(a, b):\r\n"
        "    if (  # → é\r\n"
        "        a == '→' or\r\n"
        "        b):  # trailing\r\n"
        "        return 1\n"
        "    if a and \\\n"
        "            b == 'é':\n"
        "        return 2\n"
        "    return 0\n"
    )
    (repo / "m.py").write_bytes(source.encode("utf-8"))
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)

    cands = fg.enumerate_guard_mutations(["m.py"], repo, base, tree, diff_scope=False)
    assert [(c["id"], c["span"]) for c in cands] == [
        ("m.py:4:a == '→' or b", [4, 6]),
        ("m.py:8:a and b == 'é'", [8, 9]),
    ]
    assert cands[0]["mutation"] == {
        "before": "if (  # → é a == '→' or b):  # trailing",
        "after": "if (  # → é False):  # trailing",
    }
    assert cands[1]["mutation"] == {"before": "if a and \\ b == 'é':", "after": "if False:"}
    expected = {
        cands[0]["id"]: source.replace("a == '→' or\r\n        b):", "False):"),
        cands[1]["id"]: source.replace("a and \\\n            b == 'é':", "False:"),
    }
    for cand in cands:
        with fg._mutated_probe_file(repo, cand):
            mutant = (repo / "m.py").read_bytes().decode("utf-8")
        assert mutant == expected[cand["id"]]
        compile(mutant, "m.py", "exec")
    assert (repo / "m.py").read_bytes() == source.encode("utf-8")


def test_diff_scope_maps_git_line_numbers_past_a_lone_carriage_return(tmp_path):
    # Git counts lines at LF only; the AST also ends a line at a lone CR.
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    template = (
        "X = 1  # old\rY = 2\n"
        "def f(a, b):\n"
        "    if {cond}:\n"
        "        return 1\n"
        "    if (a or\n"
        "            {term}):\n"
        "        return 2\n"
        "    return 0\n"
    )
    mod = repo / "m.py"
    mod.write_bytes(template.format(cond="a", term="b").encode("utf-8"))
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "base"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    for cond, term, expected in (
        ("b", "b", ["m.py:4:b"]),
        ("a", "not b", ["m.py:6:a or not b"]),
    ):
        mod.write_bytes(template.format(cond=cond, term=term).encode("utf-8"))
        _git_out(["add", "-A"], repo, env)
        tree = _git_out(["write-tree"], repo, env)
        cands = fg.enumerate_guard_mutations(["m.py"], repo, base, tree)
        assert [c["id"] for c in cands] == expected


def test_run_probe_empty_pool_and_survived_or_timeout_handling(tmp_path):
    repo = tmp_path / "repo"
    (repo / "flow" / "schemas").mkdir(parents=True)
    (repo / "flow" / "schemas" / "stochastic-receipt.schema.json").write_text(
        (ROOT / "flow" / "schemas" / "stochastic-receipt.schema.json").read_text()
    )
    # 1. Empty pool -> not-applicable, exit 0
    pure_file = repo / "pure.py"
    pure_file.write_text("def add(a, b):\n    return a + b\n")
    env = _init_isolated_git_repo(repo, tmp_path)
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    empty_out = tmp_path / "empty-receipt.json"
    r_empty = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            base,
            "--head-tree",
            tree,
            "--output",
            str(empty_out),
            "--no-git-diff",
            "--file",
            "pure.py",
            "--",
            sys.executable,
            "-c",
            "pass",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
    )
    assert (r_empty.returncode, r_empty.stdout.strip()) == (0, "ok"), r_empty.stderr
    empty_doc = json.loads(empty_out.read_text())
    assert empty_doc["status"] == "not-applicable"
    assert empty_doc["budget"]["effective_k"] == 0
    assert fg.check_stochastic_receipt(empty_doc, root=ROOT) == []

    # 2. Surviving mutant -> writes receipt with survived_behavior_change + counterexample, restores file, exits 1
    guarded = repo / "guarded.py"
    orig_guarded = "def f(x):\n    if x > 10:\n        return 1\n    return 0\n"
    guarded.write_text(orig_guarded)
    _git_out(["add", "guarded.py"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    surv_out = tmp_path / "surv-receipt.json"
    r_surv = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            base,
            "--head-tree",
            tree,
            "--output",
            str(surv_out),
            "--no-git-diff",
            "--file",
            "guarded.py",
            "--",
            sys.executable,
            "-c",
            "import guarded; assert guarded.f(0) == 0",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
    )
    assert r_surv.returncode == 1
    assert "survived_behavior_change blocks gate: verified" in r_surv.stdout
    assert guarded.read_text() == orig_guarded
    surv_doc = json.loads(surv_out.read_text())
    assert surv_doc["outcomes"][0]["result"] == "survived_behavior_change"
    assert surv_doc["outcomes"][0]["counterexample"]

    # 3. Timeout -> sets status="incomplete", restores file, exits 1 without disposition and 0 with disposition
    to_out = tmp_path / "timeout-receipt.json"
    r_to = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            base,
            "--head-tree",
            tree,
            "--output",
            str(to_out),
            "--timeout-s",
            "1",
            "--no-git-diff",
            "--file",
            "guarded.py",
            "--",
            sys.executable,
            "-c",
            "import time; time.sleep(5)",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
    )
    assert r_to.returncode == 1
    assert "incomplete receipt requires disposition" in r_to.stdout
    assert guarded.read_text() == orig_guarded
    assert json.loads(to_out.read_text())["outcomes"][0]["result"] == "timeout"

    r_to_disp = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            base,
            "--head-tree",
            tree,
            "--output",
            str(to_out),
            "--timeout-s",
            "1",
            "--disposition",
            "retried_narrower: narrowed slow sleep check",
            "--no-git-diff",
            "--file",
            "guarded.py",
            "--",
            sys.executable,
            "-c",
            "import time; time.sleep(5)",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
    )
    assert (r_to_disp.returncode, r_to_disp.stdout.strip()) == (0, "ok"), r_to_disp.stderr + r_to_disp.stdout
    assert guarded.read_text() == orig_guarded

    # 4. CLI usage / flag validation guards in _run_probe_cli
    for bad_args in (
        ["run-probe", "--task", "flows-209eba"],  # missing '--'
        ["run-probe", "--task", "flows-209eba", "--"],  # empty command after '--'
        ["run-probe", "--task", "--", "true"],  # missing value for flag (i + 1 >= len(opts))
        ["run-probe", "--task", "flows-209eba", "--base", "a" * 40, "--head-tree", "b" * 40, "--output", str(to_out), "--k", "abc", "--", "true"],
        ["run-probe", "--task", "flows-209eba", "--base", "a" * 40, "--head-tree", "b" * 40, "--output", str(to_out), "--timeout-s", "abc", "--", "true"],
        ["run-probe", "--bogus", "val", "--", "true"],
        ["run-probe", "--task", "flows-209eba", "--", "true"],  # missing required --base/--head-tree/--output
        ["run-probe", "--task", "flows-209eba", "--base", "a" * 40, "--head-tree", "b" * 40, "--output", str(to_out), "--no-git-diff", "--", "true"],
    ):
        r_bad = subprocess.run([sys.executable, str(SCRIPT), *bad_args], cwd=repo, text=True, capture_output=True)
        assert r_bad.returncode == 2, f"expected exit 2 for {bad_args}, got {r_bad.returncode}"


def _git_out(args: list[str], repo: Path, env: dict[str, str]) -> str:
    return subprocess.run(["git", *args], cwd=repo, env=env, text=True, capture_output=True, check=True).stdout.strip()


def _init_isolated_git_repo(repo: Path, tmp_path: Path) -> dict[str, str]:
    repo.mkdir(parents=True, exist_ok=True)
    home = tmp_path / "git_home"
    xdg = tmp_path / "git_xdg"
    home.mkdir(exist_ok=True)
    xdg.mkdir(exist_ok=True)
    env = {"PATH": os.environ["PATH"]}
    env.update(
        {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(xdg),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, env=env, check=True)
    top = _git_out(["rev-parse", "--show-toplevel"], repo, env)
    git_dir = _git_out(["rev-parse", "--absolute-git-dir"], repo, env)
    assert Path(top).resolve() == repo.resolve()
    assert Path(git_dir).resolve().is_relative_to(repo.resolve())
    return env


def test_run_probe_isolates_source_and_bytecode_on_sigterm_and_same_size_guard(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    mod = repo / "m.py"
    orig_src = "def f(ready):\n    if ready:\n        return 1\n    return 0\n"
    mod.write_text(orig_src)
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, env=env, check=True)
    # Touch guard line in second commit so diff scope includes it
    orig_src_v2 = "def f(ready):\n    if ready:  # guard\n        return 1\n    return 0\n"
    mod.write_text(orig_src_v2)
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "guard"], cwd=repo, env=env, check=True)
    base_sha = _git_out(["rev-parse", "HEAD~1"], repo, env)
    head_sha = _git_out(["write-tree"], repo, env)

    # 1. Same-size guard ('ready' -> 'False') within same timestamp second must not leave mutated .pyc in repo
    out_pyc = tmp_path / "pyc-receipt.json"
    r1 = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-321ab3",
            "--base",
            base_sha,
            "--head-tree",
            head_sha,
            "--output",
            str(out_pyc),
            "--file",
            "m.py",
            "--",
            sys.executable,
            "-c",
            "import m; assert m.f(True) == 1",
        ],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    assert (r1.returncode, r1.stdout.strip()) == (0, "ok"), r1.stderr + r1.stdout
    assert mod.read_text() == orig_src_v2
    r_after = subprocess.run(
        [sys.executable, "-B", "-c", "import m; assert m.f(True) == 1"],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    assert r_after.returncode == 0, f"mutated bytecode remained active in source checkout: {r_after.stderr}"

    # 2. SIGTERM during mutant execution must never leave 'if False:' in repo/m.py and must remove flow-probe-* temp dir
    marker = tmp_path / "mutant_running"
    sigterm_tmp = tmp_path / "sigterm_tmp"
    sigterm_tmp.mkdir()
    slow_check = tmp_path / "slow_check.py"
    slow_check.write_text(
        f"import m, pathlib, time\n"
        f"if m.f(True) == 0:\n"
        f"    pathlib.Path({str(marker)!r}).write_text('1')\n"
        f"    time.sleep(10)\n"
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-321ab3",
            "--base",
            base_sha,
            "--head-tree",
            head_sha,
            "--output",
            str(tmp_path / "sigterm-receipt.json"),
            "--file",
            "m.py",
            "--",
            sys.executable,
            str(slow_check),
        ],
        cwd=repo,
        env={**env, "TMPDIR": str(sigterm_tmp)},
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        deadline = time.monotonic() + 5.0
        while not marker.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert marker.exists(), "mutant check did not start within 5s"
        assert list(sigterm_tmp.glob("flow-probe-*")) != []
        proc.send_signal(signal.SIGTERM)
        proc.communicate(timeout=5)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    assert mod.read_text() == orig_src_v2
    assert list(sigterm_tmp.glob("flow-probe-*")) == []


def _processes_naming(text: str) -> list[str]:
    """Live processes whose command line mentions text (zombies have an empty one)."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if text.encode() in raw:
            found.append(f"{entry.name}: {raw.replace(bytes(1), b' ').decode(errors='replace')}")
    return found


def test_run_probe_killed_by_its_caller_leaves_no_process_behind(tmp_path):
    """A caller's timeout SIGKILLs run-probe; its session-leader workers and check must not outlive it."""
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / "m.py").write_text("def f(ready):\n    if ready:\n        return 1\n    return 0\n")
    _git_out(["add", "m.py"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    started = tmp_path / "check_started"
    check = tmp_path / "slow_check.py"
    check.write_text(f"import pathlib, time\npathlib.Path({str(started)!r}).write_text('1')\ntime.sleep(60)\n")
    probe_tmp = tmp_path / "probe_tmp"
    probe_tmp.mkdir()
    proc = subprocess.Popen(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-152e2d",
         "--base", _git_out(["rev-parse", "HEAD"], repo, env), "--head-tree", _git_out(["write-tree"], repo, env),
         "--no-git-diff", "--file", "m.py", "--output", str(tmp_path / "receipt.json"), "--timeout-s", "120",
         "--", sys.executable, str(check)],
        cwd=repo, env={**env, "TMPDIR": str(probe_tmp)},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 30
        while not started.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert started.exists(), "baseline check did not start within 30s"
        assert len(_processes_naming(str(tmp_path))) >= 3, "expected run-probe, its phase worker and the check"
    finally:
        proc.kill()  # what subprocess.run does when its timeout expires
        proc.wait()
    deadline = time.monotonic() + 10
    while (left := _processes_naming(str(tmp_path))) and time.monotonic() < deadline:
        time.sleep(0.1)
    for line in left:  # do not leak them into the host if the assertion fails
        try:
            os.killpg(int(line.split(":")[0]), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    assert left == []


def test_run_probe_rejects_broken_baseline_and_infra_exit_codes(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    mod = repo / "m.py"
    mod.write_text("def f(x):\n    return 0\n")
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, env=env, check=True)
    mod.write_text("def f(x):\n    if x > 0:\n        return 1\n    return 0\n")
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "guard"], cwd=repo, env=env, check=True)
    base_sha = _git_out(["rev-parse", "HEAD~1"], repo, env)
    head_sha = _git_out(["write-tree"], repo, env)

    # Nonexistent pytest target exits 4 -> must fail baseline and record infra_error / status=incomplete, never killed
    out_broken = tmp_path / "broken-receipt.json"
    r_broken = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-7719cd",
            "--base",
            base_sha,
            "--head-tree",
            head_sha,
            "--output",
            str(out_broken),
            "--file",
            "m.py",
            "--",
            sys.executable,
            "-m",
            "pytest",
            "does-not-exist.py",
        ],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    assert r_broken.returncode == 1
    doc = json.loads(out_broken.read_text())
    assert doc["status"] == "incomplete"
    assert doc["outcomes"][0]["result"] == "infra_error"
    # The rationale carries the command's own diagnostic, not only its exit code.
    rationale = doc["outcomes"][0]["rationale"]
    assert rationale.startswith("Unmutated baseline check failed (exit 4); output tail: ")
    assert "not found: does-not-exist.py" in rationale
    assert fg.check_stochastic_receipt(doc, root=ROOT) != []
    assert fg._is_infra_failure(-15, "") is True
    assert fg._is_infra_failure(4, "") is True
    assert fg._is_infra_failure(2, "ERROR collecting test_mod.py") is True
    assert fg._is_infra_failure(2, "FAIL: test_mod") is False
    assert fg._is_infra_failure(1, "FAILED test_mod.py::test_a") is False


def test_run_probe_candidate_infra_exit_carries_output_tail(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    mod = repo / "m.py"
    mod.write_text("def f(x):\n    return 0\n")
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, env=env, check=True)
    mod.write_text("def f(x):\n    if x > 0:\n        return 1\n    return 0\n")
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "guard"], cwd=repo, env=env, check=True)
    base_sha = _git_out(["rev-parse", "HEAD~1"], repo, env)
    head_sha = _git_out(["write-tree"], repo, env)

    # Passes unmutated; with the guard disabled it reports on stderr and exits 4 (infra).
    check = "import sys, m\nif m.f(1) != 1:\n    sys.stderr.write('harness refused: guard fixture missing\\n')\n    sys.exit(4)\n"
    out = tmp_path / "infra-receipt.json"
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-9758a7", "--base", base_sha,
         "--head-tree", head_sha, "--output", str(out), "--file", "m.py", "--",
         sys.executable, "-c", check],
        cwd=repo, env=env, text=True, capture_output=True,
    )
    assert r.returncode == 1, r.stderr
    outcome = json.loads(out.read_text())["outcomes"][0]
    assert outcome["result"] == "infra_error"
    assert outcome["rationale"] == (
        "Check command failed with infrastructure exit 4; output tail: harness refused: guard fixture missing"
    )


def test_run_probe_runs_the_check_from_its_cwd(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    mod = repo / "m.py"
    mod.write_text("def f(x):\n    return 0\n")
    sub = repo / "checks"
    sub.mkdir()
    # Resolves only from checks/: a relative script path and a relative data file.
    (sub / "check_m.py").write_text(
        "import pathlib, m\nassert pathlib.Path('expected.txt').read_text() == '1'\nassert m.f(1) == 1\n"
    )
    (sub / "expected.txt").write_text("1")
    subprocess.run(["git", "add", "."], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, env=env, check=True)
    mod.write_text("def f(x):\n    if x > 0:\n        return 1\n    return 0\n")
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "guard"], cwd=repo, env=env, check=True)
    base_sha = _git_out(["rev-parse", "HEAD~1"], repo, env)
    head_sha = _git_out(["write-tree"], repo, env)

    def probe(cwd_value, out):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-a0646b", "--base", base_sha,
             "--head-tree", head_sha, "--output", str(out), "--cwd", cwd_value, "--file", "m.py", "--",
             sys.executable, "check_m.py"],
            cwd=repo, env=env, text=True, capture_output=True,
        )

    out = tmp_path / "cwd-receipt.json"
    r = probe("./checks/", out)
    assert (r.returncode, r.stdout.strip()) == (0, "ok"), r.stderr + r.stdout
    doc = json.loads(out.read_text())
    assert fg.check_stochastic_receipt(doc, root=ROOT) == []
    assert doc["status"] == "complete"
    assert doc["environment"] == {"cwd": "checks"}
    assert [o["result"] for o in doc["outcomes"]] == ["killed"]

    (tmp_path / "outside").mkdir()
    (sub / "escape").symlink_to(tmp_path / "outside")
    (sub / "__pycache__").mkdir()
    for bad, reason in (
        ("", "empty"),
        (".git", "omits"),
        ("checks/__pycache__", "omits"),
        (str(sub), "relative"),
        ("../outside", "inside the repository root"),
        ("checks/escape", "inside the repository root"),
        ("missing", "not a directory"),
        ("checks/expected.txt", "not a directory"),
    ):
        bad_out = tmp_path / "bad-cwd-receipt.json"
        r_bad = probe(bad, bad_out)
        assert r_bad.returncode == 2, (bad, r_bad.stderr)
        assert f"--cwd {bad!r}" in r_bad.stderr and reason in r_bad.stderr, (bad, r_bad.stderr)
        assert not bad_out.exists()


def test_run_probe_reports_infra_error_when_the_check_imports_outside_the_copy(tmp_path):
    """An explicitly selected external import does not load the mutated copy."""
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    pkg = repo / "src" / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("")
    mod = pkg / "mod.py"
    mod.write_text("def f(x):\n    return 0\n")
    (repo / ".gitignore").write_text(".venv/\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "base"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    mod.write_text("def f(x):\n    if x > 0:\n        return 1\n    return 0\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "guard"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    use_copy = "import pkg.mod as m; assert m.f(1) == 1"
    use_external = f"import sys; sys.path.insert(0, {str(repo / 'src')!r}); {use_copy}"

    def probe(out, check):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-291b93", "--base", base,
             "--head-tree", tree, "--output", str(out), "--file", "src/pkg/mod.py", "--",
             sys.executable, "-c", check],
            cwd=repo, env=env, text=True, capture_output=True,
        )

    out = tmp_path / "outside-receipt.json"
    r = probe(out, use_external)
    assert r.returncode == 1, r.stderr
    doc = json.loads(out.read_text())
    assert [o["result"] for o in doc["outcomes"]] == ["infra_error"]
    assert doc["schema"] == 3
    rationale = doc["outcomes"][0]["rationale"]
    assert "src/pkg/mod.py" in rationale and "editable install" in rationale and "PYTHONPATH" in rationale
    [canary] = doc["canaries"]
    assert (canary["file"], canary["result"], canary["exit_code"]) == ("src/pkg/mod.py", "not_loaded", 0)
    assert canary["elapsed_s"] >= 0
    problems = fg.check_stochastic_receipt(doc, root=ROOT)
    assert not any("survived" in p for p in problems), problems
    assert mod.read_text().startswith("def f(x):\n    if x > 0:")
    doc["disposition"] = "deferred_with_reason: the check imports the original source"
    assert fg.check_stochastic_receipt(doc, root=ROOT) == []

    # The report's workaround: the copy's src first on the import path loads the copy.
    out_ok = tmp_path / "copy-receipt.json"
    r_ok = probe(out_ok, use_copy)
    assert (r_ok.returncode, r_ok.stdout.strip()) == (0, "ok"), r_ok.stderr
    doc_ok = json.loads(out_ok.read_text())
    assert [o["result"] for o in doc_ok["outcomes"]] == ["killed"]
    assert [(c["file"], c["result"]) for c in doc_ok["canaries"]] == [("src/pkg/mod.py", "loaded")]
    assert doc_ok["canaries"][0]["exit_code"] != 0
    assert fg.check_stochastic_receipt(doc_ok, root=ROOT) == []


@pytest.mark.parametrize("program", ["covered", "relative", "bare", "external", "ignored", "missing", "excluded"])
def test_probe_records_launch_without_inheriting_ambient_environment(tmp_path, program):
    repo = tmp_path / "actual" / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / ".gitignore").write_text(".venv/\nignored/\n")
    (repo / "mod.py").write_text("def f(x):\n    if x:\n        return 1\n    return 0\n")
    (repo / "src").mkdir()
    (repo / "src/data").touch()
    alias = tmp_path / "alias"
    alias.symlink_to(repo.parent, target_is_directory=True)
    venv = repo / ".venv"
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)],
                   cwd=repo, env=env, check=True)
    covered = repo / "bin"
    covered.mkdir()
    (covered / "probe-check").write_text(
        f"#!{sys.executable}\nimport mod\nassert mod.f(True) == 1\n")
    (covered / "probe-check").chmod(0o755)
    ignored = repo / "ignored"
    ignored.mkdir()
    (ignored / "probe-check").write_text("#!/bin/sh\nexit 7\n")
    (ignored / "probe-check").chmod(0o755)
    (repo / "tasks").mkdir()
    (repo / "tasks/probe-check").symlink_to(ignored / "probe-check")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    _git_out(["rm", "-r", "--cached", "tasks"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    cache = tmp_path / "warm cache"
    cache.mkdir()
    env.update(AMBIENT_SENTINEL="fixture-only", UV_CACHE_DIR=str(cache), PYTHONPATH="/ambient/only",
               PATH=os.pathsep.join([str(ignored), str(alias / "repo/bin"), env["PATH"]]))
    expected = {
        "covered": str(alias / "repo/bin/probe-check"), "relative": "bin/probe-check", "bare": "probe-check",
        "external": str(alias / "repo/.venv/bin/python"), "ignored": ".venv/bin/python",
        "missing": str(repo / "bin/missing"), "excluded": str(repo / "tasks/probe-check"),
    }[program]
    argv = [expected]
    if program in {"external", "ignored"}:
        check = (
            "import os, sys, mod; "
            f"assert os.path.realpath(sys.prefix) == {str(venv)!r}; "
            "assert 'AMBIENT_SENTINEL' not in os.environ and '/ambient/only' not in sys.path; "
            "assert os.environ['UV_OFFLINE'] == '1' and os.environ['UV_PYTHON_DOWNLOADS'] == 'never'; "
            "assert mod.f(True) == 1"
        )
        argv.extend(["-c", check])
    output = tmp_path / "launch.json"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba",
         "--base", base, "--head-tree", tree, "--output", str(output), "--no-git-diff", "--file", "mod.py",
         "--disposition", "deferred_with_reason: unresolved fixture command",
         *(["--uv-cache-dir", str(cache)] if program == "external" else []), "--", *argv],
        cwd=repo, env=env, text=True, capture_output=True,
    )
    assert output.is_file(), (result.stdout, result.stderr)
    doc = json.loads(output.read_text())
    assert doc["schema"] == 3 and fg.check_stochastic_receipt(doc) == []
    assert doc["command"] == argv
    execution = doc["execution"]
    assert execution["verified_tree"] == tree
    assert execution["runner"]["source_sha256"] == hashlib.sha256(SCRIPT.read_bytes()).hexdigest()
    phase = execution["phases"][1]
    launch = phase["launch"]
    assert launch["env"]["PATH"].split(":")[0] == "$COPY/bin"
    assert launch["env"]["PYTHONPATH"] == "$COPY:$COPY/src"
    assert all(key not in launch["env"] for key in ["AMBIENT_SENTINEL", "GIT_DIR"])
    resolved = launch["resolution"]
    if program in {"ignored", "missing", "excluded"}:
        assert phase["child"] is None and phase["result"] == "infra_error"
        assert "error" in resolved
        return
    assert result.returncode == 0 and doc["outcomes"][0]["result"] == "killed", doc["outcomes"][0]
    assert phase["child"]["exit_code"] == 0
    if program == "external":
        assert resolved["invocation"] == expected
        assert resolved["target"] == str(Path(expected).resolve())
        assert resolved["origin"] == "external"
        assert launch["env"]["UV_CACHE_DIR"] == str(cache)
    else:
        assert resolved["invocation"] == "$COPY/bin/probe-check"
        assert resolved["target"] == resolved["invocation"]
        assert resolved["origin"] == "copy"
        assert "UV_CACHE_DIR" not in launch["env"]
    assert resolved["sha256"] == hashlib.sha256(
        Path(expected if program == "external" else covered / "probe-check").read_bytes()).hexdigest()


def test_probe_timing_links_an_early_timeout_to_unstarted_mutants(tmp_path, monkeypatch):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    now = [80.0]
    monkeypatch.setattr(fg, "time", type("Clock", (), {"monotonic": staticmethod(lambda: now[0])}))
    calls = []

    def controlled_run(command, cwd, child_env, deadline, *, on_started):
        on_started(now[0], None)
        calls.append(round(deadline - now[0], 3))
        if len(calls) < 4:
            now[0] += 0.1
            return int(len(calls) != 1), "", "", 0.1, False
        duration = round(deadline - now[0], 3)
        now[0] = deadline
        return -9, "", "", duration, True

    monkeypatch.setattr(fg, "_run_bounded_command", controlled_run)
    receipt = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                           files=["a.py", "b.py"], diff_scope=False, max_seconds=1,
                           disposition="deferred_with_reason: fake check used the budget", command=["true"])
    assert calls == [1, 0.9, 0.8, 0.7]
    first, second = [p for p in receipt["execution"]["phases"] if p["kind"] == "mutant"]
    assert (first["remaining_s"], first["child"]["duration_s"], first["child"]["exit_code"]) == (0.7, 0.7, -9)
    assert (second["result"], second["blocker"], second["child"]) == ("blocked", "deadline", None)
    assert fg.check_stochastic_receipt(receipt) == []


def test_probe_invalid_explicit_cache_blocks_baseline(tmp_path, monkeypatch):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    receipt = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                           files=["a.py"], diff_scope=False, uv_cache_dir=tmp_path / "missing",
                           disposition="deferred_with_reason: cache absent", command=["true"])
    baseline = receipt["execution"]["phases"][1]
    assert baseline["child"] is None and baseline["result"] == "infra_error"
    assert "--uv-cache-dir" in receipt["outcomes"][0]["rationale"]
    assert fg.check_stochastic_receipt(receipt) == []


def test_probe_publishes_receipt_atomically_on_write_failure(tmp_path, monkeypatch):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    monkeypatch.chdir(repo)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    output = tmp_path / "previous.json"
    output.write_text("previous receipt")

    def disk_full(*args):
        raise OSError("replacement refused")

    monkeypatch.setattr(fg.os, "replace", disk_full)
    assert fg._run_probe_cli([
        "--task", "flows-209eba", "--base", base, "--head-tree", tree, "--output", str(output),
        "--file", "a.py", "--", sys.executable, "-c", "import a; assert a.f(1) == 1",
    ]) == 1
    assert output.read_text() == "previous receipt"
    assert list(tmp_path.glob(".previous.json.*")) == []


@pytest.mark.parametrize("mode", ["valid", "wrong_import", "caught", "missing_mapping", "missing_environment",
                                  "git_copy", "git_worktree", "git_worktree_test_file"])
def test_probe_protected_recipe_runs_copied_check_in_hydrated_worktree(tmp_path, mode):
    repo = tmp_path / "source"
    env = _init_isolated_git_repo(repo, tmp_path)
    env["AMBIENT_SENTINEL"] = "fixture-only"
    records = tmp_path / "records"
    (records / "tasks").mkdir(parents=True)
    (records / "tasks/.config.toml").write_text(
        'prefix = "fixture"\nstage = "pre-release"\n[checkout]\n'
        f'path = {json.dumps(str(repo))}\nkind = "detached"\n')
    registry = Path(env["XDG_CONFIG_HOME"]) / "tasks/projects.toml"
    registry.parent.mkdir()
    if mode != "missing_mapping":
        registry.write_text(f'[projects]\nfixture = {json.dumps(str(repo))}\n'
                            f'[records]\nfixture = {json.dumps(str(records))}\n')

    (repo / ".gitignore").write_text(".venv/\n")
    (repo / ".tt.toml").write_text('automatic_broad = false\nbroad_targets = ["test", "test-fast"]\n')
    tt = repo / "tt"
    shutil.copyfile(ROOT / "tools/tt", tt)
    tt.chmod(0o755)
    (repo / "justfile").write_text(
        "set positional-arguments\n"
        "one_cmd := 'test -x .venv/bin/python && PYTHONPATH=\"src:$PYTHONPATH\" .venv/bin/python'\n"
        'test-one +args:\n'
        "    ./tt test-one -- sh -c '{{one_cmd}} \"$@\"' test-one \"$@\"\n"
    )
    (repo / "src").mkdir()
    (repo / "src/guard.py").write_text("def value(flag):\n    if flag:\n        return 1\n    return 0\n")
    (repo / "checks").mkdir()
    (repo / "checks/check.py").write_text(
        "import os, pathlib, subprocess, sys\n"
        "if sys.argv[2].startswith('git'):\n"
        "    subprocess.run(['git', '-C', str(pathlib.Path(__file__).resolve().parent),\n"
        "                    'rev-parse', '--git-common-dir'], check=True)\n"
        "assert pathlib.Path(sys.prefix) == pathlib.Path.cwd() / '.venv'\n"
        "assert pathlib.Path(os.environ['HOME']).joinpath('.config/tasks/projects.toml').is_file()\n"
        f"assert os.environ['HOME'] != {env['HOME']!r}\n"
        "assert not pathlib.Path(sys.argv[1], '.venv').exists()\n"
        "assert 'AMBIENT_SENTINEL' not in os.environ\n"
        "assert os.environ['UV_OFFLINE'] == '1' and os.environ['UV_PYTHON_DOWNLOADS'] == 'never'\n"
        "assert pathlib.Path(os.environ['UV_CACHE_DIR']).is_dir()\n"
        "try:\n    import guard\n"
        "except RuntimeError:\n"
        "    if sys.argv[2] == 'caught':\n        sys.exit(0)\n"
        "    raise\n"
        "if sys.argv[2] != 'wrong_import':\n"
        "    assert pathlib.Path(guard.__file__).is_relative_to(pathlib.Path(sys.argv[1]))\n"
        "assert guard.value(True) == 1\n"
    )
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    worktree = tmp_path / "task worktree"
    _git_out(["worktree", "add", "-q", "--detach", str(worktree)], repo, env)
    assert Path(_git_out(["rev-parse", "--show-toplevel"], worktree, env)) == worktree
    assert Path(_git_out(["rev-parse", "--absolute-git-dir"], worktree, env)).is_relative_to(repo)
    if mode != "missing_environment":
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(worktree / ".venv")],
                       cwd=worktree, env=env, check=True)
    cache = tmp_path / "offline cache"
    cache.mkdir()
    wrapper = tmp_path / "protected.sh"
    command_override = (
        'export PROBE_COPY_SRC="$copy/src"\n'
        'one_cmd=$(just --evaluate one_cmd)\n'
        "one_cmd=$(printf '%s\\n' \"$one_cmd\" | sed 's/PYTHONPATH=\"src:/PYTHONPATH=\"$PROBE_COPY_SRC:/')\n"
        'set -- --set one_cmd "$one_cmd"\n'
    ) if mode != "wrong_import" else 'set --\n'
    check = "checks/check.py" if mode.startswith("git_worktree") else '"$copy/checks/check.py"'
    wrapper.write_text(
        'set -eu\n'
        'copy=$(cd .. && pwd)\n'
        f'cd {shlex.quote(str(worktree))}\n'
        'where=$(tasks where --json)\n'
        "project=$(printf '%s\\n' \"$where\" | python3 -c 'import json,sys; "
        "p=json.load(sys.stdin)[\"project\"] or {}; print(p.get(\"prefix\") if p.get(\"registered\") else \"\")')\n"
        'test "$project" = fixture || { echo "missing worktree registration for fixture" >&2; exit 4; }\n'
        'test -x .venv/bin/python || { echo "missing hydrated fixture environment" >&2; exit 4; }\n'
        + ('export PYTHONPATH="$copy/src"\n' if mode.startswith("git_worktree") else
           'export PYTHONPATH="$copy/src:$copy"\n')
        + command_override
        + f'exec just "$@" test-one {check} "$copy" {mode}\n'
    )
    output = tmp_path / "receipt.json"
    command = [
        sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba",
        "--base", _git_out(["rev-parse", "HEAD"], worktree, env),
        "--head-tree", _git_out(["write-tree"], worktree, env), "--no-git-diff",
        "--file", "checks/check.py" if mode == "git_worktree_test_file" else "src/guard.py", "--cwd", "checks", "--output", str(output),
        "--uv-cache-dir", str(cache), "--disposition", "deferred_with_reason: fixture failure",
        "--", "sh", str(wrapper),
    ]
    # just, tt and a venv per phase: past the default 10 s under host load.
    result = subprocess.run(command, cwd=worktree, env=env, text=True, capture_output=True, timeout=60)
    assert output.is_file(), (result.stdout, result.stderr)
    receipt = json.loads(output.read_text())
    assert fg.check_stochastic_receipt(receipt) == []
    baseline = receipt["execution"]["phases"][1]
    if mode == "git_worktree_test_file":
        assert baseline["result"] == "passed", receipt["outcomes"]
        assert [c["result"] for c in receipt["canaries"]] == ["not_loaded"]
        assert {o["result"] for o in receipt["outcomes"]} == {"infra_error"}
        return
    outcome, = receipt["outcomes"]
    if mode == "git_copy":
        assert baseline["result"] == "infra_error"
        assert "Unmutated baseline check failed" in outcome["rationale"]
        assert baseline["child"]["exit_code"] != 0
        return
    if mode in {"missing_mapping", "missing_environment"}:
        assert baseline["result"] == "infra_error"
        assert ("missing worktree registration" if mode == "missing_mapping" else
                "missing hydrated fixture environment") in outcome["rationale"]
        return
    assert receipt["execution"]["registration"]["root"] == str(repo)
    assert receipt["execution"]["registration"]["records"] == str(records)
    assert baseline["launch"]["env"]["UV_CACHE_DIR"] == str(cache)
    assert baseline["result"] == "passed", outcome
    if mode in {"valid", "git_worktree"}:
        assert (receipt["canaries"][0]["result"], outcome["result"]) == ("loaded", "killed")
    else:
        assert (receipt["canaries"][0]["result"], outcome["result"]) == ("not_loaded", "infra_error")


@pytest.mark.parametrize("program", ["./check", "./alias"])
def test_probe_can_exec_its_planted_executable_and_hash_the_bytes(tmp_path, program):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    original = f"#!{sys.executable}\nflag = True\nif flag:\n    raise SystemExit(0)\nraise AssertionError('guard')\n"
    (repo / "check").write_text(original)
    (repo / "check").chmod(0o755)
    (repo / "alias").symlink_to("check")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    output = tmp_path / "receipt.json"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba",
         "--base", _git_out(["rev-parse", "HEAD"], repo, env),
         "--head-tree", _git_out(["write-tree"], repo, env), "--file", "check",
         "--output", str(output), "--no-git-diff", "--", program],
        cwd=repo, env=env, text=True, capture_output=True,
    )
    assert result.returncode == 0, (result.stdout, json.loads(output.read_text())["outcomes"])
    doc = json.loads(output.read_text())
    assert [r["result"] for r in doc["outcomes"]] == ["killed"]
    phases = doc["execution"]["phases"]
    resolutions = [p["launch"]["resolution"] for p in phases[1:]]
    assert [r["invocation"] for r in resolutions] == ["$COPY/" + program[2:]] * 3
    assert [r["target"] for r in resolutions] == ["$COPY/check"] * 3
    assert len({r["sha256"] for r in resolutions}) == 3
    assert resolutions[-1]["sha256"] == hashlib.sha256(original.replace("if flag:", "if False:").encode()).hexdigest()


def test_probe_retains_child_exit_with_non_utf8_output_and_distinguishes_literal_argv(tmp_path, monkeypatch):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    source = "import sys; sys.stdout.buffer.write(bytes([255])); import a; assert a.f(1) == 1"
    command = [sys.executable, "-c", source, "$COPY/a.py", str(repo / "a.py")]
    doc = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                       files=["a.py"], diff_scope=False, command=command)
    assert doc["command"] == command
    _, baseline, canary, mutant = doc["execution"]["phases"]
    assert baseline["result"] == "passed"
    assert baseline["child"]["exit_code"] == 0 and mutant["child"]["exit_code"] == 1
    assert mutant["result"] == "killed" and canary["result"] == "loaded"
    assert baseline["launch"]["argv"][-2:] == ["$LITERAL:$COPY/a.py", "$COPY/a.py"]
    assert fg.check_stochastic_receipt(doc) == []


@pytest.mark.parametrize("operation", ["restore", "cleanup"])
def test_probe_bounds_restoration_and_phase_cleanup(tmp_path, monkeypatch, operation):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    if operation == "restore":
        replace = fg._replace_bytes

        def slow_restore(handle, data):
            if b"if x > 0:" in data and b"flow-probe canary" not in data:
                time.sleep(2.5)
            replace(handle, data)

        monkeypatch.setattr(fg, "_replace_bytes", slow_restore)
    else:
        remove = shutil.rmtree

        def slow_cleanup(path, *args, **kwargs):
            if Path(path).name.startswith("phase-"):
                time.sleep(2.5)
            return remove(path, *args, **kwargs)

        monkeypatch.setattr(shutil, "rmtree", slow_cleanup)
    started = time.monotonic()
    receipt = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                           files=["a.py"], diff_scope=False, max_seconds=1,
                           disposition="deferred_with_reason: controlled slow filesystem",
                           command=[sys.executable, "-c", "import a; assert a.f(1) == 1"])
    assert time.monotonic() - started < 2
    timed_out = next(p for p in receipt["execution"]["phases"] if p["result"] == "timeout")
    assert timed_out["stage"] == "verification" and timed_out["child"] is not None
    assert fg.check_stochastic_receipt(receipt) == []


def test_probe_discards_read_only_cache_without_following_symlink(tmp_path):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    external = tmp_path / "external"
    external.mkdir()
    (external / "keep").write_text("outside the copy")
    external.chmod(0o555)
    code = (
        "from pathlib import Path; import sys; "
        "cache = Path('cache'); cache.mkdir(); "
        "(cache / 'data').write_text('phase data'); "
        "(cache / 'external').symlink_to(sys.argv[1], target_is_directory=True); "
        "cache.chmod(0o555); import a; assert a.f(1) == 1"
    )
    output = tmp_path / "receipt.json"
    try:
        with tempfile.TemporaryDirectory(dir=tmp_path) as scratch:
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba", "--base", base,
                 "--head-tree", tree, "--no-git-diff", "--file", "a.py", "--output", str(output),
                 "--", sys.executable, "-c", code, str(external)],
                cwd=repo, env=dict(env, TMPDIR=scratch), capture_output=True, text=True,
            )
            assert result.returncode == 0 and output.is_file(), (result.stdout, result.stderr)
            receipt = json.loads(output.read_text())
            assert fg.check_stochastic_receipt(receipt) == []
            assert [o["result"] for o in receipt["outcomes"]] == ["killed"]
            assert list(Path(scratch).iterdir()) == []
        assert (external.stat().st_mode & 0o777) == 0o555
        assert (external / "keep").read_text() == "outside the copy"
    finally:
        external.chmod(0o755)


def test_probe_retains_phase_receipt_when_disposal_still_fails(tmp_path, monkeypatch, capsys):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    remove = shutil.rmtree

    def blocked(path, *args, **kwargs):
        if Path(path).name.startswith(("phase-", "flow-probe-")):
            raise OSError("fixture disposal failure")
        return remove(path, *args, **kwargs)

    monkeypatch.setattr(shutil, "rmtree", blocked)
    with tempfile.TemporaryDirectory(dir=tmp_path) as scratch:
        monkeypatch.setattr(tempfile, "tempdir", scratch)
        receipt = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                               files=["a.py"], diff_scope=False, command=["true"],
                               disposition="deferred_with_reason: scratch removal failed")
        _, baseline, _ = receipt["execution"]["phases"]
        assert (baseline["stage"], baseline["result"], baseline["child"]["exit_code"]) == (
            "verification", "infra_error", 0)
        assert "fixture disposal failure" in receipt["outcomes"][0]["rationale"]
        assert "scratch cleanup failed" in capsys.readouterr().err
        assert fg.check_stochastic_receipt(receipt) == []


def _two_file_guard_repo(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    for name in ("a.py", "b.py"):
        (repo / name).write_text("def f(x):\n    return 0\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "base"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    for name in ("a.py", "b.py"):
        (repo / name).write_text("def f(x):\n    if x > 0:\n        return 1\n    return 0\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "guards"], repo, env)
    return repo, env, base, _git_out(["write-tree"], repo, env)


def test_run_probe_canary_separates_a_file_the_check_does_not_cover(tmp_path):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    out = tmp_path / "receipt.json"
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-291b93", "--base", base,
         "--head-tree", tree, "--output", str(out), "--k", "2", "--",
         sys.executable, "-c", "import a; assert a.f(1) == 1"],
        cwd=repo, env=env, text=True, capture_output=True,
    )
    assert r.returncode == 1, r.stderr
    doc = json.loads(out.read_text())
    results = {o["location"]: o["result"] for o in doc["outcomes"]}
    assert results == {"a.py:2": "killed", "b.py:2": "infra_error"}
    # One canary per distinct file, in the order the chosen candidates name them.
    files = list(dict.fromkeys(cid.split(":", 1)[0] for cid in doc["chosen"]))
    assert [c["file"] for c in doc["canaries"]] == files
    assert {c["file"]: c["result"] for c in doc["canaries"]} == {"a.py": "loaded", "b.py": "not_loaded"}
    rationale = next(o["rationale"] for o in doc["outcomes"] if o["location"] == "b.py:2")
    assert "does not cover b.py" in rationale and "catches the load failure and exits 0" in rationale
    assert (repo / "a.py").read_text() == (repo / "b.py").read_text()


def test_run_probe_canary_timeout_times_out_its_candidates(tmp_path):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    out = tmp_path / "receipt.json"
    # The check survives a failed import by hanging: the canary exhausts the budget.
    check = "import time\ntry:\n    import a\nexcept RuntimeError:\n    time.sleep(30)\nassert a.f(1) == 1\n"
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-291b93", "--base", base,
         "--head-tree", tree, "--output", str(out), "--k", "2", "--timeout-s", "2", "--file", "a.py",
         "--", sys.executable, "-c", check],
        cwd=repo, env=env, text=True, capture_output=True, timeout=10,
    )
    assert r.returncode == 1, r.stderr
    doc = json.loads(out.read_text())
    assert [(c["file"], c["result"], c["exit_code"]) for c in doc["canaries"]] == [("a.py", "timeout", 124)]
    [outcome] = doc["outcomes"]
    assert (outcome["result"], outcome["rationale"]) == ("timeout", "Canary for a.py timed out before its candidates ran")
    assert doc["status"] == "incomplete"


def _three_guard_repo(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    mod = repo / "m.py"
    mod.write_text("def f(x):\n    return 0\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "base"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    mod.write_text("def f(x):\n    if x == 1:\n        return 1\n    if x == 2:\n        return 2\n"
                   "    if x == 3:\n        return 3\n    return 0\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "guards"], repo, env)
    return repo, env, base, _git_out(["write-tree"], repo, env)


@pytest.mark.parametrize(("exit_code", "diagnostic"), [
    (124, "wrapper"), (130, "SIGINT"), (137, "SIGKILL"), (143, "SIGTERM"),
])
def test_run_probe_counts_wrapper_exit_as_infra_not_a_kill(tmp_path, monkeypatch, exit_code, diagnostic):
    repo, env, base, tree = _three_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    # The first mutant reports a wrapper status promptly; later mutants exit 1.
    marker = tmp_path / "wrapper-expired"
    check = (f"import pathlib, sys, m\n"
             f"if (m.f(1), m.f(2), m.f(3)) != (1, 2, 3):\n"
             f"    marker = pathlib.Path({str(marker)!r})\n"
             f"    if not marker.exists():\n"
             f"        marker.write_text('1')\n"
             f"        sys.exit({exit_code})\n"
             f"    sys.exit(1)\n")
    receipt = fg.run_probe(task="flows-7913c8", base_commit=base, head_tree=tree, files=["m.py"],
                           command=[sys.executable, "-c", check], root=repo, max_seconds=30,
                           diff_scope=False)
    mutants = [p for p in receipt["execution"]["phases"] if p["kind"] == "mutant"]
    assert [(p["result"], p["child"]["exit_code"]) for p in mutants] == [
        ("infra_error", exit_code), ("killed", 1), ("killed", 1)]
    first, *later = receipt["outcomes"]
    assert (first["result"], first["exit_code"]) == ("infra_error", exit_code)
    assert f"exited {exit_code}" in first["rationale"] and diagnostic in first["rationale"]
    assert [(o["result"], o["exit_code"]) for o in later] == [("killed", 1), ("killed", 1)]
    # The probe's deadline still allows the remaining checks to run.
    assert all(p["blocker"] is None and p["result"] != "timeout" for p in receipt["execution"]["phases"])
    assert receipt["status"] == "incomplete"
    assert any("incomplete receipt requires disposition" in p for p in fg.check_stochastic_receipt(receipt))
    receipt["disposition"] = "retried_narrower: wrapper timeout raised above the check's run"
    assert fg.check_stochastic_receipt(receipt) == []


@pytest.mark.parametrize(("exit_code", "diagnostic"), [(124, "wrapper"), (143, "SIGTERM")])
def test_run_probe_canary_wrapper_exit_leaves_its_file_unjudged(tmp_path, monkeypatch, exit_code, diagnostic):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    check = f"import sys\ntry:\n    import a\nexcept RuntimeError:\n    sys.exit({exit_code})\nassert a.f(1) == 1\n"
    receipt = fg.run_probe(task="flows-7913c8", base_commit=base, head_tree=tree, files=["a.py"],
                           command=[sys.executable, "-c", check], root=repo, max_seconds=30,
                           diff_scope=False)
    assert [(c["file"], c["result"], c["exit_code"]) for c in receipt["canaries"]] == [
        ("a.py", "infra_error", exit_code)]
    [outcome] = receipt["outcomes"]
    assert (outcome["result"], outcome["exit_code"]) == ("infra_error", exit_code)
    assert f"exited {exit_code}" in outcome["rationale"] and diagnostic in outcome["rationale"]
    assert receipt["status"] == "incomplete"
    receipt["disposition"] = "deferred_with_reason: wrapper deadline expired during the canary"
    assert fg.check_stochastic_receipt(receipt) == []


@pytest.mark.parametrize(("exit_code", "diagnostic"), [(124, "wrapper"), (143, "SIGTERM")])
def test_run_probe_baseline_wrapper_exit_names_the_status(tmp_path, monkeypatch, exit_code, diagnostic):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    receipt = fg.run_probe(task="flows-7913c8", base_commit=base, head_tree=tree, files=["a.py"],
                           command=[sys.executable, "-c", f"raise SystemExit({exit_code})"], root=repo,
                           max_seconds=30, diff_scope=False)
    baseline = receipt["execution"]["phases"][1]
    assert (baseline["kind"], baseline["result"], baseline["child"]["exit_code"]) == (
        "baseline", "infra_error", exit_code)
    [outcome] = receipt["outcomes"]
    assert (outcome["result"], outcome["exit_code"]) == ("infra_error", exit_code)
    assert outcome["rationale"].startswith(f"Unmutated baseline check exited {exit_code}")
    assert diagnostic in outcome["rationale"]
    receipt["disposition"] = "deferred_with_reason: wrapper deadline expired during the baseline"
    assert fg.check_stochastic_receipt(receipt) == []


def test_canary_loads_before_any_statement_and_keeps_the_shebang(tmp_path):
    script = tmp_path / "tool"
    original = (b"#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n\"\"\"Doc.\"\"\"\nimport sys\n"
                b"def main():\n    return 0\nif __name__ == '__main__':\n    sys.exit(main())")
    script.write_bytes(original)
    blob = hashlib.sha1(f"blob {len(original)}\0".encode() + original).hexdigest()
    with fg._canary_probe_file(tmp_path, "tool", blob):
        planted = script.read_bytes()
        assert planted.startswith(b"#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n" + fg.PROBE_CANARY)
        # Run as a script, a trailing main guard would exit before an appended canary.
        ran = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
        assert ran.returncode == 1 and "flow-probe canary" in ran.stderr
    assert script.read_bytes() == original
    comments_only = tmp_path / "empty.py"
    comments_only.write_bytes(b"# nothing")
    blob = hashlib.sha1(b"blob 9\0# nothing").hexdigest()
    with fg._canary_probe_file(tmp_path, "empty.py", blob):
        assert comments_only.read_bytes() == b"# nothing\n" + fg.PROBE_CANARY
    assert comments_only.read_bytes() == b"# nothing"


def test_canary_and_mutation_refuse_a_copy_that_differs_from_the_covered_blob(tmp_path):
    target = tmp_path / "m.py"
    target.write_bytes(b"if x:\n    pass\n")
    stale = hashlib.sha1(b"blob 3\0old").hexdigest()
    candidate = {"file": "m.py", "blob": stale, "span": [1, 1], "mutated_text": "if False:\n"}
    for rewrite in (fg._canary_probe_file(tmp_path, "m.py", stale), fg._mutated_probe_file(tmp_path, candidate)):
        with pytest.raises(ValueError, match="probe target differs from covered blob: m.py"):
            with rewrite:
                pass
    assert target.read_bytes() == b"if x:\n    pass\n"


def test_check_receipt_requires_a_loaded_canary_and_accepts_schema_1(tmp_path, monkeypatch):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    receipt = fg.run_probe(task="flows-291b93", base_commit=base, head_tree=tree, files=["a.py"],
                           command=[sys.executable, "-c", "import a; assert a.f(1) == 1"],
                           root=repo, max_seconds=30, diff_scope=False)
    assert fg.check_stochastic_receipt(receipt) == []
    assert [c["result"] for c in receipt["canaries"]] == ["loaded"]

    # Historical schema contracts are independent of the new execution observations.
    receipt = {k: v for k, v in receipt.items() if k != "execution"}
    receipt["schema"] = 2

    def problems(**changes):
        return fg.check_stochastic_receipt({**receipt, **changes})

    canary = receipt["canaries"][0]
    assert problems(canaries=[{**canary, "result": "not_loaded", "exit_code": 0}]) == [
        "outcome 'a.py:2:x > 0': killed requires a loaded canary for 'a.py'"]
    assert problems(canaries=[]) == ["outcome 'a.py:2:x > 0': killed requires a loaded canary for 'a.py'"]
    assert "canary for 'a.py' recorded twice" in problems(canaries=[canary, canary])
    assert problems(canaries=[{**canary, "exit_code": 0}]) == ["canary for 'a.py': loaded requires a nonzero exit"]
    with_unloaded = [canary, {"file": "b.py", "result": "not_loaded", "exit_code": 1, "elapsed_s": 0.1}]
    assert "canary for 'b.py': not_loaded requires exit 0" in fg._canary_problems(
        with_unloaded, receipt["outcomes"] + [{**receipt["outcomes"][0], "location": "b.py:2",
                                               "result": "infra_error"}])
    assert problems(canaries=[canary, {**canary, "file": "b.py"}]) == [
        "canary for 'b.py' names no chosen candidate's file"]
    without = {k: v for k, v in receipt.items() if k != "canaries"}
    assert fg.check_stochastic_receipt({**without, "schema": 1}) == []
    assert fg.check_stochastic_receipt(without)[0].startswith("schema: 'canaries' is a required property")
    assert problems(schema=1)[0].startswith("schema: ")


def test_output_tail_is_bounded_by_lines_and_utf8_bytes():
    assert fg._output_tail("", "") == "(no output)"
    assert fg._output_tail("  \n", "\n") == "(no output)"
    assert fg._output_tail("first\n", "second\n") == "first | second"

    many = "".join(f"line {i}\n" for i in range(100))
    tail = fg._output_tail(many, "")
    parts = tail.split(" | ")
    assert len(parts) == fg.PROBE_OUTPUT_TAIL_LINES
    assert parts[-1] == "line 99"

    wide = "é" * 5000  # two UTF-8 bytes each, one line
    tail = fg._output_tail(wide, "")
    encoded = tail.encode("utf-8")
    assert len(encoded) <= fg.PROBE_OUTPUT_TAIL_BYTES
    assert tail.startswith("…")
    assert tail.endswith("é")
    encoded.decode("utf-8")  # no split character


def test_run_probe_enforces_probe_wide_deadline_and_reaps_descendants(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    mod = repo / "m.py"
    mod.write_text("def f(x):\n    return 0\n")
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, env=env, check=True)
    mod.write_text(
        "def f(x):\n"
        "    if x == 1:\n"
        "        return 1\n"
        "    if x == 2:\n"
        "        return 2\n"
        "    if x == 3:\n"
        "        return 3\n"
        "    return 0\n"
    )
    subprocess.run(["git", "add", "m.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "guards"], cwd=repo, env=env, check=True)
    base_sha = _git_out(["rev-parse", "HEAD~1"], repo, env)
    head_sha = _git_out(["write-tree"], repo, env)

    # 1. Three candidates with max_seconds=1 and a 2s sleep on mutant failure must finish in < 1.8s total
    # and must stop launching commands once the 1s deadline is exhausted (1 baseline + 1 mutant = 2 launches)
    invocations_file = tmp_path / "invocations.txt"
    check_3 = tmp_path / "check_3.py"
    check_3.write_text(
        f"import m, pathlib, time\n"
        f"with pathlib.Path({str(invocations_file)!r}).open('a') as fh:\n"
        f"    fh.write('run\\n')\n"
        f"if (m.f(1), m.f(2), m.f(3)) != (1, 2, 3):\n"
        f"    time.sleep(2.0)\n"
    )
    out_3 = tmp_path / "deadline-receipt.json"
    t0 = time.monotonic()
    r_3 = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-befffa",
            "--base",
            base_sha,
            "--head-tree",
            head_sha,
            "--output",
            str(out_3),
            "--k",
            "3",
            "--timeout-s",
            "1",
            "--file",
            "m.py",
            "--",
            sys.executable,
            str(check_3),
        ],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    elapsed = time.monotonic() - t0
    assert r_3.returncode == 1
    assert elapsed < 1.8, f"expected 1s probe-wide cap to finish in < 1.8s, took {elapsed:.2f}s"
    assert len(invocations_file.read_text().splitlines()) == 2
    doc_3 = json.loads(out_3.read_text())
    assert doc_3["status"] == "incomplete"
    assert [o["result"] for o in doc_3["outcomes"]] == ["timeout", "timeout", "timeout"]

    # 2. Check command spawning a child process must have its descendant killed before run-probe returns
    leaked_marker = tmp_path / "leaked_after_timeout"
    spawn_check = tmp_path / "spawn_check.py"
    spawn_check.write_text(
        f"import m, subprocess, sys, time\n"
        f"if (m.f(1), m.f(2), m.f(3)) != (1, 2, 3):\n"
        f"    p = subprocess.Popen([sys.executable, '-c', 'import pathlib, time; time.sleep(1.5); pathlib.Path({str(leaked_marker)!r}).write_text(\"leaked\")'])\n"
        f"    p.wait()\n"
    )
    out_desc = tmp_path / "descendant-receipt.json"
    subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-befffa",
            "--base",
            base_sha,
            "--head-tree",
            head_sha,
            "--output",
            str(out_desc),
            "--k",
            "1",
            "--timeout-s",
            "1",
            "--file",
            "m.py",
            "--",
            sys.executable,
            str(spawn_check),
        ],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    time.sleep(0.8)
    assert not leaked_marker.exists(), "timed-out check descendant continued running and wrote marker after timeout"


def test_enumerate_and_run_probe_fail_on_invalid_git_base_instead_of_widening_scope(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    mod = repo / "mod.py"
    mod.write_text("def f(x):\n    if x > 0:\n        return 1\n    return 0\n")
    subprocess.run(["git", "add", "mod.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "c1"], cwd=repo, env=env, check=True)
    c1 = _git_out(["rev-parse", "HEAD"], repo, env)

    # Commit 2 modifies only a comment
    mod.write_text("def f(x):\n    if x > 0:\n        return 1\n    # comment only\n    return 0\n")
    subprocess.run(["git", "add", "mod.py"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "c2"], cwd=repo, env=env, check=True)
    c2 = _git_out(["write-tree"], repo, env)

    assert fg.enumerate_guard_mutations(["mod.py"], root=repo, base_commit=c1, head_tree=c2) == []
    with pytest.raises(ValueError, match="git rev-parse"):
        fg.enumerate_guard_mutations(["mod.py"], root=repo, base_commit="9" * 40, head_tree=c2)

    bad_out = tmp_path / "bad-base-receipt.json"
    r_bad = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-5960ce",
            "--base",
            "9" * 40,
            "--head-tree",
            c2,
            "--output",
            str(bad_out),
            "--file",
            "mod.py",
            "--",
            sys.executable,
            "-c",
            "import mod; assert mod.f(1) == 1",
        ],
        cwd=repo,
        env=env,
        text=True,
        capture_output=True,
    )
    assert r_bad.returncode == 1
    assert "git rev-parse" in r_bad.stderr
    assert not bad_out.exists()








# --- record-retro ------------------------------------------------------------

SELF_REPORT = "self-report only; session transcript not yet cross-checked"


def retro_entry(text="[verified] seeded guard mutations before review — caught an untested branch",
                task="ai-000001", at="2026-11-06T12:00:00Z"):
    """One entry as `retros --json` emits it."""
    return {"project": task.split("-")[0], "task": task, "date": at[:10], "at": at,
            "title": "T", "text": text, "step": None}


def sidecar(flow_dir: Path, step: str) -> dict:
    return json.loads((flow_dir / "steps" / f"{step}.json").read_text())


NOW = "2026-11-08T01:00:00Z"


def test_record_retro_helped_self_report_appends_an_observation_assessment(task_flow):
    before = sidecar(task_flow, "verified")
    entry = retro_entry()
    rid = fg.record_retro(entry, "helped", "claude-code/claude-opus-5-5",
                          flow_dir=task_flow, now=NOW)
    after = sidecar(task_flow, "verified")
    assert after["incidents"] == before["incidents"]
    assert after["assessments"][:-1] == before["assessments"]
    asmt = after["assessments"][-1]
    assert asmt["id"] == rid and rid.startswith("asmt:retro-ai-000001-")
    assert (asmt["kind"], asmt["result"]["mode"]) == ("effectiveness", "observation")
    assert asmt["subject"] == {"binding": "revision", "id": after["id"],
                               "prose_sha256": None, "contract_sha256": None}
    assert asmt["assessor"] == {"label": "claude-code/claude-opus-5-5", "session": None}
    assert asmt["recorded_at"] == NOW
    assert SELF_REPORT in asmt["limitations"]
    assert "the retro note does not record which step revision was in effect" in asmt["limitations"]
    (case,) = asmt["result"]["cases"]
    assert (case["executed_at"], case["intervention"]) == (entry["at"], entry["text"])
    (src_id,) = asmt["evidence"]
    src = next(s for s in after["sources"] if s["id"] == src_id)
    assert src["locator"]["kind"] == "git" and "ai-000001" in src["locator"]["reference"]
    assert src["sha256"] == hashlib.sha256(entry["text"].encode()).hexdigest()
    assert check.problems(task_flow) == []


def test_record_retro_hurt_with_a_session_appends_a_verified_incident(task_flow):
    before = sidecar(task_flow, "closed")
    entry = retro_entry("[closed] committed before the index check — a half-staged file landed")
    rid = fg.record_retro(entry, "hurt", "codex/gpt-6", sessions=["claude-code:abc123"],
                          observed="the transcript shows the commit before fingerprint --index",
                          flow_dir=task_flow, now=NOW)
    after = sidecar(task_flow, "closed")
    assert after["assessments"] == before["assessments"]
    inc = after["incidents"][-1]
    assert inc["id"] == rid and rid.startswith("inc:retro-ai-000001-")
    assert inc["status"] == "recorded"
    assert inc["rationale"] == "the transcript shows the commit before fingerprint --index"
    kinds = {next(s for s in after["sources"] if s["id"] == e)["locator"]["kind"] for e in inc["evidence"]}
    assert kinds == {"git", "session"}
    assert check.problems(task_flow) == []


def test_record_retro_session_verified_assessment_drops_the_self_report_limit(task_flow):
    fg.record_retro(retro_entry(), "helped", "a", sessions=["claude-code:abc123"],
                    observed="one clean review round followed", flow_dir=task_flow,
                    now=NOW)
    asmt = sidecar(task_flow, "verified")["assessments"][-1]
    assert SELF_REPORT not in asmt["limitations"]
    assert asmt["result"]["cases"][0]["observations"] == "one clean review round followed"
    assert asmt["context"]["harness"]["name"] == "claude-code"


def test_record_retro_refuses_and_leaves_the_sidecar_unchanged(task_flow):
    path = task_flow / "steps" / "verified.json"
    fg.record_retro(retro_entry(), "helped", "a", flow_dir=task_flow, now=NOW)
    recorded = path.read_text()
    refusals = [
        (dict(retro_entry()), {}, "already recorded"),
        (retro_entry("no tag here"), {}, "no [<step>] tag"),
        (retro_entry("[bogus] unknown step"), {}, "not a node"),
        (retro_entry("[verified] other"), {"step": "closed"}, "tagged [verified]"),
        (retro_entry("[verified] other"), {"sessions": ["claude-code:x"]}, "--session and --observed"),
        (retro_entry("[verified] other"), {"observed": "saw it"}, "--session and --observed"),
    ]
    for entry, kwargs, expect in refusals:
        with pytest.raises(ValueError, match=re.escape(expect)):
            fg.record_retro(entry, "helped", "a", flow_dir=task_flow, now=NOW, **kwargs)
        assert path.read_text() == recorded
    with pytest.raises(ValueError, match="outcome"):
        fg.record_retro(retro_entry("[verified] x"), "meh", "a", flow_dir=task_flow, now=NOW)


def test_record_retro_attributes_an_untagged_retro_by_step(task_flow):
    rid = fg.record_retro(retro_entry("probes before review caught a branch"), "helped", "a",
                          step="verified", flow_dir=task_flow, now=NOW)
    assert sidecar(task_flow, "verified")["assessments"][-1]["id"] == rid


def test_record_retro_refuses_a_sidecar_that_already_fails_check(task_flow):
    fragment = task_flow / "nodes" / "captured.md"
    fragment.write_text(fragment.read_text() + "\nA changed capture rule.\n")
    path = task_flow / "steps" / "captured.json"
    before = path.read_text()
    with pytest.raises(ValueError, match="prose_sha256"):
        fg.record_retro(retro_entry("[captured] x"), "helped", "a", flow_dir=task_flow,
                        now=NOW)
    assert path.read_text() == before


def test_cli_record_retro(task_flow, tmp_path, isolated_process_env):
    entry_path = tmp_path / "entry.json"
    entry_path.write_text(json.dumps(retro_entry()))
    args = [sys.executable, str(SCRIPT), "record-retro", "--flow", str(task_flow),
            "--entry", str(entry_path), "--helped", "--assessor", "a"]
    r = subprocess.run(args, cwd=tmp_path, env=isolated_process_env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().startswith("asmt:retro-ai-000001-")
    assert sidecar(task_flow, "verified")["assessments"][-1]["id"] == r.stdout.strip()
    r = subprocess.run(args, cwd=tmp_path, env=isolated_process_env)
    assert r.returncode == 1 and "already recorded" in r.stderr
    for bad in (["--entry", str(entry_path), "--assessor", "a"],
                ["--entry", str(entry_path), "--helped", "--hurt", "--assessor", "a"],
                ["--entry", str(entry_path), "--helped"],
                ["--helped", "--assessor", "a"]):
        r = subprocess.run([sys.executable, str(SCRIPT), "record-retro", "--flow", str(task_flow), *bad],
                           cwd=tmp_path, env=isolated_process_env)
        assert r.returncode == 2, bad


def test_record_retro_refuses_unverified_hurt_bad_sessions_and_malformed_entries(task_flow):
    steps = {p.name: p.read_text() for p in (task_flow / "steps").glob("*.json")}
    ok = retro_entry("[closed] committed early — a half-staged file landed")
    cases = [
        (ok, "hurt", {}, "--hurt needs --session and --observed"),
        (ok, "helped", {"sessions": ["abc123"], "observed": "saw"}, "<harness>:<id>"),
        (ok, "helped", {"sessions": ["claude-code:"], "observed": "saw"}, "<harness>:<id>"),
        ({"retros": [ok], "warnings": []}, "helped", {}, "one retros --json entry"),
        ([ok], "helped", {}, "one retros --json entry"),
        ({**ok, "at": 5}, "helped", {}, "one retros --json entry"),
    ]
    for entry, outcome, kwargs, expect in cases:
        with pytest.raises(ValueError, match=re.escape(expect)):
            fg.record_retro(entry, outcome, "a", flow_dir=task_flow, now=NOW, **kwargs)
    assert {p.name: p.read_text() for p in (task_flow / "steps").glob("*.json")} == steps


def test_record_retro_refuses_an_untagged_retro_already_recorded_on_another_step(task_flow):
    entry = retro_entry("probes before review caught a branch")
    fg.record_retro(entry, "helped", "a", step="verified", flow_dir=task_flow, now=NOW)
    closed = (task_flow / "steps" / "closed.json").read_text()
    with pytest.raises(ValueError, match="already recorded on verified.json"):
        fg.record_retro(entry, "helped", "a", step="closed", flow_dir=task_flow, now=NOW)
    assert (task_flow / "steps" / "closed.json").read_text() == closed


def test_record_retro_shares_one_session_source_and_names_no_harness_across_harnesses(task_flow):
    fg.record_retro(retro_entry(at="2026-11-06T12:00:00Z"), "helped", "a", sessions=["claude-code:s1"],
                    observed="saw one", flow_dir=task_flow, now=NOW)
    fg.record_retro(retro_entry(at="2026-11-06T13:00:00Z"), "helped", "a",
                    sessions=["claude-code:s1", "codex:t2"], observed="saw two",
                    flow_dir=task_flow, now=NOW)
    after = sidecar(task_flow, "verified")
    assert [s["id"] for s in after["sources"]].count("src:session-claude-code:s1") == 1
    harness = after["assessments"][-1]["context"]["harness"]
    assert harness["name"] is None and "more than one harness" in harness["reason"]


def test_cli_record_retro_reads_the_entry_from_stdin(task_flow, tmp_path, isolated_process_env):
    r = subprocess.run([sys.executable, str(SCRIPT), "record-retro", "--flow", str(task_flow),
                        "--entry", "-", "--helped", "--assessor", "a"],
                       cwd=tmp_path, env=isolated_process_env, input=json.dumps(retro_entry()))
    assert r.returncode == 0, r.stderr
    assert sidecar(task_flow, "verified")["assessments"][-1]["id"] == r.stdout.strip()


def test_record_retro_refuses_a_record_that_would_fail_check_or_a_conflicting_source(task_flow):
    path = task_flow / "steps" / "verified.json"
    before = path.read_text()
    with pytest.raises(ValueError, match="recorded sidecar would fail check"):
        fg.record_retro(retro_entry(), "helped", "", flow_dir=task_flow, now=NOW)
    assert path.read_text() == before
    fg.record_retro(retro_entry(), "helped", "a", flow_dir=task_flow, now=NOW)
    doc = json.loads(path.read_text())
    doc["assessments"].pop()  # the source stays behind, naming the original project
    path.write_text(json.dumps(doc))
    left = path.read_text()
    with pytest.raises(ValueError, match="names a different locator"):
        fg.record_retro({**retro_entry(), "project": "other"}, "helped", "a",
                        flow_dir=task_flow, now=NOW)
    assert path.read_text() == left


def test_record_retro_keeps_the_sidecar_mode_and_refuses_a_newline_in_a_session_key(task_flow):
    path = task_flow / "steps" / "verified.json"
    path.chmod(0o644)
    fg.record_retro(retro_entry(), "helped", "a", flow_dir=task_flow, now=NOW)
    assert path.stat().st_mode & 0o777 == 0o644
    with pytest.raises(ValueError, match=re.escape("<harness>:<id>")):
        fg.record_retro(retro_entry("[verified] other"), "helped", "a", sessions=["codex:t2\n"],
                        observed="saw", flow_dir=task_flow, now=NOW)


def test_record_retro_removes_its_temp_file_when_the_write_fails(task_flow, monkeypatch):
    before = sorted(p.name for p in (task_flow / "steps").iterdir())

    def fail(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(fg.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        fg.record_retro(retro_entry(), "helped", "a", flow_dir=task_flow, now=NOW)
    assert sorted(p.name for p in (task_flow / "steps").iterdir()) == before


def test_run_probe_selects_from_the_covered_tree_not_only_the_committed_range(tmp_path):
    """Only guards from covered regular blobs participate in the sample."""
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / ".gitignore").write_text("ignored.py\n")
    (repo / "edited.py").write_text("def f(x):\n    return 0\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, env=env, check=True)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    (repo / "edited.py").write_text("def f(x):\n    if x > 0:\n        return 1\n    return 0\n")
    (repo / "added.py").write_text("def g(x):\n    if x < 0:\n        return -1\n    return 0\n")
    (repo / "ignored.py").write_text("def h(x):\n    if x:\n        return 1\n    return 0\n")
    out = tmp_path / "receipt.json"
    (repo / "alias.py").symlink_to("added.py")
    subprocess.run(["git", "add", "-A"], cwd=repo, env=env, check=True)
    tree = _git_out(["write-tree"], repo, env)
    _git_out(["reset", "-q"], repo, env)
    # In-tree bookkeeping is outside this receipt. The baseline deliberately exits
    # before any mutation so that a selection regression is harmless.
    (repo / "tasks").mkdir()
    (repo / "tasks" / "bookkeeping.py").write_text((repo / "added.py").read_text())
    cmd = [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba", "--base", base,
           "--head-tree", tree, "--output", str(out), "--k", "8", "--", sys.executable, "-c", "exit(4)"]
    r = subprocess.run(
        cmd,
        cwd=repo, env=env, text=True, capture_output=True,
    )
    assert out.exists(), (r.returncode, r.stdout, r.stderr)
    candidates = json.loads(out.read_text())["pool"]["ordered_candidates"]
    assert candidates == ["added.py:2:x < 0", "edited.py:2:x > 0"], candidates
    out.unlink()
    (repo / "other.py").write_text("uncovered = True\n")
    r = subprocess.run(cmd, cwd=repo, env=env, text=True, capture_output=True)
    assert r.returncode == 1 and not out.exists(), "receipt must refuse a different covered tree"


@pytest.mark.parametrize("damage", ["none", "covered", "replace_plant"])
def test_probe_phases_start_clean_and_verify_the_final_mutant(tmp_path, damage):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / "mod.py").write_text("def f(x):\n    if x:\n        return 1\n    return 0\n")
    (repo / ".gitignore").write_text("stray\nignored\n")
    (repo / "input.txt").write_text("original")
    (repo / "ignored").touch()
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    output = tmp_path / "receipt.json"
    check = tmp_path / "check.py"
    check.write_text(
        "from pathlib import Path\n"
        "assert not Path('stray').exists(), 'state leaked from another phase'\n"
        "assert not Path('ignored').exists(), 'ignored source was copied'\n"
        "Path('stray').touch()\n"
        "import mod\n"
        "if mod.f(True) == 0:\n"
        + {"none": "", "covered": "    Path('input.txt').write_text('changed')\n",
           "replace_plant": "    p = Path('mod.py'); data = p.read_bytes(); p.unlink(); p.write_bytes(data)\n"}[damage]
        + "    raise AssertionError('mutant failed')\n"
    )
    command = [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba",
               "--base", base, "--head-tree", tree, "--no-git-diff", "--file", "mod.py",
               "--output", str(output), "--disposition", "deferred_with_reason: test corruption",
               "--", sys.executable, str(check)]
    result = subprocess.run(command, cwd=repo, env=env, text=True, capture_output=True)
    assert output.exists(), result.stderr
    outcome, = json.loads(output.read_text())["outcomes"]
    assert outcome["result"] == ("killed" if damage == "none" else "infra_error"), outcome
    assert outcome["exit_code"] == 1
    if damage != "none":
        assert "integrity" in outcome["rationale"]


def test_probe_materializes_literal_blob_and_ignores_replacement_refs(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / "mod.py").write_text("def f(x):\n    if x:\n        return 1\n    return 0\n")
    data = repo / "data.txt"
    data.write_text("$Format:%H$\n")
    (repo / ".gitattributes").write_text("data.txt text eol=lf export-subst\n")
    (repo / "alias").symlink_to("data.txt")
    prog = repo / "tool"
    prog.write_text("#!/bin/sh\nexit 0\n")
    prog.chmod(0o755)
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    substitute = tmp_path / "substitute"
    substitute.write_text("replacement")
    replacement = _git_out(["hash-object", "-w", str(substitute)], repo, env)
    _git_out(["replace", f"{base}:data.txt", replacement], repo, env)
    data.write_bytes(b"$Format:%H$\r\n")
    # Neither the checkout representation nor the replacement is the pinned blob.
    check = (
        "from pathlib import Path; import os; "
        "assert Path('alias').is_symlink() and Path('alias').read_bytes() == b'$Format:%H$\\n'; "
        "assert os.access('tool', os.X_OK); import mod; assert mod.f(True) == 1"
    )
    output = tmp_path / "receipt.json"
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba",
         "--base", base, "--head-tree", tree, "--no-git-diff", "--file", "mod.py",
         "--output", str(output), "--", sys.executable, "-c", check],
        cwd=repo, env=env, text=True, capture_output=True,
    )
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert [o["result"] for o in json.loads(output.read_text())["outcomes"]] == ["killed"]


def test_probe_records_an_operational_failure_before_tree_verification(tmp_path, monkeypatch):
    repo, env, base, tree = _two_file_guard_repo(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    def unavailable(_repo):
        raise fg.state_command.WhereError("tasks where failed: fixture registry unavailable")

    monkeypatch.setattr(fg.state_command, "project_at", unavailable)
    receipt = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                           files=["a.py"], diff_scope=False, command=["true"],
                           disposition="deferred_with_reason: fixture registry unavailable")
    assert receipt["head_tree"] == tree and receipt["execution"]["verified_tree"] is None
    assert receipt["chosen"] == [] and receipt["pool"] is None
    assert receipt["execution"]["phases"][0]["result"] == "infra_error"
    assert receipt["preparation_error"]["stage"] == "fingerprint"
    assert "fixture registry unavailable" in receipt["preparation_error"]["detail"]
    assert fg.check_stochastic_receipt(receipt) == []


def test_probe_missing_promisor_blob_does_not_fetch_or_launch(tmp_path, monkeypatch):
    origin = tmp_path / "origin"
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(origin, tmp_path)
    missing_marker = tmp_path / "contact"
    upload_pack = tmp_path / "upload-pack"
    upload_pack.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(missing_marker))}\nexit 1\n")
    upload_pack.chmod(0o755)
    (origin / "data").write_text("local pin input")
    _git_out(["add", "-A"], origin, env)
    _git_out(["commit", "-qm", "pin"], origin, env)
    _init_isolated_git_repo(repo, tmp_path)
    (repo / "mod.py").write_text("if x: pass\n")
    _git_out(["-c", "protocol.file.allow=always", "submodule", "add", "-q", str(origin), "sub"], repo, env)
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    sub = repo / "sub"
    oid = _git_out(["rev-parse", "HEAD:data"], sub, env)
    storage = Path(_git_out(["rev-parse", "--absolute-git-dir"], sub, env)) / "objects"
    # Remove a loose object from the fixture clone, not from the origin.
    (storage / oid[:2] / oid[2:]).unlink()
    _git_out(["config", "remote.origin.url", origin.as_uri()], sub, env)
    _git_out(["config", "remote.origin.promisor", "true"], sub, env)
    _git_out(["config", "remote.origin.uploadpack", str(upload_pack)], sub, env)
    missing = subprocess.run(["git", "--no-lazy-fetch", "cat-file", "-e", oid], cwd=sub, env=env)
    assert missing.returncode != 0
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    objects = ["--no-lazy-fetch", "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"]
    before = tmp_path / "after-fingerprint"
    original = fg.probe_source.materialize

    def observe(*args):
        before.write_text(_git_out(objects, sub, env))
        return original(*args)

    monkeypatch.setattr(fg.probe_source, "materialize", observe)
    launched = tmp_path / "launched"
    receipt = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                           files=["mod.py"], diff_scope=False,
                           disposition="deferred_with_reason: local submodule object unavailable",
                           command=[sys.executable, "-c", f"from pathlib import Path; Path({str(launched)!r}).touch()"])
    assert receipt["execution"]["verified_tree"] == tree
    assert receipt["execution"]["phases"][0]["stage"] == "materialization"
    assert "git cat-file failed" in receipt["outcomes"][0]["rationale"]
    assert fg.check_stochastic_receipt(receipt) == []
    assert not missing_marker.exists() and not launched.exists()
    assert before.read_text() == _git_out(objects, sub, env)


@pytest.mark.parametrize("layout", ["ordinary", "linked", "submodule"])
def test_run_probe_refuses_when_baseline_changes_other_covered_input(tmp_path, layout):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / "mod.py").write_text("def f(x):\n    if x:\n        return 1\n")
    input_path = Path("input.txt")
    source = repo
    if layout == "submodule":
        child = _init_isolated_git_repo(tmp_path / "child", tmp_path)
        origin = tmp_path / "child"
        (origin / input_path).write_text("baseline")
        _git_out(["add", "-A"], origin, child)
        _git_out(["commit", "-qm", "child"], origin, child)
        _git_out(["-c", "protocol.file.allow=always", "submodule", "add", "-q", str(origin), "sub"], repo, env)
        source = repo / "sub"
        input_path = Path("sub/input.txt")
    else:
        (repo / input_path).write_text("baseline")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    if layout == "linked":
        checkout = tmp_path / "linked"
        _git_out(["worktree", "add", "-q", "--detach", str(checkout)], repo, env)
        repo = checkout
    # Generate the pinned objects before recording the source store inventory.
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    objects = ["cat-file", "--batch-all-objects", "--batch-check=%(objectname)"]
    before = _git_out(objects, source, env)
    out = tmp_path / "receipt.json"
    command = [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba",
               "--base", base, "--head-tree", tree,
               "--no-git-diff", "--file", "mod.py", "--output", str(out),
               "--", sys.executable, "-c", f"from pathlib import Path; Path({str(input_path)!r}).write_text('changed')"]
    # A caller can enter with repository overrides from a Git hook. The
    # verifier and its commands must still operate on this checkout's copy.
    probe_env = dict(env, GIT_INDEX_FILE=str(tmp_path / "unused-index"),
                     GIT_DIR=str(tmp_path / "unused-git"), GIT_OBJECT_DIRECTORY=str(tmp_path / "unused-objects"))
    result = subprocess.run(command, cwd=repo, env=probe_env, text=True, capture_output=True)
    assert result.returncode == 1 and out.is_file(), (result.stdout, result.stderr)
    receipt = json.loads(out.read_text())
    assert receipt["status"] == "incomplete"
    assert receipt["outcomes"][0]["result"] == "infra_error"
    assert receipt["outcomes"][0]["exit_code"] == 0
    assert "integrity" in receipt["outcomes"][0]["rationale"]
    assert (repo / input_path).read_text() == "baseline"
    assert _git_out(objects, source, env) == before


def test_run_probe_times_out_copy_verification_once_for_remaining_candidates(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / "mod.py").write_text("if a: pass\nif b: pass\nif c: pass\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    starts = tmp_path / "verification-starts"
    finished = tmp_path / "verification-finished"

    def slow_verification(*_args):
        with starts.open("a") as log:
            log.write("start\n")
        subprocess.run([sys.executable, "-c",
                        "import pathlib,sys,time; time.sleep(2); pathlib.Path(sys.argv[1]).touch()",
                        str(finished)], env=env, check=True)

    monkeypatch.setattr(fg.probe_source, "verify_copy", slow_verification)
    receipt = fg.run_probe(task="flows-209eba", base_commit=base, head_tree=tree, root=repo,
                           files=["mod.py"], diff_scope=False, max_seconds=1,
                           command=[sys.executable, "-c", "pass"])
    assert [o["result"] for o in receipt["outcomes"]] == ["timeout"] * 3
    baseline = receipt["execution"]["phases"][1]
    assert (baseline["stage"], baseline["result"], baseline["child"]["exit_code"]) == ("verification", "timeout", 0)
    assert starts.read_text().splitlines() == ["start"]
    time.sleep(1.5)
    assert not finished.exists()


@pytest.mark.parametrize("phase", ["enumeration", "fingerprint", "copy"])
def test_preparation_shares_probe_deadline(phase, tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    path = repo / "mod.py"
    path.write_text("value = 1\n" if phase == "fingerprint" else "if ready: pass\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    if phase == "enumeration":
        owner, name = fg, "enumerate_guard_mutations"
    elif phase == "fingerprint":
        owner, name = fg.state_command, "fingerprint"
    else:
        owner, name = fg.probe_source, "materialize"
    original = getattr(owner, name)
    completed = tmp_path / "late-child"

    def slow(*args, **kwargs):
        subprocess.run([sys.executable, "-c",
                        "import pathlib,sys,time; time.sleep(2.5); pathlib.Path(sys.argv[1]).touch()",
                        str(completed)], env=env, check=True)
        return original(*args, **kwargs)

    monkeypatch.setattr(owner, name, slow)
    started = time.monotonic()
    receipt = fg.run_probe(task="flows-b494f6", base_commit=base, head_tree=tree, files=["mod.py"],
                           command=["true"], root=repo, max_seconds=1, diff_scope=False)
    assert time.monotonic() - started < 2, phase
    assert receipt["status"] == "incomplete"
    assert any("disposition" in e for e in fg.check_stochastic_receipt(receipt))
    receipt["disposition"] = "deferred_with_reason: deterministic cases cover the change"
    assert fg.check_stochastic_receipt(receipt) == []
    if phase == "copy":
        assert [o["result"] for o in receipt["outcomes"]] == ["timeout"]
    else:
        assert receipt["preparation_timeout"] == phase
        assert receipt["pool"] is None and receipt["selection"] is None
        assert receipt["chosen"] == receipt["outcomes"] == []
        assert receipt["budget"]["effective_k"] is None
        assert fg.check_stochastic_receipt({**receipt, "status": "not-applicable"})
    time.sleep(max(0, started + 2.7 - time.monotonic()))
    assert not completed.exists()
