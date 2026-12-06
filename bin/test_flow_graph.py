import copy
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
import time
from pathlib import Path


import pytest

pytestmark = pytest.mark.usefixtures("isolated_process_env")

SCRIPT = Path(__file__).with_name("flow-graph")
loader = importlib.machinery.SourceFileLoader("flow_graph", str(SCRIPT))
spec = importlib.util.spec_from_loader("flow_graph", loader)
fg = importlib.util.module_from_spec(spec)
sys.modules["flow_graph"] = fg
loader.exec_module(fg)
FS = fg.gate_state
ROOT = Path(__file__).resolve().parents[1]
GRAPH = json.loads((ROOT / "flow" / "graph.json").read_text())
# The native flow: a core read for every task and a planned reference.
CORE_SKILL = "skills/flow/SKILL.md"
PLANNED_SKILL = "skills/flow/planned.md"
PLANNED_STEPS = {"designed", "planned"}


def test_committed_graph_checks_clean():
    assert fg.problems(GRAPH, FS) == []


def test_graph_md_equals_render():
    assert (ROOT / "flow" / "graph.md").read_text() == fg.render(GRAPH)


def edge(g, frm, to):
    return next(e for e in g["edges"] if e["from"] == frm and e["to"] == to)


def mutate_human_judge_to_model(g):
    edge(g, "scoped", "designed")["judge"] = "model"


def mutate_remove_a_path_edge(g):
    g["edges"].remove(edge(g, "scoped", "implementing"))


def mutate_retarget_back_edge(g):
    g["back_edges"][0]["to"] = "designed"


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
def test_check_rejects_each_mutation(mutate, expect):
    g = copy.deepcopy(GRAPH)
    mutate(g)
    found = fg.problems(g, FS)
    assert any(expect in p for p in found), found


def test_check_rejects_a_record_that_disagrees_with_derived():
    g = copy.deepcopy(GRAPH)
    edge(g, "planned", "implementing")["record"] = {"note": "x", "example": "gate: implementing w"}
    assert any("derived=True with record" in p for p in fg.problems(g, FS))


def test_check_rejects_an_unknown_contract():
    g = copy.deepcopy(GRAPH)
    edge(g, "scoped", "designed")["closes_on"] = "message:nope"
    assert any("no schema file" in p for p in fg.problems(g, FS))


def test_check_reports_schema_violations():
    g = copy.deepcopy(GRAPH)
    g["steps"][0]["status"] = ["sideways"]
    assert any(p.startswith("schema:") for p in fg.problems(g, FS))


def test_render_filters_by_path():
    direct = fg.render(GRAPH, path="direct")
    assert "designed" not in direct.split("flowchart", 1)[1].split("%% back edges")[0]
    assert "scoped -->|model, artifact| implementing" in direct


# --- the planned-child route: a child-only variant of implementing → verified ---------------

def child_variant(g):
    return edge(g, "implementing", "verified")["variants"][0]


def test_the_review_edge_carries_the_planned_child_variant_and_keeps_its_reviewer():
    review = edge(GRAPH, "implementing", "verified")
    assert (review["judge"], review["closes_on"]) == ("reviewer", "document:review-record")
    variant, = review["variants"]
    assert (variant["id"], variant["path"], variant["judge"], variant["closes_on"]) == (
        "deferred-review", "planned-step", "model", "artifact")
    assert variant["obligation"] == {"kind": "parent_review", "from": "implementing", "to": "verified",
                                     "closes_on": "document:review-record"}
    parsed = FS.parse_note(variant["record"]["example"])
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
def test_check_rejects_each_child_variant_mutation(mutate, expect):
    g = copy.deepcopy(GRAPH)
    mutate(g)
    found = fg.problems(g, FS)
    assert any(expect in p for p in found), found


def test_render_shows_the_child_variant_on_the_planned_path_only():
    line = "implementing -->|planned-step deferred-review: model, artifact| verified"
    assert line in fg.render(GRAPH, path="planned")
    assert line not in fg.render(GRAPH, path="direct")


