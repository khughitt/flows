import dataclasses
import json
import os
import re
from pathlib import Path

import pytest

from flows import gate_state
from flows.commands import state as flow_state

pytestmark = pytest.mark.usefixtures("isolated_process_env")

SCRIPT = Path(__file__).with_name("flow-state")


def record(status="todo", process=None, spec_link=None, plan=None, notes=(), **extra):
    task = {
        "id": "ai-000001", "title": "T", "status": status, "priority": 2,
        "process": process, "spec": spec_link, "plan": plan, "step": None,
        "parent": None, "notes": [
            {"at": f"2026-09-15T00:00:{i:02d}Z", "by": "main", "text": text}
            for i, text in enumerate(notes)
        ],
    }
    task.update(extra)
    return task


def test_gates_parses_state_and_detail_in_order():
    r = record(notes=["plain note", "gate: scoped — adopted", "gate: implementing .worktrees/x"])
    g = gate_state.gates(r)
    assert [x.state for x in g] == ["scoped", "implementing"]
    assert g[0].detail == "— adopted"
    assert g[1].at == "2026-09-15T00:00:02Z"
    assert [x.index for x in g] == [1, 2]


def test_gates_ignores_unknown_state_words():
    r = record(notes=["gate: reviewed by someone"])
    assert gate_state.gates(r) == []


def test_verified_tree_of_extracts_hash():
    g = gate_state.Gate("verified", "tree:" + "a" * 40 + " — pytest ok", "t")
    assert gate_state.verified_tree_of(g) == "a" * 40
    assert gate_state.verified_tree_of(gate_state.Gate("verified", "no hash", "t")) is None


CORPUS = Path(__file__).resolve().parents[1] / "flow" / "gate-notes.jsonl"


def corpus_cases():
    return [json.loads(line) for line in CORPUS.read_text().splitlines() if line.strip()]


@pytest.mark.parametrize("case", corpus_cases(), ids=lambda c: c["text"][:40])
def test_parse_note_matches_corpus(case):
    p = gate_state.parse_note(case["text"])
    assert p.kind == case["kind"]
    for key in ("state", "detail", "tree", "why"):
        if key in case:
            assert getattr(p, key) == case[key], key
    if "verdict" in case:
        if case["verdict"] is None:
            assert p.verdict is None
        else:
            v = case["verdict"]
            assert p.verdict is not None
            assert p.verdict.checks == v["checks"]
            assert [[f.severity, f.disposition, f.text] for f in p.verdict.findings] == v["findings"]
            assert p.verdict.reviewer == v["reviewer"]
            assert p.verdict.session == v["session"]
            assert p.verdict.deferred_to == v.get("deferred_to")
    if "binding" in case:
        if case["binding"] is None:
            assert p.binding is None
        else:
            assert p.binding is not None
            assert dataclasses.asdict(p.binding) == case["binding"]


def test_corpus_covers_every_kind_and_every_malformed_reason():
    kinds = {c["kind"] for c in corpus_cases()}
    assert kinds == {"gate", "not-a-gate", "malformed"}
    reasons = {c["why"].split(" ")[0] for c in corpus_cases() if c["kind"] == "malformed"}
    assert reasons == {"unknown", "tree", "missing", "duplicate", "finding", "empty", "important", "reviewer", "session", "revision", "message", "surface", "round", "deferred"}
    assert any(c["kind"] == "gate" and (c.get("verdict") or {}).get("deferred_to") for c in corpus_cases())


def test_gates_are_the_gate_kind_notes_only():
    r = record(notes=["gate: scoped", "gate: closed", "retro: x", "gate: verified tree:abc"])
    assert [g.state for g in gate_state.gates(r)] == ["scoped"]


def test_malformed_lists_index_state_and_reason():
    r = record(notes=["gate: scoped", "gate: closed", "gate: verified tree:abc — x"])
    assert gate_state.malformed(r) == [(1, None, "unknown state closed"), (2, "verified", "tree hash not 40 hex")]


def test_gate_carries_verdict():
    text = ("gate: verified tree:" + "a" * 40 +
            " — checks: pytest; review: minor deferred rename; reviewer: human")
    g = gate_state.gates(record(notes=[text]))[0]
    assert g.verdict.findings[0].disposition == "deferred"
    assert gate_state.verified_tree_of(g) == "a" * 40


U = "6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f"
TYPED = f"gate: designed docs/specs/x.md — revision: {'a' * 40}; message: {U}; surface: phone; round: spec 1"
TYPED_PLAN = f"gate: planned docs/plans/x.md — revision: {'b' * 40}; message: {U}; surface: cli; round: plan 2"


def test_parse_note_reads_a_typed_designed_detail():
    p = gate_state.parse_note(TYPED)
    assert (p.kind, p.state, p.tree) == ("gate", "designed", None)
    assert p.binding == gate_state.Binding("docs/specs/x.md", "a" * 40, U, "phone", "spec", 1)


def test_parse_note_reads_a_typed_planned_detail():
    p = gate_state.parse_note(TYPED_PLAN)
    assert p.binding == gate_state.Binding("docs/plans/x.md", "b" * 40, U, "cli", "plan", 2)


@pytest.mark.parametrize("text, why", [
    (f"gate: designed — revision: {'a' * 40}; message: {U}; surface: phone; round: spec 1", "missing artifact reference"),
    (f"gate: designed revision: {'a' * 40}; message: {U}; surface: phone; round: spec 1", "missing artifact reference"),
    (f"gate: designed revision:{'a' * 40}; message: {U}; surface: phone; round: spec 1", "missing artifact reference"),
    (f"gate: designed docs/x.md — revision: abc; message: {U}; surface: phone; round: spec 1", "revision not 40 hex"),
    (f"gate: designed docs/x.md — revision: {'a' * 40}; message: nope; surface: phone; round: spec 1", "message not a uuid"),
    (f"gate: designed docs/x.md — revision: {'a' * 40}; message: {U}; surface: fax; round: spec 1", "surface unknown"),
    (f"gate: designed docs/x.md — revision: {'a' * 40}; message: {U}; surface: phone; round: three", "round not <kind> <n>"),
    (f"gate: designed docs/x.md — revision: {'a' * 40}; message: {U}; surface: phone; round: plan 1", "round kind does not match the state"),
    (f"gate: designed docs/x.md — revision: {'a' * 40}; message: {U}; surface: phone", "missing field round"),
    (f"gate: designed docs/x.md — revision: {'a' * 40}; message: {U}; surface: phone; round: spec 1; extra: x", "unknown field extra"),
])
def test_typed_detail_malformed_reasons(text, why):
    p = gate_state.parse_note(text)
    assert (p.kind, p.state, p.why) == ("malformed", "designed", why)


def test_designed_detail_mentioning_revision_without_a_colon_is_free_text():
    p = gate_state.parse_note("gate: designed docs/x.md — reviewed, revision bumped")
    assert (p.kind, p.binding) == ("gate", None)


def test_leaf_designed_reports_its_binding():
    r = record("doing", process="planned", spec_link="docs/specs/x.md", notes=["gate: scoped", TYPED])
    d = gate_state.derive_leaf(r)
    assert (d.state, d.inconsistent, d.note) == ("designed", None, f"message:{U}, phone")
    assert flow_state.render({"state": d.state, "note": d.note, "inconsistent": None}) == f"designed (message:{U}, phone)"


def test_parent_planned_reports_its_binding():
    p = parent("doing", notes=["gate: scoped", "gate: designed p", TYPED_PLAN])
    d = gate_state.derive_parent(p, [child("ai-000002")])
    assert (d.state, d.note) == ("planned", f"message:{U}, cli")


@pytest.mark.parametrize("status", ["todo", "doing", "done", "blocked"])
def test_leaf_outside_without_gates(status):
    d = gate_state.derive_leaf(record(status=status))
    assert d == gate_state.Derivation("outside")


def test_leaf_idea_without_gates_is_captured():
    assert gate_state.derive_leaf(record(status="idea")).state == "captured"


def test_leaf_idea_with_gates_is_inconsistent():
    d = gate_state.derive_leaf(record(status="idea", process="direct", notes=["gate: scoped"]))
    assert d.state == "scoped" and "idea" in d.inconsistent


@pytest.mark.parametrize("status", ["todo", "doing", "blocked"])
def test_leaf_scoped_allows_claim(status):
    d = gate_state.derive_leaf(record(status=status, process="direct", notes=["gate: scoped"]))
    assert d == gate_state.Derivation("scoped")


def test_leaf_scoped_requires_process():
    d = gate_state.derive_leaf(record(process=None, notes=["gate: scoped"]))
    assert d.state == "scoped" and "process" in d.inconsistent


def test_leaf_designed_requires_spec_link():
    ok = record(status="doing", process="planned", spec_link="docs/specs/x.md",
                notes=["gate: scoped", "gate: designed docs/specs/x.md"])
    assert gate_state.derive_leaf(ok) == gate_state.Derivation("designed")
    missing = record(process="planned", notes=["gate: scoped", "gate: designed"])
    assert "spec" in gate_state.derive_leaf(missing).inconsistent


def test_leaf_planned_gate_is_inconsistent():
    d = gate_state.derive_leaf(record(process="planned", plan="docs/plans/x.md",
                                      notes=["gate: scoped", "gate: designed x", "gate: planned x"]))
    assert d.state == "planned" and "children" in d.inconsistent


def test_leaf_implementing_requires_doing():
    seq = ["gate: scoped", "gate: implementing .worktrees/x"]
    assert gate_state.derive_leaf(record(status="doing", process="direct", notes=seq)) == gate_state.Derivation("implementing")
    d = gate_state.derive_leaf(record(status="todo", process="direct", notes=seq))
    assert d.state == "implementing" and "todo" in d.inconsistent


def test_leaf_verified_carries_tree_and_requires_doing():
    f = "b" * 40
    seq = ["gate: scoped", "gate: implementing x", f"gate: verified tree:{f} — pytest ok"]
    d = gate_state.derive_leaf(record(status="doing", process="direct", notes=seq))
    assert d == gate_state.Derivation("verified", verified_tree=f, verdict="no verdict")
    no_tree = seq[:2] + ["gate: verified — pytest ok"]
    assert "tree" in gate_state.derive_leaf(record(status="doing", process="direct", notes=no_tree)).inconsistent


