import copy
import importlib.machinery
import importlib.util
import json
import os
import re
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
FS = fg.load_flow_state()
ROOT = Path(__file__).resolve().parents[1]
GRAPH = json.loads((ROOT / "flow" / "graph.json").read_text())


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
        assert s["prose_ref"] == {"file": "skills/flow/SKILL.prospective.md", "marker": f"step:{s['id']}"}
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
        "skills/flow/SKILL.prospective.md",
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

    skill = tmp_path / "skills" / "flow" / "SKILL.prospective.md"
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

    # 4. Unclosed single-prefix marker in SKILL.prospective.md fails check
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
    assert FS.check_note(note) == (0, "gate verified")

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


def test_prospective_skill_contains_embedded_templates_and_keeps_live_skill_unchanged():
    text = (ROOT / "skills" / "flow" / "SKILL.prospective.md").read_text()
    markers, errs = fg.scan_step_markers(text)
    assert errs == []
    assert "### Builder Check Subagent Prompt" in markers["scoped"]["text"]
    assert "### Plan Reviewer Subagent Prompt" in markers["designed"]["text"]
    assert "Closure Boundary Check" in markers["designed"]["text"]
    assert "Residual Scope Accounting" in markers["designed"]["text"]
    assert "### Implementer Subagent Prompt" in markers["implementing"]["text"]
    assert "### Single-Subagent Batching Prompt" in markers["implementing"]["text"]
    assert "### Fresh-Context Code Reviewer Prompt" in markers["verified"]["text"]
    assert "e4c321dc71ce90be5766ed91b24e4c8ca14d7aabb6e52fc0c2774193cebc7e0c" in markers["verified"]["text"]
    assert "(1 killed, 1 equivalent_or_redundant, pool e4c321dc)" in markers["verified"]["text"]
    assert "retro: [<step>]" in markers["closed"]["text"]
    # Live skills/flow/SKILL.md must remain untouched
    r = subprocess.run(["git", "diff", "HEAD", "--", "skills/flow/SKILL.md"], cwd=ROOT, text=True, capture_output=True)
    assert r.stdout == ""


def test_prospective_skill_workspace_setup_creation_reuse_and_collision(tmp_path):
    text = (ROOT / "skills" / "flow" / "SKILL.prospective.md").read_text()
    markers, _ = fg.scan_step_markers(text)
    m = re.search(r"```sh\n(# Workspace setup and reuse.*?)```", markers["planned"]["text"], re.S)
    assert m is not None, "missing workspace setup shell block in step:planned"
    script = m.group(1)

    plan_dir = tmp_path / "real_plans"
    plan_dir.mkdir()
    plan_file = plan_dir / "plan.md"
    plan_file.write_text("# Plan\n")
    symlink_dir = tmp_path / "link_plans"
    symlink_dir.symlink_to(plan_dir)
    other_plan = plan_dir / "other.md"
    other_plan.write_text("# Other\n")

    ws = tmp_path / "ws"
    env = {"PATH": "/usr/bin:/bin"}

    # 1. Creation on empty workspace succeeds and writes physical PLAN_REAL
    r1 = subprocess.run(
        ["/bin/bash", "-euo", "pipefail", "-c", script],
        env={**env, "WORKSPACE": str(ws), "PLAN": str(plan_file)},
        text=True,
        capture_output=True,
    )
    assert r1.returncode == 0, r1.stderr
    assert (ws / "plan-path").read_text().strip() == str(plan_file.resolve())
    # Simulate task completion and ruling entries in progress.md
    with (ws / "progress.md").open("a") as f:
        f.write("Task 1: complete (abc1234..def5678)\nRuling: R1 — keep schema strict; Why: safety; Cost: none\n")
    saved_ledger = (ws / "progress.md").read_text()

    # 2. Reuse via symlinked plan path succeeds and preserves progress.md byte-for-byte
    r2 = subprocess.run(
        ["/bin/bash", "-euo", "pipefail", "-c", script],
        env={**env, "WORKSPACE": str(ws), "PLAN": str(symlink_dir / "plan.md")},
        text=True,
        capture_output=True,
    )
    assert r2.returncode == 0, r2.stderr
    assert (ws / "progress.md").read_text() == saved_ledger

    # 3. Reuse with a different plan path fails with exit 2 and leaves progress.md untouched
    r3 = subprocess.run(
        ["/bin/bash", "-euo", "pipefail", "-c", script],
        env={**env, "WORKSPACE": str(ws), "PLAN": str(other_plan)},
        text=True,
        capture_output=True,
    )
    assert r3.returncode == 2
    assert (ws / "progress.md").read_text() == saved_ledger

    # 4. Occupied workspace without plan-path fails with exit 2 and preserves existing file
    ws_occ = tmp_path / "ws_occ"
    ws_occ.mkdir()
    (ws_occ / "stray.txt").write_text("keep me\n")
    r4 = subprocess.run(
        ["/bin/bash", "-euo", "pipefail", "-c", script],
        env={**env, "WORKSPACE": str(ws_occ), "PLAN": str(plan_file)},
        text=True,
        capture_output=True,
    )
    assert r4.returncode == 2
    assert (ws_occ / "stray.txt").read_text() == "keep me\n"
    assert not (ws_occ / "plan-path").exists()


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

    cands = fg.enumerate_guard_mutations(["mod.py", "README.md"], root=repo)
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
    base_sha = "1" * 40
    tree_sha = "2" * 40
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
    empty_out = tmp_path / "empty-receipt.json"
    r_empty = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            "a" * 40,
            "--head-tree",
            "b" * 40,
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
    surv_out = tmp_path / "surv-receipt.json"
    r_surv = subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "run-probe",
            "--task",
            "flows-209eba",
            "--base",
            "a" * 40,
            "--head-tree",
            "b" * 40,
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
            "a" * 40,
            "--head-tree",
            "b" * 40,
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
            "a" * 40,
            "--head-tree",
            "b" * 40,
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
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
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
    head_sha = _git_out(["rev-parse", "HEAD"], repo, env)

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
        [sys.executable, "-c", "import m; assert m.f(True) == 1"],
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
    head_sha = _git_out(["rev-parse", "HEAD"], repo, env)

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
    head_sha = _git_out(["rev-parse", "HEAD"], repo, env)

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
    c2 = _git_out(["rev-parse", "HEAD"], repo, env)

    assert fg.enumerate_guard_mutations(["mod.py"], root=repo, base_commit=c1) == []
    with pytest.raises(ValueError, match="git diff"):
        fg.enumerate_guard_mutations(["mod.py"], root=repo, base_commit="9" * 40)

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
    assert "git diff" in r_bad.stderr
    assert not bad_out.exists()








# --- record-retro ------------------------------------------------------------

SELF_REPORT = "self-report only; session transcript not yet cross-checked"


def copy_step_fixture(root: Path) -> Path:
    """The graph, schemas, prospective skill and sidecars, copied so a write stays in root."""
    rels = ["flow/graph.json", "skills/flow/SKILL.prospective.md"]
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
    skill = tmp_path / "skills" / "flow" / "SKILL.prospective.md"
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