def test_cli_check_and_render(tmp_path):
    r = subprocess.run([sys.executable, str(SCRIPT), "check"], cwd=ROOT, text=True, capture_output=True)
    assert (r.returncode, r.stdout.strip()) == (0, "ok"), r.stderr
    bad = tmp_path / "graph.json"
    g = copy.deepcopy(GRAPH)
    mutate_human_judge_to_model(g)
    bad.write_text(json.dumps(g))
    r = subprocess.run([sys.executable, str(SCRIPT), "check", "--graph", str(bad)], cwd=ROOT, text=True, capture_output=True)
    assert r.returncode == 1 and "human-judged edges are" in r.stdout
    r = subprocess.run([sys.executable, str(SCRIPT), "render"], cwd=ROOT, text=True, capture_output=True)
    assert r.stdout == (ROOT / "flow" / "graph.md").read_text()
    r = subprocess.run([sys.executable, str(SCRIPT), "bogus"], cwd=ROOT, text=True, capture_output=True)
    assert r.returncode == 2


def test_scan_step_markers_and_contract_sha256_literals():
    # Positive test with literal single-prefix marker independent of implementation regex
    sample = (
        "<!-- step:scoped atom:4a91c0e28b1447d09f3c1208e5a7b601 begin -->\n"
        "Scoped step body.\n"
        "<!-- step:scoped atom:4a91c0e28b1447d09f3c1208e5a7b601 end -->\n"
    )
    markers, errs = fg.scan_step_markers(sample)
    assert errs == []
    assert markers == {
        "scoped": {
            "atom_id": "atom:4a91c0e28b1447d09f3c1208e5a7b601",
            "text": "Scoped step body.\n",
            "sha256": "44a2c55c23215397a074f5c00f97de9dad3e6276e78f725ee856b38e9f11ea95",
        }
    }

    # Doubled atom:atom: prefix must be rejected as a malformed marker
    doubled = sample.replace("atom:4a91c0", "atom:atom:4a91c0")
    _, errs_doubled = fg.scan_step_markers(doubled)
    assert any("marker" in e for e in errs_doubled)

    # Independently computed digest for non-ASCII payload (em-dash, ellipsis, arrow) under ensure_ascii=False
    non_ascii_graph = {
        "steps": [{"id": "scoped", "produces": "spec | worktree"}],
        "edges": [{"from": "scoped", "to": "designed", "note": "gate: designed <ref> — revision: …"}],
        "back_edges": [{"from": "scoped", "to": "captured", "why": "scoped → captured"}],
    }
    got_hash = fg.contract_sha256(non_ascii_graph, "scoped")
    assert got_hash == "03d349d4659a16c8ca881be1e82e3c08d9bf11b10d6970d4449e955f3fa4cb52"
    assert got_hash != "12e73ff41a046b7390e1a00f07671ab221e65baeb4cb08e9e752544a4c60955d"


def test_committed_graph_is_schema_v2_and_sidecars_match():
    assert GRAPH["schema"] == 2
    for s in GRAPH["steps"]:
        file = PLANNED_SKILL if s["id"] in PLANNED_STEPS else CORE_SKILL
        assert s["prose_ref"] == {"file": file, "marker": f"step:{s['id']}"}
        sidecar_path = ROOT / "flow" / "steps" / f"{s['id']}.json"
        assert sidecar_path.is_file()
        sidecar = json.loads(sidecar_path.read_text())
        assert sidecar["id"] == s["atom_id"]
        assert sidecar["step_id"] == s["id"]
        assert sidecar["revisions"][-1]["contract_sha256"] == fg.contract_sha256(GRAPH, s["id"])