def test_leaf_closed_requires_verified_gate_and_retro():
    f = "c" * 40
    seq = ["gate: scoped", "gate: implementing x", f"gate: verified tree:{f}", "retro: fine"]
    d = gate_state.derive_leaf(record(status="done", process="direct", notes=seq))
    assert d == gate_state.Derivation("closed", verified_tree=f)
    no_retro = gate_state.derive_leaf(record(status="done", process="direct", notes=seq[:3]))
    assert no_retro.state == "closed" and "retro" in no_retro.inconsistent
    early = gate_state.derive_leaf(record(status="done", process="direct", notes=seq[:2]))
    assert early.state == "closed" and "implementing" in early.inconsistent
    no_tree = gate_state.derive_leaf(record(status="done", process="direct",
                                            notes=seq[:2] + ["gate: verified — ok", "retro: x"]))
    assert no_tree.state == "closed" and "tree" in no_tree.inconsistent
    retro_before = seq[:2] + ["retro: early", f"gate: verified tree:{f}"]
    stale = gate_state.derive_leaf(record(status="done", process="direct", notes=retro_before))
    assert stale.state == "closed" and "retro" in stale.inconsistent


def test_leaf_reclosed_after_reopen_needs_a_fresh_retro():
    f, g = "c" * 40, "9" * 40
    seq = ["gate: scoped", "gate: implementing x", f"gate: verified tree:{f}", "retro: first",
           f"gate: implementing — reopened: hook rewrote content, verified tree:{f}",
           f"gate: verified tree:{g}"]
    stale = gate_state.derive_leaf(record(status="done", process="direct", notes=seq))
    assert stale.state == "closed" and "retro" in stale.inconsistent
    fresh = gate_state.derive_leaf(record(status="done", process="direct", notes=seq + ["retro: second"]))
    assert fresh == gate_state.Derivation("closed", verified_tree=g)


def test_leaf_identical_verified_notes_in_one_second_still_need_a_fresh_retro():
    f = "c" * 40
    texts = ["gate: scoped", "gate: implementing x", f"gate: verified tree:{f}", "retro: first",
             f"gate: implementing — reopened: hook, verified tree:{f}", f"gate: verified tree:{f}"]
    r = record(status="done", process="direct", notes=texts)
    for n in r["notes"]:
        n["at"] = "2026-09-15T00:00:00Z"
    d = gate_state.derive_leaf(r)
    assert d.state == "closed" and "retro" in d.inconsistent


def test_leaf_invalidation_back_edge_returns_to_scoped():
    seq = ["gate: scoped", "gate: designed x", "gate: implementing x", "gate: scoped — invalidated: decision"]
    d = gate_state.derive_leaf(record(status="doing", process="planned", spec_link="x", notes=seq))
    assert d == gate_state.Derivation("scoped")


def test_leaf_reopened_after_close_is_implementing():
    f = "d" * 40
    seq = ["gate: scoped", "gate: implementing x", f"gate: verified tree:{f}", "retro: ok",
           f"gate: implementing — reopened: commit failed, verified tree:{f}"]
    d = gate_state.derive_leaf(record(status="doing", process="direct", notes=seq))
    assert d == gate_state.Derivation("implementing")


def test_leaf_park_resume_keeps_state():
    seq = ["gate: scoped", "gate: implementing x"]
    assert gate_state.derive_leaf(record(status="doing", process="direct", notes=seq)).state == "implementing"
    seq2 = ["gate: scoped"]
    assert gate_state.derive_leaf(record(status="doing", process="direct", notes=seq2)).state == "scoped"


@pytest.mark.parametrize("status", ["dropped", "shelved"])
def test_leaf_dropped_or_shelved_is_outside(status):
    d = gate_state.derive_leaf(record(status=status, process="direct", notes=["gate: scoped"]))
    assert d.state == "outside" and d.note == status


H = "a" * 40
GOOD = f"gate: verified tree:{H} — checks: pytest; review: minor addressed rename; reviewer: human"
BAD = f"gate: verified tree:{H} — checks: pytest; review: important deferred rename; reviewer: human"


def test_leaf_malformed_verified_after_valid_verified_falls_back_to_implementing():
    r = record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD, BAD])
    d = gate_state.derive_leaf(r)
    assert d.state == "implementing"
    assert d.inconsistent == "malformed gate at note 3: important finding deferred"
    assert d.verified_tree is None


def test_leaf_malformed_verified_after_implementing_stays_implementing():
    r = record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x", BAD])
    d = gate_state.derive_leaf(r)
    assert d.state == "implementing"
    assert d.inconsistent == "malformed gate at note 2: important finding deferred"


def test_leaf_done_with_malformed_gate_is_closed_inconsistent():
    r = record(status="done", process="direct",
               notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD, BAD, "retro: x"])
    d = gate_state.derive_leaf(r)
    assert d.state == "closed"
    assert d.inconsistent == "done with last gate implementing; malformed gate at note 3: important finding deferred"


def test_leaf_malformed_unknown_state_voids_nothing():
    r = record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD, "gate: closed"])
    d = gate_state.derive_leaf(r)
    assert d.state == "verified" and d.verified_tree == H
    assert d.inconsistent == "malformed gate at note 3: unknown state closed"


def test_leaf_malformed_cancels_the_whole_tail_of_that_state():
    r = record(status="doing", process="direct",
               notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD, GOOD, BAD])
    assert gate_state.derive_leaf(r).state == "implementing"


def test_leaf_later_valid_gate_supersedes_the_failed_attempt():
    r = record(status="doing", process="direct",
               notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD, BAD, GOOD])
    d = gate_state.derive_leaf(r)
    assert d.state == "verified" and d.inconsistent is None and d.verified_tree == H
    assert d.malformed == ({"note": 3, "state": "verified", "why": "important finding deferred", "superseded": True},)


def test_leaf_malformed_retry_does_not_undo_a_reopen():
    reopen = f"gate: implementing — reopened: commit 0123abc landed tree:{'b' * 40}, verified tree:{H}"
    r = record(status="doing", process="direct",
               notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD, reopen, "gate: implementing tree:abc"])
    d = gate_state.derive_leaf(r)
    assert d.state == "implementing" and d.verified_tree is None
    assert d.inconsistent == "malformed gate at note 4: tree hash not 40 hex"


def test_leaf_back_edge_words_in_finding_text_are_not_a_back_edge():
    prose = f"gate: verified tree:{H} — checks: pytest; review: minor addressed reopened regression fixed, minor addressed invalidated cache entry; reviewer: human"
    r = record(status="doing", process="direct",
               notes=["gate: scoped", "gate: implementing .worktrees/x", prose, BAD])
    d = gate_state.derive_leaf(r)
    assert d.state == "implementing" and d.verified_tree is None
    assert gate_state.is_back_edge(gate_state.Gate("scoped", "— invalidated: the store", "t"))
    assert gate_state.is_back_edge(gate_state.Gate("implementing", "— reopened: commit x", "t"))
    assert not gate_state.is_back_edge(gate_state.Gate("verified", "— reopened: x", "t"))
    assert not gate_state.is_back_edge(gate_state.Gate("scoped", "— reopened: x", "t"))


def test_leaf_malformed_that_leaves_no_gates_is_captured():
    r = record(status="todo", process="direct", notes=["gate: scoped", "gate: scoped tree:abc"])
    d = gate_state.derive_leaf(r)
    assert d.state == "captured"
    assert d.inconsistent == "no well-formed gate; malformed gate at note 1: tree hash not 40 hex"


def test_leaf_done_with_only_a_malformed_gate_is_closed_inconsistent():
    r = record(status="done", process="direct", notes=["gate: verified tree:abc", "retro: x"])
    d = gate_state.derive_leaf(r)
    assert d.state == "closed"
    assert d.inconsistent == "no well-formed gate; malformed gate at note 0: tree hash not 40 hex"


def test_leaf_verified_without_tree_is_a_gate_with_an_inconsistency():
    r = record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x", "gate: verified — checks ran"])
    d = gate_state.derive_leaf(r)
    assert d.state == "verified"
    assert d.inconsistent == "verified gate without tree:<hash>"
    assert gate_state.malformed(r) == []