def test_check_rejects_marker_and_sidecar_mismatches(tmp_path):
    # Copy repo fixture subset into tmp_path
    for rel in (
        "flow/schemas/graph.schema.json",
        "flow/schemas/step-record.schema.json",
        "flow/schemas/gate-question.schema.json",
        "flow/schemas/review-record.schema.json",
        "flow/graph.json",
        CORE_SKILL,
        PLANNED_SKILL,
    ):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text((ROOT / rel).read_text())
    (tmp_path / "flow" / "steps").mkdir(parents=True, exist_ok=True)
    for p in (ROOT / "flow" / "steps").glob("*.json"):
        (tmp_path / "flow" / "steps" / p.name).write_text(p.read_text())
    g = json.loads((tmp_path / "flow" / "graph.json").read_text())
    assert fg.problems(g, FS, root=tmp_path) == []

    # 1. Duplicate atom_id across steps
    g_dup = copy.deepcopy(g)
    g_dup["steps"][1]["atom_id"] = g_dup["steps"][0]["atom_id"]
    assert any("duplicate atom_id" in p for p in fg.problems(g_dup, FS, root=tmp_path))

    # 2. Bind an event in captured.json to the exact initial (prose_sha256, contract_sha256) pair,
    # then edit prose inside step:captured: check fails until refresh_steps appends a new revision
    cap_path = tmp_path / "flow" / "steps" / "captured.json"
    cap_before = json.loads(cap_path.read_text())
    old_rev = copy.deepcopy(cap_before["revisions"][-1])
    cap_before["events"][0]["subject"]["prose_sha256"] = old_rev["prose_sha256"]
    cap_before["events"][0]["subject"]["contract_sha256"] = old_rev["contract_sha256"]
    cap_path.write_text(json.dumps(cap_before))
    assert fg.problems(g, FS, root=tmp_path) == []

    skill = tmp_path / "skills" / "flow" / "SKILL.md"
    orig_skill = skill.read_text()
    skill.write_text(orig_skill.replace("One task, a few states", "Changed prose inside marker"))
    assert any("prose_sha256" in p for p in fg.problems(g, FS, root=tmp_path))

    # 3. refresh_steps appends a new active revision, preserves old_rev and historical event subject,
    # restores clean check, and is idempotent when called again without changes
    fg.refresh_steps(tmp_path / "flow" / "graph.json", root=tmp_path)
    assert fg.problems(g, FS, root=tmp_path) == []
    cap_after = json.loads(cap_path.read_text())
    assert len(cap_after["revisions"]) == len(cap_before["revisions"]) + 1
    assert cap_after["revisions"][:-1] == cap_before["revisions"]
    assert cap_after["revisions"][-2] == old_rev
    assert cap_after["revisions"][-1]["prose_sha256"] != old_rev["prose_sha256"]

    assert cap_after["events"][0]["subject"]["prose_sha256"] == old_rev["prose_sha256"]
    assert cap_after["events"][0]["subject"]["contract_sha256"] == old_rev["contract_sha256"]
    fg.refresh_steps(tmp_path / "flow" / "graph.json", root=tmp_path)
    assert len(json.loads(cap_path.read_text())["revisions"]) == len(cap_after["revisions"])

    # 4. Unclosed single-prefix marker in SKILL.md fails check
    skill.write_text(orig_skill + "\n<!-- step:scoped atom:4a91c0e28b1447d09f3c1208e5a7b601 begin -->\n")
    assert any("marker" in p for p in fg.problems(g, FS, root=tmp_path))
    skill.write_text(orig_skill)
    cap_path.write_text(json.dumps(cap_before))

    # 5. Dangling source reference or non-retained subject hash in sidecar fails check
    sc_path = tmp_path / "flow" / "steps" / "verified.json"
    sc = json.loads(sc_path.read_text())
    sc["purpose"]["sources"].append("src:missing-source")
    sc_path.write_text(json.dumps(sc))
    assert any("src:missing-source" in p for p in fg.problems(g, FS, root=tmp_path))
    sc["purpose"]["sources"].pop()
    sc["events"][0]["subject"]["prose_sha256"] = "f" * 64
    sc_path.write_text(json.dumps(sc))
    assert any("non-retained" in p or "subject" in p for p in fg.problems(g, FS, root=tmp_path))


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