def test_leaf_verified_reports_verdict():
    r = record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD])
    d = gate_state.derive_leaf(r)
    assert d.state == "verified" and d.verdict == "findings: 0/1/0, human"
    legacy = record(status="doing", process="direct",
                    notes=["gate: scoped", "gate: implementing .worktrees/x", f"gate: verified tree:{H} — pytest ok"])
    assert gate_state.derive_leaf(legacy).verdict == "no verdict"
    assert gate_state.derive_leaf(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x"])).verdict is None


def test_parent_stays_planned_when_a_child_gate_was_cancelled():
    parent = record(status="doing", process="planned", plan="p", notes=["gate: scoped", "gate: planned p"])
    child = record(status="doing", process="direct", id="ai-000002", parent="ai-000001",
                   notes=["gate: scoped — step", "gate: implementing .worktrees/x", "gate: implementing tree:abc"])
    assert gate_state.derive_leaf(child).state == "scoped"
    assert gate_state.derive_parent(parent, [child]).state == "planned"


def test_parent_verified_sees_child_malformed_verification():
    parent = record(status="doing", process="planned", plan="p", notes=["gate: scoped", "gate: planned p", f"gate: verified tree:{H}"])
    child = record(status="doing", process="direct", id="ai-000002", parent="ai-000001",
                   notes=["gate: scoped — step", "gate: implementing .worktrees/x", GOOD, BAD])
    d = gate_state.derive_parent(parent, [child])
    assert d.state == "verified"
    assert d.inconsistent == "child ai-000002 is implementing"


def parent(status="todo", notes=(), **extra):
    return record(status=status, process="planned", spec_link="docs/specs/p.md",
                  plan="docs/plans/p.md", notes=notes, **extra)


PARENT_GATES = ["gate: scoped", "gate: designed p", "gate: planned p"]
CHILD_SCOPED = ["gate: scoped — step of ai-000001 plan"]
F = "e" * 40


def child(cid, status="todo", notes=CHILD_SCOPED):
    c = record(status=status, process="direct", notes=notes)
    c["id"] = cid
    c["parent"] = "ai-000001"
    return c


def show_of(task, children):
    return {"task": task, "children": [{"id": c["id"], "title": "c", "status": c["status"]} for c in children]}


def test_parent_planned_until_a_child_leaves_scoped():
    p = parent(notes=PARENT_GATES)
    kids = [child("ai-c1"), child("ai-c2")]
    assert gate_state.derive_parent(p, kids) == gate_state.Derivation("planned")


def test_parent_implementing_once_a_child_starts():
    p = parent(status="doing", notes=PARENT_GATES)
    kids = [child("ai-c1", "doing", CHILD_SCOPED + ["gate: implementing w"]), child("ai-c2")]
    assert gate_state.derive_parent(p, kids) == gate_state.Derivation("implementing")


def test_parent_stays_implementing_after_all_children_close():
    closed = CHILD_SCOPED + ["gate: implementing w", f"gate: verified tree:{F}", "retro: ok"]
    p = parent(notes=PARENT_GATES)
    kids = [child("ai-c1", "done", closed), child("ai-c2", "done", closed)]
    assert gate_state.derive_parent(p, kids) == gate_state.Derivation("implementing")


def test_parent_stays_implementing_when_a_child_invalidates_its_own_work():
    p = parent(notes=PARENT_GATES)
    kids = [child("ai-c1", "doing", CHILD_SCOPED + ["gate: implementing w", "gate: scoped — invalidated: own approach"])]
    assert gate_state.derive_parent(p, kids) == gate_state.Derivation("implementing")


def test_parent_child_without_gates_is_inconsistent():
    p = parent(notes=PARENT_GATES)
    d = gate_state.derive_parent(p, [child("ai-c1", notes=[])])
    assert d.state == "planned" and "ai-c1" in d.inconsistent


@pytest.mark.parametrize("status", ["todo", "doing"])
def test_parent_status_is_only_a_claim(status):
    p = parent(status=status, notes=PARENT_GATES)
    kids = [child("ai-c1", "doing", CHILD_SCOPED + ["gate: implementing w"])]
    assert gate_state.derive_parent(p, kids).inconsistent is None


def test_parent_verified_requires_every_child_closed():
    closed = CHILD_SCOPED + ["gate: implementing w", f"gate: verified tree:{F}", "retro: ok"]
    p = parent(status="doing", notes=PARENT_GATES + [f"gate: verified tree:{F} — full suite"])
    ok = gate_state.derive_parent(p, [child("ai-c1", "done", closed)])
    assert ok == gate_state.Derivation("verified", verified_tree=F, verdict="no verdict")
    early = gate_state.derive_parent(p, [child("ai-c1", "doing", CHILD_SCOPED + ["gate: implementing w"])])
    assert early.state == "verified" and "ai-c1 is implementing" in early.inconsistent
    badly_closed = gate_state.derive_parent(p, [child("ai-c1", "done", closed[:-1])])
    assert badly_closed.state == "verified" and "ai-c1 closed (inconsistent" in badly_closed.inconsistent


def test_parent_verified_ignores_dropped_children():
    closed = CHILD_SCOPED + ["gate: implementing w", f"gate: verified tree:{F}", "retro: ok"]
    p = parent(status="doing", notes=PARENT_GATES + [f"gate: verified tree:{F} — full suite"])
    kids = [child("ai-c1", "done", closed), child("ai-c2", "dropped", CHILD_SCOPED)]
    assert gate_state.derive_parent(p, kids) == gate_state.Derivation("verified", verified_tree=F, verdict="no verdict")


def test_parent_verified_blocks_on_shelved_child():
    closed = CHILD_SCOPED + ["gate: implementing w", f"gate: verified tree:{F}", "retro: ok"]
    p = parent(status="doing", notes=PARENT_GATES + [f"gate: verified tree:{F} — full suite"])
    kids = [child("ai-c1", "done", closed), child("ai-c2", "shelved", CHILD_SCOPED)]
    d = gate_state.derive_parent(p, kids)
    assert d.state == "verified" and "ai-c2 is shelved" in d.inconsistent


def test_parent_planned_requires_plan_link():
    p = parent(notes=PARENT_GATES)
    p["plan"] = None
    d = gate_state.derive_parent(p, [child("ai-c1")])
    assert d.state == "planned" and "plan" in d.inconsistent


def test_parent_closed():
    closed = CHILD_SCOPED + ["gate: implementing w", f"gate: verified tree:{F}", "retro: ok"]
    p = parent(status="done", notes=PARENT_GATES + [f"gate: verified tree:{F}", "retro: parent"])
    assert gate_state.derive_parent(p, [child("ai-c1", "done", closed)]) == gate_state.Derivation("closed", verified_tree=F)


def test_parent_reopened_carries_implementing_itself():
    closed = CHILD_SCOPED + ["gate: implementing w", f"gate: verified tree:{F}", "retro: ok"]
    p = parent(status="doing", notes=PARENT_GATES + [f"gate: verified tree:{F}", "retro: parent",
                                                    f"gate: implementing — reopened: commit failed, verified tree:{F}"])
    assert gate_state.derive_parent(p, [child("ai-c1", "done", closed)]) == gate_state.Derivation("implementing")


def test_parent_implementing_gate_without_reopen_is_inconsistent():
    p = parent(status="doing", notes=PARENT_GATES + ["gate: implementing w"])
    d = gate_state.derive_parent(p, [child("ai-c1")])
    assert d.state == "implementing" and "reopen" in d.inconsistent


def test_parent_done_with_reopen_gate_is_closed_inconsistent():
    closed = CHILD_SCOPED + ["gate: implementing w", f"gate: verified tree:{F}", "retro: ok"]
    p = parent(status="done", notes=PARENT_GATES + [f"gate: verified tree:{F}", "retro: parent",
                                                    f"gate: implementing — reopened: commit failed, verified tree:{F}"])
    d = gate_state.derive_parent(p, [child("ai-c1", "done", closed)])
    assert d.state == "closed" and "implementing" in d.inconsistent


def test_parent_invalidated_from_child_returns_to_scoped():
    p = parent(status="doing", notes=PARENT_GATES + ["gate: scoped — invalidated: child ai-c1 changed the plan"])
    assert gate_state.derive_parent(p, [child("ai-c1")]) == gate_state.Derivation("scoped")


def test_derive_dispatches_on_children():
    leaf = record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing w"])
    assert gate_state.derive(show_of(leaf, []), []) == gate_state.Derivation("implementing")
    p = parent(notes=PARENT_GATES)
    kids = [child("ai-c1")]
    assert gate_state.derive(show_of(p, kids), kids) == gate_state.Derivation("planned")


import subprocess


def sh(cwd, *args, **kw):
    return subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True, **kw).stdout.strip()


IN_TREE = {"project": {"prefix": "ai", "root": "/r", "checkout": "/r", "records": "/r", "kind": "in-tree",
                       "linked": False}, "holds_records": True, "warnings": []}


@pytest.fixture
def repo(tmp_path, monkeypatch, init_git_repo):
    stub = tmp_path / "in-tree-tasks"
    stub.write_text(f"#!/usr/bin/env python3\nimport sys\nassert sys.argv[1] == 'where'\nprint({json.dumps(IN_TREE)!r})\n")
    stub.chmod(0o755)
    monkeypatch.setenv("FLOW_STATE_TASKS", str(stub))
    r = init_git_repo(tmp_path / "r")
    (r / "src.txt").write_text("one\n")
    (r / "tasks").mkdir()
    (r / "tasks" / ".config.toml").write_text('prefix = "ai"\n')
    (r / "tasks" / "t.md").write_text("task\n")
    (r / ".gitignore").write_text("build/\n*.log\n")
    sh(r, "git", "add", "-A")
    sh(r, "git", "commit", "-q", "-m", "init")
    return r


def test_git_fixture_rejects_an_enclosing_checkout_and_an_external_git_dir(
        tmp_path, init_git_repo, check_git_checkout):
    owner = init_git_repo(tmp_path / "owner")
    nested = owner / "nested"
    nested.mkdir()
    with pytest.raises(AssertionError):
        check_git_checkout(nested, owner)

    linked = tmp_path / "linked"
    linked.mkdir()
    (linked / ".git").write_text(f"gitdir: {owner / '.git'}\n")
    check_git_checkout(linked, owner)
    with pytest.raises(AssertionError):
        check_git_checkout(linked, linked)


def test_fingerprint_is_stable_and_ignores_bookkeeping(repo):
    f = flow_state.fingerprint(repo)
    assert len(f) == 40
    assert flow_state.fingerprint(repo) == f
    (repo / "tasks" / "t.md").write_text("changed\n")
    (repo / "docs" / "specs").mkdir(parents=True)
    (repo / "docs" / "specs" / "s.md").write_text("spec\n")
    assert flow_state.fingerprint(repo) == f


def where_tasks(tmp_path, answer, code=0):
    """A stand-in `tasks` that answers `where` with `answer` (stderr and exit 1 when `code`)
    and logs every call, so a test can tell whether the CLI was asked at all."""
    exe = tmp_path / "where-tasks"
    log = tmp_path / "where.log"
    exe.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "assert sys.argv[1] == 'where'\n"
        f"(sys.stderr if {code} else sys.stdout).write({json.dumps(answer)!r})\n"
        f"sys.exit({code})\n"
    )
    exe.chmod(0o755)
    return exe, log


def linked_repo(repo):
    """`repo` as a code checkout a linked project points at: no records of its own, but a
    tasks/ and docs/specs/ that are the repository's own content."""
    sh(repo, "git", "rm", "-q", "tasks/.config.toml")
    (repo / "docs" / "specs").mkdir(parents=True)
    (repo / "docs" / "specs" / "team.md").write_text("team spec\n")
    sh(repo, "git", "add", "-A")
    sh(repo, "git", "commit", "-q", "-m", "team content")
    return repo


def test_fingerprint_in_an_in_tree_project_leaves_out_its_bookkeeping(repo):
    f = flow_state.fingerprint(repo)
    (repo / "tasks" / "t.md").write_text("changed\n")
    assert flow_state.fingerprint(repo) == f