def test_skill_contains_embedded_templates():
    core, core_errs = fg.scan_step_markers((ROOT / CORE_SKILL).read_text())
    planned, planned_errs = fg.scan_step_markers((ROOT / PLANNED_SKILL).read_text())
    assert core_errs == [] and planned_errs == []
    assert set(core) == {"captured", "scoped", "implementing", "verified", "closed"}
    assert set(planned) == PLANNED_STEPS
    assert "### Builder Check Subagent Prompt" in planned["designed"]["text"]
    assert "### Plan Reviewer Subagent Prompt" in planned["designed"]["text"]
    assert "Closure Boundary Check" in planned["designed"]["text"]
    assert "Residual Scope Accounting" in planned["designed"]["text"]
    assert "### Implementer Subagent Prompt" in planned["planned"]["text"]
    assert "### Single-Subagent Batching Prompt" in planned["planned"]["text"]
    assert 'flow-state check <id> "$n"' in core["captured"]["text"]
    assert "`--dry-run`" in planned["designed"]["text"]
    assert "invalidated: <why>" in planned["planned"]["text"]
    runbook = (ROOT / "docs" / "runbooks" / "tracked-gate.md").read_text()
    assert 'flow-state" check "$id" "$note"' in runbook
    assert "Look for `scoped`" in runbook
    # The deferral reads the parent's recorded plan base, never a supplied ref
    assert "--defer-review" in planned["planned"]["text"] and "--defer-review" in core["verified"]["text"]
    assert "--defer-review --base" not in planned["planned"]["text"] + core["verified"]["text"]
    assert 'n="plan base: $(git -C .worktrees/<id> rev-parse HEAD) <full-base-ref>"' in planned["designed"]["text"]
    assert "tasks edit <id> --spec <path>" in planned["designed"]["text"]
    # The reviewer reads the covered tree, not the committed range
    assert "git diff <BASE_SHA> <TREE_F> --" in core["verified"]["text"]
    assert "git diff <PREV_REVIEWED_TREE> <TREE_F> --" in core["verified"]["text"]
    assert "### Fresh-Context Code Reviewer Prompt" in core["verified"]["text"]
    assert "Python" in core["verified"]["text"]
    assert "ast_if_guard_disable_v1" in core["verified"]["text"]
    assert "Non-Python changes use targeted manual breaks" in core["verified"]["text"]
    assert "(1 killed, 1 equivalent_or_redundant, pool e4c321dc)" in core["verified"]["text"]
    assert "retro: [<step>]" in core["closed"]["text"]
    # The core is read for every task: it stays under 15 KB (amendment flows-e1607f §2.3)
    assert len((ROOT / CORE_SKILL).read_bytes()) < 15_000


def test_planned_execution_uses_the_lore_workspace_procedure():
    """Supported planned execution names lore's workspace scripts at their steps instead of
    an inline copy of the setup script (lore tools/test_plan_workspace.py tests the scripts)."""
    text = fg.scan_step_markers((ROOT / PLANNED_SKILL).read_text())[0]["planned"]["text"]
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
            "--cwd",
            ".worktrees/flows-209eba",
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
    assert fg.check_stochastic_receipt(doc, root=ROOT) != []
    assert fg._is_infra_failure(-15, "") is True
    assert fg._is_infra_failure(4, "") is True
    assert fg._is_infra_failure(2, "ERROR collecting test_mod.py") is True
    assert fg._is_infra_failure(2, "FAIL: test_mod") is False
    assert fg._is_infra_failure(1, "FAILED test_mod.py::test_a") is False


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


def copy_step_fixture(root: Path) -> Path:
    """The graph, schemas, native skill and sidecars, copied so a write stays in root."""
    rels = ["flow/graph.json", CORE_SKILL, PLANNED_SKILL]
    rels += [str(p.relative_to(ROOT)) for d in ("flow/schemas", "flow/steps") for p in (ROOT / d).glob("*.json")]
    for rel in rels:
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text((ROOT / rel).read_text())
    return root / "flow" / "graph.json"


def retro_entry(text="[verified] seeded guard mutations before review — caught an untested branch",
                task="ai-000001", at="2026-11-06T12:00:00Z"):
    """One entry as `retros --json` emits it."""
    return {"project": task.split("-")[0], "task": task, "date": at[:10], "at": at,
            "title": "T", "text": text, "step": None}


def sidecar(root: Path, step: str) -> dict:
    return json.loads((root / "flow" / "steps" / f"{step}.json").read_text())


NOW = "2026-11-08T01:00:00Z"