def test_fingerprint_in_a_detached_checkout_excludes_nothing(repo, tmp_path, monkeypatch):
    linked_repo(repo)
    answer = {"project": {"prefix": "det", "root": str(repo), "checkout": str(repo), "records": "/rec/det",
                          "kind": "detached", "linked": False}, "holds_records": False, "warnings": []}
    exe, _ = where_tasks(tmp_path, answer)
    monkeypatch.setenv("FLOW_STATE_TASKS", str(exe))
    f = flow_state.fingerprint(repo)
    assert flow_state.fingerprint(repo, "head") == f
    (repo / "tasks" / "t.md").write_text("changed\n")
    g = flow_state.fingerprint(repo)
    (repo / "docs" / "specs" / "team.md").write_text("edited\n")
    assert len({f, g, flow_state.fingerprint(repo)}) == 3


def test_fingerprint_in_a_linked_checkout_covers_its_own_tasks_and_docs(repo, tmp_path, monkeypatch):
    linked_repo(repo)
    answer = {"project": {"prefix": "nexc", "root": "/o/nexc", "checkout": str(repo), "records": "/o/nexc", "kind": "linked", "linked": True},
              "holds_records": False, "warnings": []}
    exe, log = where_tasks(tmp_path, answer)
    monkeypatch.setenv("FLOW_STATE_TASKS", str(exe))
    f = flow_state.fingerprint(repo)
    assert flow_state.fingerprint(repo, "head") == f
    (repo / "tasks" / "t.md").write_text("changed\n")
    g = flow_state.fingerprint(repo)
    assert g != f
    (repo / "docs" / "specs" / "team.md").write_text("edited\n")
    assert flow_state.fingerprint(repo) not in (f, g)
    assert log.read_text().split("\n")[0] == f"where {repo} --json"


def test_fingerprint_with_no_project_keeps_the_bookkeeping_exclusions(repo, tmp_path, monkeypatch):
    linked_repo(repo)
    in_tree = {"prefix": "ai", "root": str(repo / "sub"), "checkout": str(repo / "sub"), "records": str(repo / "sub"), "kind": "in-tree", "linked": False}
    for n, project in enumerate([None, in_tree]):
        (tmp_path / str(n)).mkdir()
        exe, _ = where_tasks(tmp_path / str(n), {"project": project, "holds_records": True, "warnings": []})
        monkeypatch.setenv("FLOW_STATE_TASKS", str(exe))
        f = flow_state.fingerprint(repo)
        (repo / "tasks" / "t.md").write_text(f"changed {n}\n")
        (repo / "docs" / "specs" / "team.md").write_text(f"edited {n}\n")
        assert flow_state.fingerprint(repo) == f, project


def test_fingerprint_stops_when_tasks_where_fails(repo, tmp_path, monkeypatch):
    linked_repo(repo)
    error = {"error": {"kind": "checkout_conflict", "detail": "two projects declare this checkout"}}
    exe, _ = where_tasks(tmp_path, error, code=1)
    monkeypatch.setenv("FLOW_STATE_TASKS", str(exe))
    with pytest.raises(flow_state.WhereError, match="checkout_conflict"):
        flow_state.fingerprint(repo)
    monkeypatch.setenv("FLOW_STATE_TASKS", str(tmp_path / "missing-tasks"))
    with pytest.raises(flow_state.WhereError, match="missing-tasks"):
        flow_state.fingerprint(repo)
    r = run_cli(exe, "fingerprint", cwd=repo)
    assert r.returncode == 1 and r.stdout == ""
    assert "tasks where" in r.stderr and "checkout_conflict" in r.stderr


def test_fingerprint_stops_on_an_answer_it_cannot_read(repo, tmp_path, monkeypatch):
    linked_repo(repo)
    for n, answer in enumerate(["not json", {"project": "x"}, {"warnings": []}, ["project"],
                                {"project": {"prefix": "nexc", "linked": True}},
                                {"project": {"prefix": "nexc", "kind": "elsewhere"}}]):
        (tmp_path / str(n)).mkdir()
        exe, _ = where_tasks(tmp_path / str(n), answer)
        monkeypatch.setenv("FLOW_STATE_TASKS", str(exe))
        with pytest.raises(flow_state.WhereError, match="unreadable"):
            flow_state.fingerprint(repo)


def test_state_of_a_verified_task_stops_when_tasks_where_fails(fake_tasks, repo, tmp_path):
    linked_repo(repo)
    exe, put = fake_tasks
    put(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD]))
    store = tmp_path / "store"
    error = {"error": {"kind": "checkout_conflict", "detail": "two projects declare this checkout"}}
    both = tmp_path / "both-tasks"
    both.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys, pathlib\n"
        "if '--json' not in sys.argv: print('pretty output'); sys.exit(0)\n"
        "argv = [a for a in sys.argv[1:] if a != '--json']\n"
        "if argv[0] == 'where':\n"
        f"    sys.stderr.write({json.dumps(error)!r}); sys.exit(1)\n"
        f"print((pathlib.Path({str(store)!r}) / (argv[1] + '.json')).read_text())\n"
    )
    both.chmod(0o755)
    r = run_cli(both, "ai-000001", cwd=repo)
    assert r.returncode == 1 and r.stdout == ""
    assert "tasks where" in r.stderr and "checkout_conflict" in r.stderr


def test_fingerprint_sees_uncommitted_and_untracked_covered_changes(repo):
    f = flow_state.fingerprint(repo)
    (repo / "src.txt").write_text("two\n")
    g = flow_state.fingerprint(repo)
    assert g != f
    (repo / "new.txt").write_text("new\n")
    assert flow_state.fingerprint(repo) not in (f, g)


def test_fingerprint_covers_tracked_file_matching_ignore_rule(repo):
    (repo / "keep.log").write_text("a\n")
    sh(repo, "git", "add", "-f", "keep.log")
    sh(repo, "git", "commit", "-q", "-m", "tracked log")
    f = flow_state.fingerprint(repo)
    (repo / "keep.log").write_text("b\n")
    assert flow_state.fingerprint(repo) != f


def test_fingerprint_skips_untracked_ignored_file(repo):
    f = flow_state.fingerprint(repo)
    (repo / "junk.log").write_text("x\n")
    assert flow_state.fingerprint(repo) == f


def test_fingerprint_index_and_head_projections(repo):
    f = flow_state.fingerprint(repo)
    assert flow_state.fingerprint(repo, "index") == f
    assert flow_state.fingerprint(repo, "head") == f
    (repo / "src.txt").write_text("staged\n")
    sh(repo, "git", "add", "src.txt")
    (repo / "src.txt").write_text("worktree\n")
    w, i, h = (flow_state.fingerprint(repo, m) for m in ("worktree", "index", "head"))
    assert len({w, i, h}) == 3


def test_fingerprint_index_survives_half_staged_task_file(repo):
    (repo / "tasks" / "t.md").write_text("staged\n")
    sh(repo, "git", "add", "tasks/t.md")
    (repo / "tasks" / "t.md").write_text("disk\n")
    assert flow_state.fingerprint(repo, "index") == flow_state.fingerprint(repo, "head")


def test_fingerprint_leaves_real_index_untouched(repo):
    (repo / "src.txt").write_text("dirty\n")
    before = sh(repo, "git", "status", "--porcelain")
    flow_state.fingerprint(repo)
    assert sh(repo, "git", "status", "--porcelain") == before


def test_fingerprint_refuses_dirty_submodule(repo, tmp_path, init_git_repo, check_git_checkout):
    sub = init_git_repo(tmp_path / "sub")
    (sub / "s.txt").write_text("s\n")
    sh(sub, "git", "add", "-A")
    sh(sub, "git", "commit", "-q", "-m", "sub")
    sh(repo, "git", "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor/sub")
    check_git_checkout(repo / "vendor" / "sub", repo)
    sh(repo, "git", "commit", "-q", "-m", "add sub")
    f = flow_state.fingerprint(repo)
    (repo / "vendor" / "sub" / "s.txt").write_text("edited\n")
    with pytest.raises(flow_state.DirtySubmodule) as e:
        flow_state.fingerprint(repo)
    assert e.value.paths == ["vendor/sub"]
    # The submodule clone has no identity of its own; never borrow the host's.
    sh(repo / "vendor" / "sub", "git", "-c", "user.email=t@example.com", "-c", "user.name=t",
       "commit", "-q", "-am", "moved")
    assert flow_state.fingerprint(repo) != f  # pointer moved, allowed


def test_apply_worktree_marks_stale_verification():
    d = gate_state.Derivation("verified", verified_tree="f" * 40)
    same = gate_state.apply_worktree(d, "f" * 40)
    assert same == d
    moved = gate_state.apply_worktree(d, "0" * 40)
    assert moved.state == "implementing" and "covered content changed" in moved.note
    assert gate_state.apply_worktree(d, None) == d
    closed = gate_state.Derivation("closed", verified_tree="f" * 40)
    assert gate_state.apply_worktree(closed, "0" * 40) == closed


@pytest.fixture
def fake_tasks(tmp_path):
    """A stand-in `tasks` that serves show JSON from <dir>/<id>.json and places every path in
    an in-tree project. Like `tasks` under a pretty default, it prints JSON only when
    asked with `--json`."""
    store = tmp_path / "store"
    store.mkdir()
    exe = tmp_path / "tasks"
    exe.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys, pathlib\n"
        f"store = pathlib.Path({str(store)!r})\n"
        "if '--json' not in sys.argv: print('pretty output'); sys.exit(0)\n"
        "argv = [a for a in sys.argv[1:] if a != '--json']\n"
        f"if argv[0] == 'where': print({json.dumps(IN_TREE)!r}); sys.exit(0)\n"
        "assert argv[0] == 'show'\n"
        "p = store / (argv[1] + '.json')\n"
        "if not p.exists():\n"
        "    print(json.dumps({'error': {'kind': 'task_not_found'}})); sys.exit(1)\n"
        "print(p.read_text())\n"
    )
    exe.chmod(0o755)

    def put(task, children=()):
        show = {"task": task, "children": [{"id": c["id"], "title": "c", "status": c["status"]} for c in children]}
        (store / f"{task['id']}.json").write_text(json.dumps(show))
        for c in children:
            (store / f"{c['id']}.json").write_text(json.dumps({"task": c, "children": []}))

    return exe, put


def run_cli(exe, *args, cwd=None):
    env = {key: os.environ[key] for key in ("PATH", "HOME", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_NOSYSTEM")}
    env["FLOW_STATE_TASKS"] = str(exe)
    return subprocess.run([str(SCRIPT), *args], cwd=cwd, text=True, capture_output=True, env=env)


def test_cli_prints_leaf_state(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing w"]))
    r = run_cli(exe, "ai-000001", "--no-git", cwd=tmp_path)
    assert r.returncode == 0 and r.stdout.strip() == "implementing"


def test_cli_prints_inconsistency_and_json(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="todo", process="direct", notes=["gate: scoped", "gate: implementing w"]))
    r = run_cli(exe, "ai-000001", "--no-git", cwd=tmp_path)
    assert r.returncode == 3 and r.stdout.strip() == "implementing (inconsistent: status todo)"
    j = json.loads(run_cli(exe, "ai-000001", "--no-git", "--json", cwd=tmp_path).stdout)
    assert j["state"] == "implementing" and j["inconsistent"] == "status todo" and j["covered_tree"] is None


def test_cli_exits_3_when_inconsistent(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing w", BAD]))
    r = run_cli(exe, "ai-000001", "--no-git", cwd=tmp_path)
    assert r.returncode == 3
    assert r.stdout.strip() == "implementing (inconsistent: malformed gate at note 2: important finding deferred)"
    j = run_cli(exe, "ai-000001", "--no-git", "--json", cwd=tmp_path)
    assert j.returncode == 3
    assert json.loads(j.stdout)["inconsistent"] == "malformed gate at note 2: important finding deferred"


def test_cli_exits_0_when_consistent_in_both_modes(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing w", GOOD]))
    assert run_cli(exe, "ai-000001", "--no-git", cwd=tmp_path).returncode == 0
    j = run_cli(exe, "ai-000001", "--no-git", "--json", cwd=tmp_path)
    assert j.returncode == 0 and json.loads(j.stdout)["inconsistent"] is None


def test_cli_exits_0_once_a_malformed_gate_is_superseded(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing w", BAD, GOOD]))
    j = run_cli(exe, "ai-000001", "--no-git", "--json", cwd=tmp_path)
    assert j.returncode == 0 and json.loads(j.stdout)["malformed"] and json.loads(j.stdout)["inconsistent"] is None


def test_cli_renders_verdict(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing .worktrees/x", GOOD]))
    r = run_cli(exe, "ai-000001", "--no-git", cwd=tmp_path)
    assert r.stdout.strip() == "verified (findings: 0/1/0, human)"
    r = run_cli(exe, "ai-000001", "--no-git", "--json", cwd=tmp_path)
    assert json.loads(r.stdout)["verdict"] == "findings: 0/1/0, human"


def test_cli_fetches_children_for_a_parent(fake_tasks, tmp_path):
    exe, put = fake_tasks
    p = parent(notes=PARENT_GATES)
    put(p, [child("ai-c1", "doing", CHILD_SCOPED + ["gate: implementing w"])])
    r = run_cli(exe, "ai-000001", "--no-git", cwd=tmp_path)
    assert r.stdout.strip() == "implementing"


def test_passed_scoped_reads_the_effective_history():
    assert not gate_state.passed_scoped(record(notes=["gate: scoped — adopted"]))
    assert gate_state.passed_scoped(record(notes=["gate: scoped", "gate: implementing w"]))
    cancelled = ["gate: scoped", "gate: implementing w", "gate: implementing tree:zz"]
    assert not gate_state.passed_scoped(record(notes=cancelled))
    back = ["gate: scoped", "gate: designed docs/s.md", "gate: scoped — invalidated: new scope"]
    assert gate_state.passed_scoped(record(notes=back))


def test_cli_json_says_whether_the_effective_history_passed_scoped(fake_tasks, tmp_path):
    exe, put = fake_tasks
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "FLOW_STATE_TASKS": str(exe)}

    def passed(notes):
        put(record(status="doing", process="direct", notes=notes))
        r = subprocess.run([str(SCRIPT), "ai-000001", "--no-git", "--json"], cwd=tmp_path, text=True,
                           capture_output=True, env=env)
        return json.loads(r.stdout)["passed_scoped"]

    assert passed(["gate: scoped — adopted"]) is False
    assert passed(["gate: scoped — adopted", "gate: implementing w"]) is True


def test_cli_unknown_task_exits_1(fake_tasks, tmp_path):
    exe, _ = fake_tasks
    r = run_cli(exe, "ai-nope", "--no-git", cwd=tmp_path)
    assert r.returncode == 1 and "ai-nope" in r.stderr


def test_cli_compares_verified_tree_inside_a_repo(fake_tasks, repo):
    exe, put = fake_tasks
    f = flow_state.fingerprint(repo)
    put(record(status="doing", process="direct",
               notes=["gate: scoped", "gate: implementing w", f"gate: verified tree:{f} — ok"]))
    assert run_cli(exe, "ai-000001", cwd=repo).stdout.strip() == "verified (no verdict)"
    (repo / "src.txt").write_text("more\n")
    out = run_cli(exe, "ai-000001", cwd=repo).stdout.strip()
    assert out.startswith("implementing (verified at tree:") and "covered content changed" in out
    j = json.loads(run_cli(exe, "ai-000001", "--json", cwd=repo).stdout)
    assert j["verified_tree"] == f and j["covered_tree"] == flow_state.fingerprint(repo)


def test_cli_outside_a_repo_skips_git(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="doing", process="direct",
               notes=["gate: scoped", "gate: implementing w", f"gate: verified tree:{'a' * 40}"]))
    assert run_cli(exe, "ai-000001", cwd=tmp_path).stdout.strip() == "verified (no verdict)"


def test_cli_fingerprint_subcommand(fake_tasks, repo):
    exe, _ = fake_tasks
    assert run_cli(exe, "fingerprint", cwd=repo).stdout.strip() == flow_state.fingerprint(repo)
    assert run_cli(exe, "fingerprint", "--index", cwd=repo).stdout.strip() == flow_state.fingerprint(repo, "index")
    assert run_cli(exe, "fingerprint", "--head", cwd=repo).stdout.strip() == flow_state.fingerprint(repo, "head")


def test_cli_fingerprint_rejects_unknown_flag(fake_tasks, repo):
    exe, _ = fake_tasks
    r = run_cli(exe, "fingerprint", "--bogus", cwd=repo)
    assert r.returncode == 2 and "usage" in r.stderr
    r = run_cli(exe, "fingerprint", "--index", "extra", cwd=repo)
    assert r.returncode == 2


def test_cli_accepts_flags_before_id(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(record(status="doing", process="direct", notes=["gate: scoped", "gate: implementing w"]))
    before = run_cli(exe, "--json", "--no-git", "ai-000001", cwd=tmp_path)
    after = run_cli(exe, "ai-000001", "--json", "--no-git", cwd=tmp_path)
    assert before.returncode == 0 and before.stdout == after.stdout


NO_TREE = "verified gate without tree:<hash>"
NO_VERDICT = "verified gate without a verdict (checks:, review:, reviewer:)"


def check_cli(*args):
    """`flow-state check` reads a task only for a deferred finding's owner: a missing tasks
    executable proves these notes need none."""
    return run_cli("/nonexistent/tasks", "check", *args)


@pytest.mark.parametrize("case", corpus_cases(), ids=lambda c: c["text"][:40])
def test_cli_check_judges_the_corpus(case, capsys, tmp_path, monkeypatch):
    """In-process through main, as one subprocess per case would double this file's time;
    the subprocess tests below cover the process exit. The corpus's deferred findings name
    one owner, open in the stand-in tasks."""
    exe, _ = owner_tasks(tmp_path, {OWNER: "todo"})
    monkeypatch.setenv("FLOW_STATE_TASKS", str(exe))
    code = flow_state.main(["check", case["text"]])
    out = capsys.readouterr().out
    expected = case["check"]
    expected_code = 4 if expected == "not a gate" else 3 if expected.startswith("malformed") else 0
    assert (code, out) == (expected_code, expected + "\n")


def test_cli_check_names_what_a_verified_gate_lacks():
    r = check_cli(f"gate: verified tree:{H} — pytest: 49 passed")
    assert (r.returncode, r.stdout.strip()) == (3, f"malformed: {NO_VERDICT}")
    r = check_cli("gate: verified — checks: x; review: none; reviewer: human")
    assert (r.returncode, r.stdout.strip()) == (3, f"malformed: {NO_TREE}")
    r = check_cli("gate: verified — checks ran, no hash recorded")
    assert (r.returncode, r.stdout.strip()) == (3, f"malformed: {NO_TREE}; {NO_VERDICT}")


def test_cli_check_requires_one_note_and_at_most_one_task_id():
    for args in ((), ("ai-000001", "gate: scoped", "extra")):
        r = check_cli(*args)
        assert r.returncode == 2 and "usage" in r.stderr and r.stdout == ""


def test_outcome_notes_in_the_corpus_match_their_shape():
    judged = [(c["text"], c["check"]) for c in corpus_cases() if gate_state.outcome_note(c["text"])]
    assert len(judged) >= 12
    for text, check in judged:
        shape, ok = gate_state.outcome_note(text)
        assert check == (f"outcome {shape}" if ok else f"malformed: outcome {shape}: does not match its shape"), text


def test_corpus_has_a_good_and_a_bad_line_for_every_outcome_shape():
    seen = {}
    for c in corpus_cases():
        o = gate_state.outcome_note(c["text"])
        if o:
            seen.setdefault(o[0], set()).add(o[1])
    assert seen == {shape: {True, False} for shape, _, _ in gate_state.OUTCOME_SHAPES}


@pytest.mark.parametrize("text, expected", [
    ("review: spec round 1 — verdict: accept; findings: none; reviewer: human", ("review", True)),
    ("review: spec round 0 — verdict: accept; findings: none; reviewer: human", ("review", False)),
    ("declined (message: 6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f, surface: phone)", ("declined", True)),
    ("declined the offer because it was late", None),
    ("review: impl round 1 — verdict: revise; findings: important 1; reviewer: codex", ("review", True)),   # a bare harness: the model could not be verified
    ("review: impl round 1 — verdict: accept; findings: none; reviewer: none", ("review", True)),
    ("stale answer (message: 6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f, surface: cli): answered revision " + "a" * 40 + ", artifact now " + "b" * 40, ("stale answer", True)),
    ("gate comment (message: 6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f, surface: phone): fine; ship it\nreally", ("gate comment", True)),
    ("changes requested (message: 6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f, surface: desktop, round: plan 3): split task 4", ("changes requested", True)),
    ("changes requested (message: 6f1d2c3e-4b5a-4c6d-8e7f-9a0b1c2d3e4f, surface: desktop): no round", ("changes requested", False)),
    ("gate: scoped", None),
])
def test_outcome_note_judges_by_head_then_shape(text, expected):
    assert gate_state.outcome_note(text) == expected


def test_cli_check_answers_outcome_and_malformed_outcome():
    r = check_cli("review: plan round 2 — verdict: revise; findings: P1 1, P2 3; reviewer: codex/gpt-6.1-sol")
    assert (r.returncode, r.stdout.strip()) == (0, "outcome review")
    r = check_cli("review: plan round two — verdict: revise")
    assert (r.returncode, r.stdout.strip()) == (3, "malformed: outcome review: does not match its shape")
    r = check_cli("declined the offer")
    assert (r.returncode, r.stdout.strip()) == (4, "not a gate")


# --- deferred findings name an open owner (flow/gate-notes.md) ---------------

OWNER = "fl-0a0b0c"


def deferred_gate(*findings):
    return f"gate: verified tree:{H} — checks: pytest; review: {', '.join(findings)}; reviewer: human"


def owner_tasks(tmp_path, statuses, error=None, root=None, at_root=None, root_error="unresolvable_id", at_root_error=None):
    """A stand-in `tasks` that answers `show --json <id>` with the status in `statuses`,
    `task_not_found` for any other id, or `error` (an error kind, exit 1) for every id; like
    `tasks`, it prints an error on stderr. `root <id>` prints `root` as the registered checkout,
    or fails with `root_error` when `root` is None (by default, as for an unregistered prefix);
    `-C <root> show --json <id>` answers from `at_root` (the registered checkout's records) the
    same way, or fails with `at_root_error` when given. Every call is logged."""
    exe = tmp_path / "owner-tasks"
    log = tmp_path / "owner.log"
    exe.write_text(
        "#!/usr/bin/env python3\n"
        "import json, sys\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "args = [a for a in sys.argv[1:] if a != '--json']\n"
        f"statuses, error, root, at_root, root_error = {statuses!r}, {error!r}, {root!r}, {at_root!r}, {root_error!r}\n"
        f"at_root_error = {at_root_error!r}\n"
        "def fail(kind, detail): print(json.dumps({'error': {'kind': kind, 'detail': detail}}), file=sys.stderr); sys.exit(1)\n"
        "if args[0] == 'root':\n"
        "    assert len(args) == 2, args\n"
        "    if root is None: fail(root_error, 'no root')\n"
        "    print(json.dumps({'prefix': args[1].split('-')[0], 'root': root, 'warnings': []})); sys.exit(0)\n"
        "if args[0] == '-C':\n"
        "    assert args[1] == root and args[2] == 'show' and len(args) == 4, args\n"
        "    if at_root_error: fail(at_root_error, 'injected')\n"
        "    statuses, args = at_root or {}, args[2:]\n"
        "assert args[0] == 'show' and len(args) == 2, args\n"
        "if error: fail(error, 'injected')\n"
        "if args[1] not in statuses: fail('task_not_found', 'no task')\n"
        "print(json.dumps({'task': {'id': args[1], 'status': statuses[args[1]]}, 'warnings': []}))\n"
    )
    exe.chmod(0o755)
    return exe, log


def check_with(monkeypatch, exe, note, capsys):
    monkeypatch.setenv("FLOW_STATE_TASKS", str(exe))
    code = flow_state.main(["check", note])
    return code, capsys.readouterr().out.strip()


def test_check_refuses_a_deferred_finding_without_an_owner_and_reads_no_task(tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {})
    for text in ("minor deferred rename helper", "minor deferred fl-0a0b0 rename", "minor deferred FL-0A0B0C rename"):
        assert check_with(monkeypatch, exe, deferred_gate(text), capsys) == (3, "malformed: deferred finding without owner"), text
    assert not log.exists()


def test_check_judges_every_finding_s_shape_before_reading_any_owner(tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {OWNER: "todo"})
    note = deferred_gate(f"minor deferred {OWNER} named", "minor deferred unnamed")
    assert check_with(monkeypatch, exe, note, capsys) == (3, "malformed: deferred finding without owner")
    assert not log.exists()


@pytest.mark.parametrize("sep", ["\t", "  ", " \u00a0"])
def test_check_reads_the_owner_before_any_whitespace(sep, tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {OWNER: "todo"})
    assert check_with(monkeypatch, exe, deferred_gate(f"minor deferred {OWNER}{sep}rename helper"), capsys) == (0, "gate verified")
    assert log.read_text().split("\n")[0] == f"show --json {OWNER}"


def test_check_refuses_an_owner_id_with_a_trailing_newline(tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {OWNER: "todo"})
    f = gate_state.Finding("minor", "deferred", f"{OWNER}\n")
    assert gate_state.deferred_owner(f) == (OWNER, "")
    assert gate_state.TASK_ID_RE.fullmatch(f"{OWNER}\n") is None


def test_check_refuses_an_owner_with_no_finding_text(tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {OWNER: "todo"})
    assert check_with(monkeypatch, exe, deferred_gate(f"minor deferred {OWNER}"), capsys) == (3, "malformed: empty finding text")
    assert not log.exists()


@pytest.mark.parametrize("status", ["idea", "todo", "blocked", "doing", "shelved"])
def test_check_accepts_a_deferred_finding_whose_owner_is_open(status, tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {OWNER: status})
    note = deferred_gate("important addressed null check", f"minor deferred {OWNER} rename helper")
    assert check_with(monkeypatch, exe, note, capsys) == (0, "gate verified")
    assert log.read_text().split("\n")[0] == f"show --json {OWNER}"


@pytest.mark.parametrize("statuses, why", [
    ({OWNER: "done"}, f"{OWNER} done"),
    ({OWNER: "dropped"}, f"{OWNER} dropped"),
    ({OWNER: "moved"}, f"{OWNER} moved"),
    ({}, f"{OWNER} not found (no task)"),
])
def test_check_refuses_a_deferred_finding_whose_owner_is_not_open(statuses, why, tmp_path, monkeypatch, capsys):
    exe, _ = owner_tasks(tmp_path, statuses)
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    assert check_with(monkeypatch, exe, note, capsys) == (3, f"malformed: deferred finding owner not open: {why}")


def test_check_reads_every_owner_once_and_names_the_first_closed_one(tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {OWNER: "todo", "fl-0d0e0f": "done"})
    note = deferred_gate(f"minor deferred {OWNER} one", f"minor deferred {OWNER} two", "minor deferred fl-0d0e0f three")
    assert check_with(monkeypatch, exe, note, capsys) == (3, "malformed: deferred finding owner not open: fl-0d0e0f done")
    assert log.read_text().splitlines().count(f"show --json {OWNER}") == 1


def test_check_finds_an_owner_filed_in_the_registered_checkout_after_the_worktree_was_cut(tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {}, root="/main", at_root={OWNER: "todo"})
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    assert check_with(monkeypatch, exe, note, capsys) == (0, "gate verified")
    assert log.read_text().splitlines() == [f"show --json {OWNER}", f"root {OWNER}", f"-C /main show --json {OWNER}"]


@pytest.mark.parametrize("here, there", [("todo", "done"), ("dropped", "todo")])
def test_check_refuses_an_owner_closed_in_either_checkout(here, there, tmp_path, monkeypatch, capsys):
    exe, _ = owner_tasks(tmp_path, {OWNER: here}, root="/main", at_root={OWNER: there})
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    closed = there if here == "todo" else here
    assert check_with(monkeypatch, exe, note, capsys) == (3, f"malformed: deferred finding owner not open: {OWNER} {closed}")


def test_check_accepts_an_owner_open_in_both_checkouts_or_filed_on_the_branch(tmp_path, monkeypatch, capsys):
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    exe, log = owner_tasks(tmp_path, {OWNER: "todo"}, root="/main", at_root={OWNER: "doing"})
    assert check_with(monkeypatch, exe, note, capsys) == (0, "gate verified")
    assert log.read_text().splitlines() == [f"show --json {OWNER}", f"root {OWNER}", f"-C /main show --json {OWNER}"]
    exe, _ = owner_tasks(tmp_path, {OWNER: "todo"}, root="/main", at_root={})
    assert check_with(monkeypatch, exe, note, capsys) == (0, "gate verified")


def test_check_refuses_an_owner_closed_in_the_registered_checkout(tmp_path, monkeypatch, capsys):
    exe, _ = owner_tasks(tmp_path, {}, root="/main", at_root={OWNER: "done"})
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    assert check_with(monkeypatch, exe, note, capsys) == (3, f"malformed: deferred finding owner not open: {OWNER} done")


def test_check_refuses_an_owner_found_in_neither_checkout_and_names_both(tmp_path, monkeypatch, capsys):
    exe, _ = owner_tasks(tmp_path, {}, root="/main", at_root={})
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    assert check_with(monkeypatch, exe, note, capsys) == (
        3, f"malformed: deferred finding owner not open: {OWNER} not found (no task, and no task in its registered checkout /main)")


def test_check_treats_an_unresolvable_owner_as_not_found(tmp_path, monkeypatch, capsys):
    exe, _ = owner_tasks(tmp_path, {}, error="unresolvable_id")
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    assert check_with(monkeypatch, exe, note, capsys) == (3, f"malformed: deferred finding owner not open: {OWNER} not found (injected)")


def test_check_reads_no_task_for_an_addressed_finding_that_starts_with_an_id(tmp_path, monkeypatch, capsys):
    exe, log = owner_tasks(tmp_path, {})
    assert check_with(monkeypatch, exe, deferred_gate(f"minor addressed {OWNER} rename"), capsys) == (0, "gate verified")
    assert not log.exists()


def owner_env(tmp_path, exe):
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return {"PATH": os.environ["PATH"], "HOME": str(home), "FLOW_STATE_TASKS": str(exe)}


@pytest.mark.parametrize("make, why", [
    (lambda tmp_path: owner_tasks(tmp_path, {}, error="config_invalid")[0], f"tasks show {OWNER} failed"),
    (lambda tmp_path: tmp_path / "missing-tasks", f"tasks show {OWNER} could not run"),
    (lambda tmp_path: owner_tasks_printing(tmp_path, "not json"), f"tasks show {OWNER} gave an unreadable answer"),
    (lambda tmp_path: owner_tasks_printing(tmp_path, '{"task": {"id": "fl-0a0b0c"}}'),
     f"tasks show {OWNER} gave an unreadable answer ('status')"),
    (lambda tmp_path: owner_tasks(tmp_path, {}, root_error="config_invalid")[0], f"tasks root {OWNER} failed"),
    (lambda tmp_path: owner_tasks(tmp_path, {}, root="")[0], f"tasks root {OWNER} gave an unreadable answer"),
    (lambda tmp_path: owner_tasks(tmp_path, {}, root="/main", at_root={OWNER: None})[0],
     f"tasks show {OWNER} (in /main) gave an unreadable answer (status is None)"),
    (lambda tmp_path: owner_tasks(tmp_path, {OWNER: "todo"}, root="/main", at_root_error="checkout_missing")[0],
     f"tasks show {OWNER} (in /main) failed"),
])
def test_check_is_an_error_when_the_owner_cannot_be_read(make, why, tmp_path):
    exe = make(tmp_path)
    note = deferred_gate(f"minor deferred {OWNER} rename helper")
    r = subprocess.run([str(SCRIPT), "check", note], text=True, capture_output=True, env=owner_env(tmp_path, exe))
    assert (r.returncode, r.stdout) == (1, "")
    assert why in r.stderr, r.stderr


def owner_tasks_printing(tmp_path, out):
    exe = tmp_path / "printing-tasks"
    exe.write_text(f"#!/usr/bin/env python3\nprint({out!r})\n")
    exe.chmod(0o755)
    return exe


def test_an_old_ownerless_deferred_finding_still_derives(tmp_path):
    old = deferred_gate("minor deferred rename helper")
    r = record(status="done", process="direct", notes=["gate: scoped", "gate: implementing w", old, "retro: fine"])
    assert gate_state.malformed(r) == []
    d = gate_state.derive_leaf(r)
    assert d.state == "closed" and d.malformed == ()
    assert gate_state.gates(r)[-1].verdict.findings == (gate_state.Finding("minor", "deferred", "rename helper"),)


# --- a planned child's deferred review (planned-child route) ------------------------------

DEFERRED_TO_PARENT = f"gate: verified tree:{F} — checks: pytest 3 passed; review: deferred to ai-000001; reviewer: none"


def test_parse_note_reads_a_review_deferred_to_a_task():
    p = gate_state.parse_note(DEFERRED_TO_PARENT)
    assert (p.kind, p.state, p.tree) == ("gate", "verified", F)
    assert p.verdict == gate_state.Verdict("pytest 3 passed", (), "none", None, "ai-000001")


@pytest.mark.parametrize("review, reviewer, why", [
    ("deferred to nobody", "none", "deferred review target not a task id"),
    ("deferred to ai-000001 extra", "none", "deferred review target not a task id"),
    ("deferred to ai-000001", "codex/gpt-6.1-sol", "deferred review names a reviewer"),
    ("deferred to ai-000001", "none session:codex:abc", "deferred review names a reviewer"),
])
def test_a_deferred_review_names_one_task_and_no_reviewer(review, reviewer, why):
    p = gate_state.parse_note(f"gate: verified tree:{F} — checks: x; review: {review}; reviewer: {reviewer}")
    assert (p.kind, p.why) == ("malformed", why)


def test_check_accepts_a_deferred_review_without_reading_a_task():
    assert flow_state.check_note(DEFERRED_TO_PARENT) == (0, "gate verified")


def deferred_child(status="done", defer_to="ai-000001", parent_id="ai-000001"):
    notes = CHILD_SCOPED + ["gate: implementing .worktrees/ai-000001",
                            DEFERRED_TO_PARENT.replace("ai-000001;", f"{defer_to};")]
    c = child("ai-c1", status, notes + (["retro: ok"] if status == "done" else []))
    c["parent"] = parent_id
    return c


@pytest.mark.parametrize("status, state", [("doing", "verified"), ("done", "closed")])
def test_a_child_deferring_to_its_parent_is_consistent(status, state):
    d = gate_state.derive_leaf(deferred_child(status))
    assert (d.state, d.inconsistent, d.verified_tree) == (state, None, F)


@pytest.mark.parametrize("status, state", [("doing", "verified"), ("done", "closed")])
def test_a_child_deferring_to_another_task_is_inconsistent(status, state):
    d = gate_state.derive_leaf(deferred_child(status, defer_to="ai-0000ff"))
    assert d.state == state
    assert d.inconsistent == "verified gate defers its review to ai-0000ff, not its parent ai-000001"


def test_a_standalone_task_cannot_defer_its_review():
    d = gate_state.derive_leaf(deferred_child("done", parent_id=None))
    assert d.inconsistent == "verified gate defers its review to ai-000001, but the task has no parent"


def test_a_deferred_review_is_not_counted_as_a_review():
    d = gate_state.derive_leaf(deferred_child("doing"))
    assert d.verdict == "review deferred to ai-000001"
    reviewed = gate_state.derive_leaf(child("ai-c2", "doing", CHILD_SCOPED + [
        "gate: implementing w", f"gate: verified tree:{F} — checks: x; review: none; reviewer: none"]))
    assert reviewed.verdict == "findings: 0/0/0, none"


def test_a_parent_closes_over_deferred_children_only_on_its_own_review():
    p = parent(status="doing", notes=PARENT_GATES + [f"gate: verified tree:{F} — checks: x; review: none; reviewer: codex"])
    assert gate_state.derive_parent(p, [deferred_child("done")]) == gate_state.Derivation(
        "verified", verified_tree=F, verdict="findings: 0/0/0, codex")
    p["parent"] = "ai-0000aa"
    p["notes"][-1]["text"] = f"gate: verified tree:{F} — checks: x; review: deferred to ai-0000aa; reviewer: none"
    d = gate_state.derive_parent(p, [deferred_child("done")])
    assert d.state == "verified" and d.inconsistent == "a planned parent's verified gate defers its own review"


@pytest.mark.parametrize("review, reviewer", [
    ("deferred to  ai-000001", "none"),
    ("deferred  to ai-000001", "none"),
    ("deferred to ai-000001,", "none"),
    ("deferred to 1i-000001", "none"),
])
def test_a_deferred_review_is_exactly_one_spaced_token_and_reviewer_none(review, reviewer):
    p = gate_state.parse_note(f"gate: verified tree:{F} — checks: x; review: {review}; reviewer: {reviewer}")
    assert p.kind == "malformed" and p.why.startswith("deferred review"), (p.kind, p.why)


# --- the parent's plan base record (planned-child route, eligibility 3) -------------------

def test_a_plan_base_records_the_fork_and_optional_integration_branch():
    assert flow_state.plan_base(f"plan base: {F}") == (F, None)
    assert flow_state.plan_base(f"plan base: {F} refs/heads/release/v2") == (F, "refs/heads/release/v2")
    assert flow_state.plan_base("plan basement") is None
    assert flow_state.check_note(f"plan base: {F}") == (0, "plan base")


@pytest.mark.parametrize("text", [
    "plan base: main", f"plan base: {F} main", f"plan base:  {F}", "plan base:", f"plan base: {F.upper()}",
])
def test_a_malformed_plan_base_record_is_refused(text):
    with pytest.raises(gate_state.Malformed):
        flow_state.plan_base(text)
    assert flow_state.check_note(text) == (3, "malformed: plan base: expected fork commit and optional refs/heads/ branch")


VERIFIED = f"gate: verified tree:{F} — checks: tests; review: none; reviewer: human"
REVERIFIED = VERIFIED.replace(F, H)
IMPLEMENTING = "gate: implementing .worktrees/w"
REOPEN = "gate: implementing — reopened: close failed"
INVALIDATE = "gate: scoped — invalidated: revise plan"


@pytest.mark.parametrize("history, process, status, pending, state, problem", [
    ([], "direct", "todo", "gate: scoped", "scoped", None),
    ([], "planned", "blocked", "gate: scoped — adopted", "scoped", None),
    ([], None, "todo", "gate: scoped", None, "process unset"),
    ([], "direct", "idea", "gate: scoped", None, "status idea"),
    ([], "direct", "done", "gate: scoped", None, "status done"),
    ([], "direct", "shelved", "gate: scoped", None, "status shelved"),
    ([], "direct", "dropped", "gate: scoped", None, "status dropped"),
    (PARENT_GATES, "planned", "doing", "gate: scoped", None, "predecessor"),
    (PARENT_GATES, "planned", "doing", "gate: scoped — adopted", None, "predecessor"),
    ([], "direct", "todo", INVALIDATE, None, "predecessor"),
    (PARENT_GATES[:1], "planned", "todo", INVALIDATE, None, "predecessor"),
    (PARENT_GATES[:2], "planned", "todo", INVALIDATE, "scoped", None),
    (PARENT_GATES, "planned", "todo", INVALIDATE, "scoped", None),
    ([IMPLEMENTING], "direct", "doing", INVALIDATE, "scoped", None),
    ([VERIFIED], "direct", "doing", INVALIDATE, "scoped", None),
    (PARENT_GATES, "planned", "todo", "gate: scoped — invalidated:", None, "reason"),
    (PARENT_GATES, "planned", "todo", "gate: scoped — invalidated:    ", None, "reason"),
    (PARENT_GATES, "planned", "todo", "gate: scoped — invalidated", None, "reason"),
    ([VERIFIED], "direct", "doing", "gate: scoped — reopened: why", None, "marker"),
    (PARENT_GATES[:1], "planned", "todo", TYPED, "designed", None),
    ([], "planned", "todo", TYPED, None, "predecessor"),
    (PARENT_GATES[:2], "planned", "todo", TYPED, None, "predecessor"),
    (PARENT_GATES[:1], "direct", "doing", TYPED, None, "planned process"),
    (PARENT_GATES[:1], "direct", "doing", IMPLEMENTING, "implementing", None),
    (PARENT_GATES[:1], "direct", "todo", IMPLEMENTING, None, "status todo"),
    (PARENT_GATES[:1], None, "doing", IMPLEMENTING, None, "direct process"),
    ([], "direct", "doing", IMPLEMENTING, None, "predecessor"),
    (PARENT_GATES[:1], "planned", "doing", IMPLEMENTING, None, "direct process"),
    (PARENT_GATES[:1], "planned", "doing", IMPLEMENTING, None,
     "when an approved plan settles this leaf's work, run tasks edit ai-000001 --process direct"),
    (PARENT_GATES[:1], "planned", "doing", IMPLEMENTING, None,
     "if the user chose planned for this task, a flow-off override is the user's call"),
    ([IMPLEMENTING], "direct", "doing", REOPEN, None, "predecessor"),
    ([VERIFIED], "direct", "doing", REOPEN, "implementing", None),
    ([VERIFIED], "direct", "todo", REOPEN, None, "status todo"),
    ([VERIFIED], "direct", "doing", "gate: implementing — reopened:  ", None, "reason"),
    ([VERIFIED], "direct", "doing", "gate: implementing — invalidated: why", None, "marker"),
    ([IMPLEMENTING], "direct", "doing", VERIFIED, "verified", None),
    ([VERIFIED], "direct", "doing", REVERIFIED, "verified", None),
    ([VERIFIED], "direct", "blocked", REVERIFIED, None, "status blocked"),
    (PARENT_GATES[:1], "direct", "doing", VERIFIED, None, "predecessor"),
])
def test_project_leaf_transitions(history, process, status, pending, state, problem):
    task = record(status, process, spec_link="spec.md", notes=history)
    show = show_of(task, [])
    before = json.dumps(show)
    result = gate_state.project_gate(show, [], [pending])
    assert json.dumps(show) == before
    if problem:
        assert problem in result.inconsistent
    else:
        assert (result.state, result.inconsistent) == (state, None)


@pytest.mark.parametrize("history,pending", [
    ([], "gate: scoped"), ([], "gate: scoped — adopted"),
    ([], "gate: scoped — step of ai-000003 plan"),
    (PARENT_GATES[:1], TYPED), (PARENT_GATES[:2], TYPED_PLAN),
    (PARENT_GATES, INVALIDATE),
])
def test_done_ungated_child_blocks_adoption_at_every_boundary(history, pending):
    children = [child("ai-000002", "done")]
    children[0]["notes"] = []
    result = gate_state.project_gate(show_of(parent(notes=history), children), children, [pending])
    assert result.state == gate_state.parse_note(pending).state
    assert result.inconsistent == "child ai-000002 is done without effective gate notes; finish the parent outside flow"


@pytest.mark.parametrize("status", ["todo", "blocked", "doing"])
def test_project_parent_can_reopen_or_reverify_after_verification(status):
    good = child("ai-000002", "done", [*CHILD_SCOPED, IMPLEMENTING, VERIFIED, "retro: ok"])
    children = [good, child("ai-000003", "dropped", [IMPLEMENTING])]
    show = show_of(parent(status, [*PARENT_GATES, VERIFIED]), children)
    before = json.dumps((show, children))
    for pending, expected in ((REOPEN, "implementing"), (REVERIFIED, "verified")):
        result = gate_state.project_gate(show, children, [pending])
        assert (result.state, result.inconsistent) == (expected, None)
    assert json.dumps((show, children)) == before


@pytest.mark.parametrize("history,pending,child_status,child_notes,problem", [
    (PARENT_GATES, REOPEN, "dropped", [], "predecessor"),
    ([*PARENT_GATES, VERIFIED], REOPEN, "todo", CHILD_SCOPED, "child ai-000002 is scoped"),
    (PARENT_GATES, VERIFIED, "shelved", CHILD_SCOPED, "child ai-000002 is shelved"),
    (PARENT_GATES, VERIFIED, "done", [VERIFIED], "closed (inconsistent: done without a retro"),
    ([*PARENT_GATES, INVALIDATE, IMPLEMENTING], VERIFIED, "dropped", [], "current approval sequence"),
    ([*PARENT_GATES, IMPLEMENTING], VERIFIED, "dropped", [], None),
    (PARENT_GATES, VERIFIED, "dropped", [], None),
    (PARENT_GATES[:1], TYPED_PLAN, "dropped", [], "predecessor"),
    (PARENT_GATES[:2], IMPLEMENTING, "todo", CHILD_SCOPED, "predecessor"),
    (PARENT_GATES[:1], IMPLEMENTING, "todo", CHILD_SCOPED, "direct leaf"),
    (PARENT_GATES[:2], TYPED_PLAN, "dropped", [], None),
    (PARENT_GATES[:2], TYPED_PLAN, "dropped", [IMPLEMENTING], None),
    (PARENT_GATES[:2], TYPED_PLAN, "todo", [], "child ai-000002 has no gate notes"),
    (PARENT_GATES[:2], TYPED_PLAN, "doing", [*CHILD_SCOPED, IMPLEMENTING], None),
])
def test_project_parent_transitions(history, pending, child_status, child_notes, problem):
    children = [child("ai-000002", child_status, child_notes)]
    result = gate_state.project_gate(show_of(parent(notes=history), children), children, [pending])
    if problem:
        assert problem in result.inconsistent
    else:
        expected = "implementing" if child_status == "doing" else gate_state.parse_note(pending).state
        assert (result.state, result.inconsistent) == (expected, None)


def test_project_plan_requires_filed_steps():
    result = gate_state.project_gate(show_of(parent(notes=PARENT_GATES[:2]), []), [], [TYPED_PLAN])
    assert (result.state, result.inconsistent) == ("planned", "planned gate without step children")


@pytest.mark.parametrize("plan,child_notes,problem", [
    (None, CHILD_SCOPED, "no plan link"),
    ("plan.md", [], "child ai-000002 has no gate notes"),
])
def test_planned_binding_survives_inconsistent_history(plan, child_notes, problem):
    task = parent(notes=[*PARENT_GATES[:2], TYPED_PLAN])
    task["plan"] = plan
    result = gate_state.derive(show_of(task, [child("ai-000002")]), [child("ai-000002", notes=child_notes)])
    assert (result.state, result.note, result.inconsistent) == ("planned", f"message:{U}, cli", problem)


def test_record_check_uses_grammar_then_reads_only_gates(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(parent(notes=PARENT_GATES[:2]), [child("ai-000002", "dropped", [IMPLEMENTING])])
    checked = run_cli(exe, "check", "ai-000001", TYPED_PLAN, cwd=tmp_path)
    assert (checked.returncode, checked.stdout.strip()) == (0, "planned")
    assert run_cli(exe, "ai-000001", "--no-git", cwd=tmp_path).stdout.strip() == "designed"

    for note, code, expected in [
        ("plain prose", 4, "not a gate"),
        ("gate: closed", 3, "malformed: unknown state closed"),
        ("review: plan round 1 — verdict: accept; findings: none; reviewer: human", 0, "outcome review"),
    ]:
        checked = run_cli("/nonexistent/tasks", "check", "ai-000001", note, cwd=tmp_path)
        assert (checked.returncode, checked.stdout.strip()) == (code, expected)
    missing = run_cli("/nonexistent/tasks", "check", "ai-000001",
                      VERIFIED.replace("none", "minor deferred ai-000002 later"), cwd=tmp_path)
    assert missing.returncode == 1 and "tasks show ai-000002" in missing.stderr


@pytest.mark.parametrize("detail", ["", " — .worktrees/w", " - .worktrees/w"])
def test_record_check_refuses_implementing_without_worktree_first(detail):
    checked = check_cli("ai-000001", f"gate: implementing{detail}")
    assert checked.returncode == 3
    assert "gate: implementing <worktree>" in checked.stdout


@pytest.mark.parametrize("history,note", [
    (PARENT_GATES[:1], IMPLEMENTING),
    ([VERIFIED], REOPEN),
    ([VERIFIED], REOPEN.replace("—", "--")),
])
def test_record_check_projects_worktree_and_reopen_gates(fake_tasks, tmp_path, history, note):
    exe, put = fake_tasks
    put(record("doing", "direct", notes=history))
    checked = run_cli(exe, "check", "ai-000001", note, cwd=tmp_path)
    assert (checked.returncode, checked.stdout.strip()) == (0, "implementing")


def test_record_check_reports_target_and_child_failure(fake_tasks, tmp_path):
    exe, put = fake_tasks
    put(parent(notes=PARENT_GATES[:2]), [child("ai-000002", "done", [])])
    refused = run_cli(exe, "check", "ai-000001", TYPED_PLAN, cwd=tmp_path)
    assert refused.returncode == 3
    assert "ai-000001" in refused.stdout and "child ai-000002 is done" in refused.stdout

    child_file = tmp_path / "store" / "ai-000002.json"
    child_file.unlink()
    error = run_cli(exe, "check", "ai-000001", TYPED_PLAN, cwd=tmp_path)
    assert error.returncode == 1 and "tasks show ai-000002" in error.stderr

    child_file.write_text('{"task": {}}')
    error = run_cli(exe, "check", "ai-000001", TYPED_PLAN, cwd=tmp_path)
    assert error.returncode == 1 and "ai-000002" in error.stderr


def test_project_gate_refuses_a_second_transition_in_the_bundle():
    show = show_of(record(status="doing", process="direct"), [])
    with pytest.raises(ValueError, match="one gate followed by bookkeeping"):
        gate_state.project_gate(show, [], ["gate: scoped", IMPLEMENTING])


def test_fingerprint_requires_a_git_checkout(tmp_path):
    result = run_cli("/nonexistent/tasks", "fingerprint", cwd=tmp_path)
    assert (result.returncode, result.stdout, result.stderr.strip()) == (
        1, "", "flow-state: not inside a git repository",
    )


@pytest.mark.parametrize("pending", [VERIFIED, REOPEN])
def test_project_parent_verification_and_reopen_require_planned_process(pending):
    task = parent("doing", [*PARENT_GATES, VERIFIED])
    task["process"] = "direct"
    children = [child("ai-000002", "dropped", [])]
    result = gate_state.project_gate(show_of(task, children), children, [pending])
    assert result.inconsistent == f"{gate_state.parse_note(pending).state} requires planned process on a parent"