def test_record_retro_helped_self_report_appends_an_observation_assessment(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    before = sidecar(tmp_path, "verified")
    entry = retro_entry()
    rid = fg.record_retro(entry, "helped", "claude-code/claude-opus-5-5",
                          graph_path=graph_path, root=tmp_path, now=NOW)
    after = sidecar(tmp_path, "verified")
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
    (case,) = asmt["result"]["cases"]
    assert (case["executed_at"], case["intervention"]) == (entry["at"], entry["text"])
    (src_id,) = asmt["evidence"]
    src = next(s for s in after["sources"] if s["id"] == src_id)
    assert src["locator"]["kind"] == "git" and "ai-000001" in src["locator"]["reference"]
    assert src["sha256"] == fg.hashlib.sha256(entry["text"].encode()).hexdigest()
    assert fg.problems(json.loads(graph_path.read_text()), FS, root=tmp_path) == []


def test_record_retro_hurt_with_a_session_appends_a_verified_incident(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    before = sidecar(tmp_path, "closed")
    entry = retro_entry("[closed] committed before the index check — a half-staged file landed")
    rid = fg.record_retro(entry, "hurt", "codex/gpt-6", sessions=["claude-code:abc123"],
                          observed="the transcript shows the commit before fingerprint --index",
                          graph_path=graph_path, root=tmp_path, now=NOW)
    after = sidecar(tmp_path, "closed")
    assert after["assessments"] == before["assessments"]
    inc = after["incidents"][-1]
    assert inc["id"] == rid and rid.startswith("inc:retro-ai-000001-")
    assert inc["status"] == "recorded"
    assert inc["rationale"] == "the transcript shows the commit before fingerprint --index"
    kinds = {next(s for s in after["sources"] if s["id"] == e)["locator"]["kind"] for e in inc["evidence"]}
    assert kinds == {"git", "session"}
    assert fg.problems(json.loads(graph_path.read_text()), FS, root=tmp_path) == []


def test_record_retro_session_verified_assessment_drops_the_self_report_limit(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    fg.record_retro(retro_entry(), "helped", "a", sessions=["claude-code:abc123"],
                    observed="one clean review round followed", graph_path=graph_path,
                    root=tmp_path, now=NOW)
    asmt = sidecar(tmp_path, "verified")["assessments"][-1]
    assert SELF_REPORT not in asmt["limitations"]
    assert asmt["result"]["cases"][0]["observations"] == "one clean review round followed"
    assert asmt["context"]["harness"]["name"] == "claude-code"


def test_record_retro_refuses_and_leaves_the_sidecar_unchanged(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    path = tmp_path / "flow" / "steps" / "verified.json"
    fg.record_retro(retro_entry(), "helped", "a", graph_path=graph_path, root=tmp_path, now=NOW)
    recorded = path.read_text()
    refusals = [
        (dict(retro_entry()), {}, "already recorded"),
        (retro_entry("no tag here"), {}, "no [<step>] tag"),
        (retro_entry("[bogus] unknown step"), {}, "not a step"),
        (retro_entry("[verified] other"), {"step": "closed"}, "tagged [verified]"),
        (retro_entry("[verified] other"), {"sessions": ["claude-code:x"]}, "--session and --observed"),
        (retro_entry("[verified] other"), {"observed": "saw it"}, "--session and --observed"),
    ]
    for entry, kwargs, expect in refusals:
        with pytest.raises(ValueError, match=re.escape(expect)):
            fg.record_retro(entry, "helped", "a", graph_path=graph_path, root=tmp_path, now=NOW, **kwargs)
        assert path.read_text() == recorded
    with pytest.raises(ValueError, match="outcome"):
        fg.record_retro(retro_entry("[verified] x"), "meh", "a", graph_path=graph_path, root=tmp_path, now=NOW)


def test_record_retro_attributes_an_untagged_retro_by_step(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    rid = fg.record_retro(retro_entry("probes before review caught a branch"), "helped", "a",
                          step="verified", graph_path=graph_path, root=tmp_path, now=NOW)
    assert sidecar(tmp_path, "verified")["assessments"][-1]["id"] == rid


def test_record_retro_refuses_a_sidecar_that_already_fails_check(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    skill = tmp_path / "skills" / "flow" / "SKILL.md"
    skill.write_text(skill.read_text().replace("One task, a few states", "Changed prose inside marker"))
    path = tmp_path / "flow" / "steps" / "captured.json"
    before = path.read_text()
    with pytest.raises(ValueError, match="prose_sha256"):
        fg.record_retro(retro_entry("[captured] x"), "helped", "a", graph_path=graph_path,
                        root=tmp_path, now=NOW)
    assert path.read_text() == before


def test_cli_record_retro(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    entry_path = tmp_path / "entry.json"
    entry_path.write_text(json.dumps(retro_entry()))
    args = [sys.executable, str(SCRIPT), "record-retro", "--graph", str(graph_path),
            "--entry", str(entry_path), "--helped", "--assessor", "a"]
    r = subprocess.run(args, cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip().startswith("asmt:retro-ai-000001-")
    assert sidecar(tmp_path, "verified")["assessments"][-1]["id"] == r.stdout.strip()
    r = subprocess.run(args, cwd=tmp_path)
    assert r.returncode == 1 and "already recorded" in r.stderr
    for bad in (["--entry", str(entry_path), "--assessor", "a"],
                ["--entry", str(entry_path), "--helped", "--hurt", "--assessor", "a"],
                ["--entry", str(entry_path), "--helped"],
                ["--helped", "--assessor", "a"]):
        r = subprocess.run([sys.executable, str(SCRIPT), "record-retro", "--graph", str(graph_path), *bad],
                           cwd=tmp_path)
        assert r.returncode == 2, bad


def test_record_retro_refuses_unverified_hurt_bad_sessions_and_malformed_entries(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    steps = {p.name: p.read_text() for p in (tmp_path / "flow" / "steps").glob("*.json")}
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
            fg.record_retro(entry, outcome, "a", graph_path=graph_path, root=tmp_path, now=NOW, **kwargs)
    assert {p.name: p.read_text() for p in (tmp_path / "flow" / "steps").glob("*.json")} == steps


def test_record_retro_refuses_an_untagged_retro_already_recorded_on_another_step(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    entry = retro_entry("probes before review caught a branch")
    fg.record_retro(entry, "helped", "a", step="verified", graph_path=graph_path, root=tmp_path, now=NOW)
    closed = (tmp_path / "flow" / "steps" / "closed.json").read_text()
    with pytest.raises(ValueError, match="already recorded on verified.json"):
        fg.record_retro(entry, "helped", "a", step="closed", graph_path=graph_path, root=tmp_path, now=NOW)
    assert (tmp_path / "flow" / "steps" / "closed.json").read_text() == closed


def test_record_retro_shares_one_session_source_and_names_no_harness_across_harnesses(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    fg.record_retro(retro_entry(at="2026-11-06T12:00:00Z"), "helped", "a", sessions=["claude-code:s1"],
                    observed="saw one", graph_path=graph_path, root=tmp_path, now=NOW)
    fg.record_retro(retro_entry(at="2026-11-06T13:00:00Z"), "helped", "a",
                    sessions=["claude-code:s1", "codex:t2"], observed="saw two",
                    graph_path=graph_path, root=tmp_path, now=NOW)
    after = sidecar(tmp_path, "verified")
    assert [s["id"] for s in after["sources"]].count("src:session-claude-code:s1") == 1
    harness = after["assessments"][-1]["context"]["harness"]
    assert harness["name"] is None and "more than one harness" in harness["reason"]


def test_cli_record_retro_reads_the_entry_from_stdin(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    r = subprocess.run([sys.executable, str(SCRIPT), "record-retro", "--graph", str(graph_path),
                        "--entry", "-", "--helped", "--assessor", "a"],
                       cwd=tmp_path, stdin=None, input=json.dumps(retro_entry()))
    assert r.returncode == 0, r.stderr
    assert sidecar(tmp_path, "verified")["assessments"][-1]["id"] == r.stdout.strip()


def test_record_retro_refuses_a_record_that_would_fail_check_or_a_conflicting_source(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    path = tmp_path / "flow" / "steps" / "verified.json"
    before = path.read_text()
    with pytest.raises(ValueError, match="recorded sidecar would fail check"):
        fg.record_retro(retro_entry(), "helped", "", graph_path=graph_path, root=tmp_path, now=NOW)
    assert path.read_text() == before
    fg.record_retro(retro_entry(), "helped", "a", graph_path=graph_path, root=tmp_path, now=NOW)
    doc = json.loads(path.read_text())
    doc["assessments"].pop()  # the source stays behind, naming the original project
    path.write_text(json.dumps(doc))
    left = path.read_text()
    with pytest.raises(ValueError, match="names a different locator"):
        fg.record_retro({**retro_entry(), "project": "other"}, "helped", "a",
                        graph_path=graph_path, root=tmp_path, now=NOW)
    assert path.read_text() == left


def test_record_retro_keeps_the_sidecar_mode_and_refuses_a_newline_in_a_session_key(tmp_path):
    graph_path = copy_step_fixture(tmp_path)
    path = tmp_path / "flow" / "steps" / "verified.json"
    path.chmod(0o644)
    fg.record_retro(retro_entry(), "helped", "a", graph_path=graph_path, root=tmp_path, now=NOW)
    assert path.stat().st_mode & 0o777 == 0o644
    with pytest.raises(ValueError, match=re.escape("<harness>:<id>")):
        fg.record_retro(retro_entry("[verified] other"), "helped", "a", sessions=["codex:t2\n"],
                        observed="saw", graph_path=graph_path, root=tmp_path, now=NOW)


def test_record_retro_removes_its_temp_file_when_the_write_fails(tmp_path, monkeypatch):
    graph_path = copy_step_fixture(tmp_path)
    before = sorted(p.name for p in (tmp_path / "flow" / "steps").iterdir())

    def fail(*_args):
        raise OSError("disk full")
    monkeypatch.setattr(fg.os, "replace", fail)
    with pytest.raises(OSError, match="disk full"):
        fg.record_retro(retro_entry(), "helped", "a", graph_path=graph_path, root=tmp_path, now=NOW)
    assert sorted(p.name for p in (tmp_path / "flow" / "steps").iterdir()) == before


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
    assert result.returncode == 1 and "copy does not match" in result.stderr
    assert not out.exists()
    assert (repo / input_path).read_text() == "baseline"
    assert _git_out(objects, source, env) == before


def test_run_probe_times_out_copy_verification_once_for_remaining_candidates(tmp_path):
    repo = tmp_path / "repo"
    env = _init_isolated_git_repo(repo, tmp_path)
    (repo / "mod.py").write_text("if a: pass\nif b: pass\nif c: pass\n")
    _git_out(["add", "-A"], repo, env)
    _git_out(["commit", "-qm", "fixture"], repo, env)
    base = _git_out(["rev-parse", "HEAD"], repo, env)
    tree = _git_out(["write-tree"], repo, env)
    # A slow Git read in verification after the baseline. Its child would record
    # completion if it survived past the remaining budget.
    git = shutil.which("git", path=env["PATH"])
    assert git
    wrappers = tmp_path / "commands"
    wrappers.mkdir()
    wrapper = wrappers / "git"
    baseline = tmp_path / "baseline"
    starts = tmp_path / "verification-starts"
    finished = tmp_path / "verification-finished"
    wrapper.write_text(
        "#!/bin/sh\n"
        f"if test -e {shlex.quote(str(baseline))}; then\n"
        f"  echo start >> {shlex.quote(str(starts))}\n"
        f"  (sleep 2; touch {shlex.quote(str(finished))}) &\n"
        "  wait\n"
        "fi\n"
        f'exec {shlex.quote(git)} "$@"\n'
    )
    wrapper.chmod(0o755)
    out = tmp_path / "timeout.json"
    command = [sys.executable, str(SCRIPT), "run-probe", "--task", "flows-209eba",
               "--base", base, "--head-tree", tree, "--file", "mod.py", "--no-git-diff",
               "--timeout-s", "1", "--output", str(out), "--",
               sys.executable, "-c", f"from pathlib import Path; Path({str(baseline)!r}).touch()"]
    result = subprocess.run(command, cwd=repo, env={**env, "PATH": str(wrappers) + os.pathsep + env["PATH"]},
                            text=True, capture_output=True, timeout=5)
    assert result.returncode == 1 and out.is_file(), result.stderr
    assert [o["result"] for o in json.loads(out.read_text())["outcomes"]] == ["timeout"] * 3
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
        owner, name = shutil, "copytree"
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
