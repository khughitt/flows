import datetime as dt
import importlib.machinery
import importlib.util
import re
import sys
from pathlib import Path

import pytest

from flows import gate_state

SCRIPT = Path(__file__).with_name("trial-arm")
loader = importlib.machinery.SourceFileLoader("trial_arm", str(SCRIPT))
spec = importlib.util.spec_from_loader("trial_arm", loader)
ta = importlib.util.module_from_spec(spec)
sys.modules["trial_arm"] = ta
loader.exec_module(ta)

TRIAL_TEXT = """---
id: flow-trial-1
factor: flow
arms: ["on", "off"]
projects: [tack, obs]
enroll: 2026-10-05..2026-11-29
close_by: 2027-01-10
follow_up_to: 2027-02-09
read_on: 2027-02-16
source: [tack-7d9375]
---

Body.
"""
TRIAL = ta.parse_trial(TRIAL_TEXT, "fixture")
IDENTITY = {"tack": "tack", "obs": "obs", "relay": "relay", "flows": "flows"}
DISJOINT = (("enroll: 2026-10-05..2026-11-29", "enroll: 2027-03-01..2027-03-31"),
            ("close_by: 2027-01-10", "close_by: 2027-04-30"),
            ("follow_up_to: 2027-02-09", "follow_up_to: 2027-05-30"),
            ("read_on: 2027-02-16", "read_on: 2027-06-06"))


def other_trial(projects, *, disjoint=False):
    text = TRIAL_TEXT.replace("id: flow-trial-1", "id: flow-trial-2").replace(
        "projects: [tack, obs]", f"projects: [{projects}]")
    for old, new in DISJOINT if disjoint else ():
        text = text.replace(old, new)
    return text

T = TRIAL.id
BEFORE = "2026-10-01T10:00:00Z"
IN = "2026-10-06T10:00:00Z"
LATER = "2026-12-01T10:00:00Z"


def rec(tid, *, parent=None, process="direct", status="doing", notes=(), step=None):
    task = {"id": tid, "title": tid, "status": status, "notes": [
        {"at": at, "by": "main", "text": text} for at, text in notes]}
    if process is not None:
        task["process"] = process
    if parent is not None:
        task["parent"] = parent
    if step is not None:
        task["step"] = step
    return task


def tree(*records):
    return ta.Tree({r["id"]: r for r in records}, T)


def pick(arm, prefix="tack", skip=()):
    """The first id `<prefix>-a0000N` whose arm under the fixture trial is `arm`."""
    for n in range(1000):
        tid = f"{prefix}-a{n:05x}"
        if tid not in skip and ta.arm_of(T, tid) == arm:
            return tid
    raise AssertionError("no id found")


def test_parse_trial_reads_the_fields():
    assert TRIAL.projects == ("tack", "obs")
    assert TRIAL.enroll == (dt.date(2026, 10, 5), dt.date(2026, 11, 29))
    assert TRIAL.close_by == dt.date(2027, 1, 10)
    assert TRIAL.read_on == dt.date(2027, 2, 16)


@pytest.mark.parametrize("old,new", [
    ("follow_up_to: 2027-02-09", "follow_up_to: 2027-02-10"),
    ("read_on: 2027-02-16", "read_on: 2027-02-09"),
    ("enroll: 2026-10-05..2026-11-29", "enroll: 2026-10-05..2027-01-10"),
    ("enroll: 2026-10-05..2026-11-29", "enroll: 2026-10-05"),
])
def test_parse_trial_refuses_broken_date_chain(old, new):
    with pytest.raises(ta.TrialError):
        ta.parse_trial(TRIAL_TEXT.replace(old, new), "fixture")


def test_parse_trial_refuses_other_factors():
    with pytest.raises(ta.TrialError, match="factor"):
        ta.parse_trial(TRIAL_TEXT.replace("factor: flow", "factor: model"), "fixture")


def test_refuse_overlap_on_a_literal_project(tmp_path):
    (tmp_path / "a.md").write_text(TRIAL_TEXT)
    (tmp_path / "b.md").write_text(other_trial("obs"))
    trials = ta.load_trials(tmp_path)
    with pytest.raises(ta.TrialError, match="overlap"):
        ta.refuse_overlap(ta.overlapping_pairs(trials), IDENTITY)


def test_trial_for_governs_from_enroll_start_through_read_on(tmp_path):
    trials = [TRIAL]
    assert ta.trial_for(trials, "tack", dt.date(2026, 10, 4), IDENTITY) is None
    assert ta.trial_for(trials, "tack", dt.date(2026, 10, 5), IDENTITY) is TRIAL
    assert ta.trial_for(trials, "obs", dt.date(2027, 1, 10), IDENTITY) is TRIAL
    assert ta.trial_for(trials, "tack", dt.date(2027, 1, 11), IDENTITY) is TRIAL
    assert ta.trial_for(trials, "obs", dt.date(2027, 2, 16), IDENTITY) is TRIAL
    assert ta.trial_for(trials, "tack", dt.date(2027, 2, 17), IDENTITY) is None
    assert ta.trial_for(trials, "relay", dt.date(2026, 10, 6), IDENTITY) is None


def test_arm_of_is_the_sha256_low_bit_of_the_first_byte():
    import hashlib
    for root in ("tack-000001", "obs-abcdef", "tack-7d9375"):
        bit = hashlib.sha256(f"{T}:{root}".encode()).digest()[0] & 1
        assert ta.arm_of(T, root) == ("on" if bit else "off")
    assert {ta.arm_of(T, f"tack-{n:06x}") for n in range(20)} == {"on", "off"}


def test_lifecycle_reads_markers_in_order():
    task = rec("tack-000001", notes=[
        (IN, "started"), ("2026-10-10T00:00:00Z", "done"),
        ("2026-12-15T00:00:00Z", "resumed"), ("2027-01-05T00:00:00Z", "done")])
    assert ta.first_start(task).date() == dt.date(2026, 10, 6)
    assert ta.first_done(task).date() == dt.date(2026, 10, 10)
    assert ta.state_on(task, dt.date(2026, 12, 20)) == "open"
    assert ta.state_on(task, dt.date(2027, 1, 10)) == "done"
    assert ta.reopened(task, dt.date(2027, 1, 10)) is True
    assert ta.reopened(task, dt.date(2026, 12, 1)) is False


def test_state_on_counts_a_close_on_the_day_and_not_the_day_after():
    task = rec("tack-000001", notes=[(IN, "started"), ("2027-01-11T00:30:00Z", "done")])
    assert ta.state_on(task, dt.date(2027, 1, 10)) == "open"
    assert ta.state_on(task, dt.date(2027, 1, 11)) == "done"
    shelved = rec("tack-000002", notes=[(IN, "started"), (LATER, "shelved: later")])
    assert ta.state_on(shelved, dt.date(2027, 1, 10)) == "shelved"


def test_gates_past_scoped_ignores_scoped():
    task = rec("tack-000001", notes=[(IN, "gate: scoped — step of tack-0 plan"),
                                     (IN, "gate: implementing .worktrees/x")])
    assert ta.gates_past_scoped(task) == ["implementing"]
    assert ta.gated(rec("tack-000002", notes=[(IN, "gate: scoped — adopted")])) is True
    assert ta.gates_past_scoped(rec("tack-000003", notes=[(IN, "gate: scoped — adopted")])) == []


def test_a_deferred_child_review_is_read_by_its_state_alone():
    """The planned-child route's verified gate changes no trial reading: gated() and the
    treatment read the gate's state, never its review field."""
    deferred = ("gate: verified tree:" + "a" * 40 + " — checks: just test-one 3 passed; "
                "review: deferred to tack-0a0b0c; reviewer: none")
    task = rec("tack-000001", notes=[(IN, "gate: scoped — step of tack-0a0b0c plan"),
                                     (IN, "gate: implementing .worktrees/tack-0a0b0c"), (IN, deferred)])
    assert ta.gated(task) is True
    assert ta.gates_past_scoped(task) == ["implementing", "verified"]


def test_units_climb_through_parents_with_process_only():
    goal = rec("tack-100000", process=None)
    plan = rec("tack-200000", parent="tack-100000", process="planned")
    step = rec("tack-300000", parent="tack-200000", process="direct")
    loose = rec("tack-400000", parent="tack-100000")
    t = tree(goal, plan, step, loose)
    assert t.computed_root("tack-300000") == "tack-200000"
    assert t.computed_root("tack-400000") == "tack-400000"
    assert t.computed_root("tack-200000") == "tack-200000"
    assert t.members("tack-200000") == ["tack-200000", "tack-300000"]


def test_the_climb_never_crosses_projects():
    parent = rec("obs-200000", process="planned")
    child = rec("tack-300000", parent="obs-200000")
    assert tree(parent, child).computed_root("tack-300000") == "tack-300000"


def test_resolved_unit_follows_a_root_recorded_elsewhere():
    origin = rec("tack-100000", process="planned")
    detached = rec("tack-200000", process="planned",
                   notes=[(IN, f"arm: {T} — unit tack-100000 — not enrolled")])
    child = rec("tack-300000", parent="tack-200000")
    t = tree(origin, detached, child)
    assert t.resolved_unit("tack-300000") == "tack-100000"
    assert t.unit_of("tack-200000") == "tack-100000"


def test_decide_enrolls_by_the_earliest_start_in_the_unit():
    root = pick("on")
    t = tree(rec(root, process="planned", notes=[(IN, "started")]),
             rec("tack-f00001", parent=root, notes=[(LATER, "started")]))
    assert ta.decide(TRIAL, t, root) == ta.Decision(True, "on", None, False)


def test_decide_excludes_a_unit_with_a_pre_window_start():
    root = pick("on")
    t = tree(rec(root, process="planned", notes=[(BEFORE, "started")]),
             rec("tack-f00001", parent=root, notes=[(IN, "started")]))
    d = ta.decide(TRIAL, t, root)
    assert d == ta.Decision(False, None, f"unit {root} first started 2026-10-01, outside enroll", False)


def test_decide_returns_none_before_any_start():
    root = pick("off")
    assert ta.decide(TRIAL, tree(rec(root)), root) is None


def test_decide_reads_a_recorded_decision_and_never_re_decides():
    root = pick("on")
    t = tree(rec(root, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow on")]),
             rec("tack-f00001", parent=root, notes=[(BEFORE, "started")]))
    assert ta.decide(TRIAL, t, root) == ta.Decision(True, "on", None, True)


def test_decision_of_accepts_repeats_and_refuses_disagreement():
    root = pick("on")
    same = rec(root, notes=[(IN, f"trial: {T} — enrolled — flow on"), (IN, f"trial: {T} — enrolled — flow on")])
    assert ta.decision_of(same, T) == ta.Decision(True, "on", None, True)
    differ = rec(root, notes=[(IN, f"trial: {T} — enrolled — flow on"),
                              (IN, f"trial: {T} — not enrolled: not started")])
    with pytest.raises(ta.TrialError, match="decision"):
        ta.decision_of(differ, T)


def test_trial_notes_parse():
    task = rec("tack-000001", notes=[
        (IN, f"arm: {T} — unit tack-100000 — flow on"),
        (IN, f"arm: {T} — moved to unit tack-200000 — flow off"),
        (IN, f"arm: {T} — override: user asked for flow"),
        (IN, "arm: other-trial — unit tack-9 — flow off")])
    assert ta.member_of(task, T) == ("tack-100000", "on")
    assert ta.moves_of(task, T) == [("tack-200000", "off")]
    assert ta.overridden(task, T) is True
    assert ta.member_of(rec("tack-000002", notes=[(IN, f"arm: {T} — unit tack-1 — not enrolled")]), T) == ("tack-1", None)


import json
import os
import stat
import subprocess


def test_first_lookup_decides_the_unit_and_records_the_task():
    root = pick("on")
    t = tree(rec(root, process="planned", notes=[(IN, "started")]))
    result = ta.lookup(TRIAL, t, root)
    assert result.line == f"{T}: flow on (unit {root})"
    assert result.writes == [(root, f"trial: {T} — enrolled — flow on"),
                             (root, f"arm: {T} — unit {root} — flow on")]


def test_lookup_on_a_child_uses_the_unit_arm_and_writes_once():
    root = pick("off")
    child = "tack-f00001"
    t = tree(rec(root, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow off"),
                                                 (IN, f"arm: {T} — unit {root} — flow off")]),
             rec(child, parent=root, notes=[(LATER, "started")]))
    first = ta.lookup(TRIAL, t, child)
    assert first.line == f"{T}: flow off (unit {root})"
    assert first.writes == [(child, f"arm: {T} — unit {root} — flow off")]
    t.records[child]["notes"].append({"at": LATER, "by": "main", "text": first.writes[0][1]})
    assert ta.lookup(TRIAL, t, child).writes == []


def apply(t, writes):
    for target, text in writes:
        t.records[target]["notes"].append({"at": LATER, "by": "main", "text": text})


def child_first_then_root_moved():
    """A child's lookup decides the unit; then the root moves under an off parent before
    its own lookup. Returns the tree, the two roots, the child and both lookups."""
    root, child = pick("on"), "tack-f00001"
    off_root = pick("off")
    t = tree(rec(root, process="planned", notes=[(IN, "started")]),
             rec(child, parent=root, notes=[(IN, "started")]),
             rec(off_root, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow off"),
                                                     (IN, f"arm: {T} — unit {off_root} — flow off")]))
    first = ta.lookup(TRIAL, t, child)
    apply(t, first.writes)
    t.records[root]["parent"] = off_root
    moved = ta.lookup(TRIAL, t, root)
    apply(t, moved.writes)
    return t, root, off_root, child, first, moved


def test_a_child_first_lookup_freezes_the_root_membership_too():
    t, root, off_root, child, first, moved = child_first_then_root_moved()
    assert first.writes == [(root, f"trial: {T} — enrolled — flow on"),
                            (root, f"arm: {T} — unit {root} — flow on"),
                            (child, f"arm: {T} — unit {root} — flow on")]
    assert moved.line == f"{T}: flow off (moved from unit {root} to unit {off_root})"
    assert moved.writes == [(root, f"arm: {T} — moved to unit {off_root} — flow off")]
    assert t.unit_of(root) == root and t.unit_of(child) == root


def test_lookup_on_a_child_started_after_enroll_ends_keeps_the_unit_arm():
    root = pick("on")
    child = "tack-f00001"
    t = tree(rec(root, process="planned", notes=[(IN, "started")]),
             rec(child, parent=root, notes=[("2026-12-20T00:00:00Z", "started")]))
    assert ta.lookup(TRIAL, t, child).line == f"{T}: flow on (unit {root})"


def test_lookup_records_not_enrolled_members_too():
    root = pick("on")
    child = "tack-f00001"
    t = tree(rec(root, process="planned", notes=[(BEFORE, "started")]),
             rec(child, parent=root, notes=[(IN, "started")]))
    result = ta.lookup(TRIAL, t, child)
    assert result.line == f"not enrolled: unit {root} first started 2026-10-01, outside enroll"
    assert result.writes == [
        (root, f"trial: {T} — not enrolled: unit {root} first started 2026-10-01, outside enroll"),
        (root, f"arm: {T} — unit {root} — not enrolled"),
        (child, f"arm: {T} — unit {root} — not enrolled")]


def test_a_child_detached_from_an_excluded_unit_stays_out_with_its_children():
    root, child, grandchild = pick("on"), "tack-f00001", "tack-f00002"
    t = tree(rec(root, process="planned", notes=[(BEFORE, "started"),
                                                 (BEFORE, f"trial: {T} — not enrolled: unit {root} first started 2026-10-01, outside enroll")]),
             rec(child, process="planned", notes=[(IN, "started"), (IN, f"arm: {T} — unit {root} — not enrolled")]),
             rec(grandchild, parent=child, notes=[(LATER, "started")]))
    assert ta.lookup(TRIAL, t, child).line.startswith("not enrolled: unit")
    result = ta.lookup(TRIAL, t, grandchild)
    assert result.line.startswith("not enrolled: unit")
    assert result.writes == [(grandchild, f"arm: {T} — unit {root} — not enrolled")]


def test_a_task_moved_from_an_on_unit_under_an_off_parent_follows_the_destination():
    on_root = pick("on")
    off_root = pick("off")
    task = "tack-f00001"
    t = tree(rec(on_root, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow on")]),
             rec(off_root, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow off")]),
             rec(task, parent=off_root, notes=[(IN, "started"), (IN, f"arm: {T} — unit {on_root} — flow on")]))
    result = ta.lookup(TRIAL, t, task)
    assert result.line == f"{T}: flow off (moved from unit {on_root} to unit {off_root})"
    assert result.writes == [(task, f"arm: {T} — moved to unit {off_root} — flow off")]
    t.records[task]["notes"].append({"at": LATER, "by": "main", "text": result.writes[0][1]})
    assert ta.lookup(TRIAL, t, task).writes == []
    assert t.unit_of(task) == on_root


def test_a_move_under_a_not_enrolled_parent_follows_its_actual_workflow():
    on_root = pick("off")
    outside = pick("on", skip=(on_root,))
    task = "tack-f00001"
    base = [rec(on_root, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow off")]),
            rec(task, parent=outside, notes=[(IN, "started"), (IN, f"arm: {T} — unit {on_root} — flow off")])]
    flowing = tree(*base, rec(outside, process="planned", notes=[
        (BEFORE, "started"), (BEFORE, "gate: scoped — adopted"),
        (BEFORE, f"trial: {T} — not enrolled: unit {outside} first started 2026-10-01, outside enroll")]))
    assert ta.lookup(TRIAL, flowing, task).line == f"{T}: flow on (moved from unit {on_root} to unit {outside})"
    plain = tree(*base, rec(outside, process="planned", notes=[
        (BEFORE, "started"),
        (BEFORE, f"trial: {T} — not enrolled: unit {outside} first started 2026-10-01, outside enroll")]))
    assert ta.lookup(TRIAL, plain, task).line == f"{T}: flow off (moved from unit {on_root} to unit {outside})"


def test_a_move_under_a_detached_parent_follows_the_parent_not_its_excluded_origin():
    """The physical root decides execution: a parent detached from an excluded unit that
    runs flow carries its children under flow, even though its analysis unit has no gates."""
    a = pick("off")
    origin = pick("on", skip=(a,))
    parent, task = "tack-e00001", "tack-f00001"
    t = tree(rec(a, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow off")]),
             rec(origin, process="planned", notes=[
                 (BEFORE, "started"),
                 (BEFORE, f"trial: {T} — not enrolled: unit {origin} first started 2026-10-01, outside enroll")]),
             rec(parent, process="planned", notes=[
                 (IN, "started"), (IN, f"arm: {T} — unit {origin} — not enrolled"),
                 (IN, "gate: implementing .worktrees/p")]),
             rec(task, parent=parent, notes=[(IN, "started"), (IN, f"arm: {T} — unit {a} — flow off")]))
    result = ta.lookup(TRIAL, t, task)
    assert result.line == f"{T}: flow on (moved from unit {a} to unit {parent})"
    assert result.writes == [(task, f"arm: {T} — moved to unit {parent} — flow on")]
    assert t.unit_of(task) == a


def test_a_new_child_of_a_detached_flow_parent_is_not_enrolled_and_writes_no_move():
    origin = pick("on")
    parent, child = "tack-e00001", "tack-f00002"
    t = tree(rec(origin, process="planned", notes=[
                 (BEFORE, "started"),
                 (BEFORE, f"trial: {T} — not enrolled: unit {origin} first started 2026-10-01, outside enroll")]),
             rec(parent, process="planned", notes=[(IN, "started"), (IN, f"arm: {T} — unit {origin} — not enrolled"),
                                                   (IN, "gate: implementing .worktrees/p")]),
             rec(child, parent=parent, notes=[(LATER, "started")]))
    result = ta.lookup(TRIAL, t, child)
    assert result.line.startswith("not enrolled: unit")
    assert result.writes == [(child, f"arm: {T} — unit {origin} — not enrolled")]


def test_a_task_with_an_earlier_start_moved_under_an_enrolled_root_leaves_it_enrolled():
    root = pick("on")
    t = tree(rec(root, process="planned", notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow on")]),
             rec("tack-f00001", parent=root, notes=[(BEFORE, "started")]))
    assert ta.lookup(TRIAL, t, "tack-f00001").line == f"{T}: flow on (unit {root})"


def test_check_refuses_a_recorded_arm_that_contradicts_the_function():
    root = pick("on")
    t = tree(rec(root, notes=[(IN, "started"), (IN, f"arm: {T} — unit {root} — flow off")]))
    with pytest.raises(ta.TrialError, match="contradicts"):
        ta.lookup(TRIAL, t, root)


def test_check_refuses_a_decision_that_contradicts_the_function():
    root = pick("on")
    t = tree(rec(root, notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow off")]))
    with pytest.raises(ta.TrialError, match="contradicts"):
        ta.check(TRIAL, t)


def test_lookup_on_a_missing_task_raises():
    with pytest.raises(ta.MissingTask):
        ta.lookup(TRIAL, tree(), "tack-ffffff")


FAKE_TASKS = """#!/usr/bin/env python3
import json, os, sys, time
store = os.environ["FAKE_TASKS_STORE"]
data = json.load(open(store))
cmd, args = sys.argv[1], [a for a in sys.argv[2:] if a != "--json"]
with open(os.environ["FAKE_TASKS_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("TASKS_FORMAT") == "pretty" and "--json" not in sys.argv:
    print("---\\nid: pretty output, not JSON")
elif cmd == "list":
    print(json.dumps({"tasks": [{"id": i} for i in data]}))
elif cmd == "show":
    if barrier := os.environ.get("FAKE_TASKS_BARRIER_DIR"):
        need = int(os.environ["FAKE_TASKS_BARRIER_NEED"])
        active = os.path.join(barrier, f"active.{args[0]}")
        open(active, "w").close()
        try:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                n = sum(name.startswith("active.") for name in os.listdir(barrier))
                with open(os.path.join(barrier, "counts.log"), "a") as counts:
                    counts.write(f"{n}\\n")
                if n >= need:
                    open(os.path.join(barrier, "met"), "w").close()
                if os.path.exists(os.path.join(barrier, "met")):
                    break
                time.sleep(0.01)
            if delay := float(os.environ.get("FAKE_TASKS_SHOW_DELAY", "0")):
                time.sleep(delay)
        finally:
            os.unlink(active)
    if args[0] in os.environ.get("FAKE_TASKS_FAIL_SHOW", "").split(","):
        print(f"boom on {args[0]}", file=sys.stderr)
        sys.exit(1)
    if args[0] in os.environ.get("FAKE_TASKS_BAD_SHOW", "").split(","):
        print("not json")
        sys.exit(0)
    wanted = args[0]
    prefix, sep, rest = wanted.partition("-")
    aliases = json.loads(os.environ.get("FAKE_TASKS_ALIASES", "{}"))
    if sep and prefix in aliases:
        wanted = aliases[prefix] + "-" + rest
    elif not sep:
        wanted = next((i for i in data if i.partition("-")[2] == wanted), wanted)
    if wanted not in data:
        print(json.dumps({"error": {"kind": "task_not_found", "detail": f"task {args[0]} not found"}}), file=sys.stderr)
        sys.exit(1)
    print(json.dumps({"task": data[wanted]}))
elif cmd == "note":
    data[args[0]]["notes"].append({"at": "2026-10-06T12:00:00Z", "by": "main", "text": args[1]})
    json.dump(data, open(store, "w"))
    print(json.dumps({"ok": True}))
elif cmd == "resolve":
    aliases = json.loads(os.environ.get("FAKE_TASKS_ALIASES", "{}"))
    live = os.environ.get("FAKE_TASKS_LIVE", "tack,obs,relay,flows").split(",")
    results = []
    for p in args:
        if p in aliases:
            results.append({"input": p, "kind": "prefix", "status": "resolved", "prefix": aliases[p], "alias": p})
        elif p in live:
            results.append({"input": p, "kind": "prefix", "status": "resolved", "prefix": p})
        else:
            results.append({"input": p, "kind": "prefix", "status": "unregistered", "prefix": p})
    print(json.dumps({"results": results, "warnings": []}))
"""


@pytest.fixture
def fake_tasks(tmp_path, monkeypatch):
    exe = tmp_path / "tasks"
    exe.write_text(FAKE_TASKS)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    store, log = tmp_path / "store.json", tmp_path / "log.jsonl"
    log.write_text("")
    monkeypatch.setenv("FAKE_TASKS_STORE", str(store))
    monkeypatch.setenv("FAKE_TASKS_LOG", str(log))
    monkeypatch.chdir(tmp_path)

    def load(*records):
        store.write_text(json.dumps({r["id"]: r for r in records}))
        return ta.Tasks(str(exe))
    load.store, load.log = store, log
    return load


def trials_dir(tmp_path):
    d = tmp_path / "trials"
    d.mkdir(exist_ok=True)
    (d / "flow-trial-1.md").write_text(TRIAL_TEXT)
    return d


RENAMED = {"FAKE_TASKS_LIVE": "hq,obs,relay,flows", "FAKE_TASKS_ALIASES": json.dumps({"tack": "hq", "ai": "hq"})}


def renamed(monkeypatch):
    """The fake registry after `tasks rename tack hq`, with the older alias ai also on hq."""
    for name, value in RENAMED.items():
        monkeypatch.setenv(name, value)


def hq(task_id):
    return "hq-" + task_id.partition("-")[2]


def planted():
    """The first `tack-a0000N` whose tack- and hq- spellings hash to different arms."""
    for n in range(1000):
        tid = f"tack-a{n:05x}"
        if ta.arm_of(T, tid) != ta.arm_of(T, hq(tid)):
            return tid
    raise AssertionError("no id found")


def calls(fake_tasks):
    return [json.loads(line) for line in fake_tasks.log.read_text().splitlines()]


def renamed_names():
    """The map a census run builds after the rename: it never asks about hq itself."""
    return ta.Names({"tack": "hq", "ai": "hq", "obs": "obs"}, TRIAL.projects)


def test_main_lookup_writes_the_notes_through_tasks(fake_tasks, tmp_path, capsys):
    root = pick("on")
    tasks = fake_tasks(rec(root, process="planned", notes=[(IN, "started")]))
    code = ta.main([root], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6))
    assert code == 0
    assert capsys.readouterr().out.strip() == f"{T}: flow on (unit {root})"
    notes = [n["text"] for n in json.loads(fake_tasks.store.read_text())[root]["notes"]]
    assert notes[-2:] == [f"trial: {T} — enrolled — flow on", f"arm: {T} — unit {root} — flow on"]


def test_main_outside_any_trial_writes_nothing(tmp_path, capsys):
    store = Store(rec("relay-000001", notes=[(IN, "started")]))
    code = ta.main(["relay-000001"], tasks=store, flow=store, trials_dir=trials_dir(tmp_path),
                   default_file=default_arm(tmp_path, "off"), today=dt.date(2026, 10, 6))
    assert (code, capsys.readouterr().out.strip()) == (0, "not enrolled: no trial for relay — flow off (default; scope: code)")
    assert [call[0] for call in store.calls] == ["show", "resolve", "flow-state"]


def test_main_strips_trailing_periods(fake_tasks, tmp_path, capsys):
    root = pick("off")
    tasks = fake_tasks(rec(root, notes=[(IN, "started")]))
    assert ta.main([root + ".."], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 0
    assert capsys.readouterr().out.strip() == f"{T}: flow off (unit {root})"


def test_main_exit_codes(fake_tasks, tmp_path, capsys):
    tasks = fake_tasks(rec("tack-000001", notes=[(IN, "started")]))
    assert ta.main(["tack-ffffff"], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 1
    d = trials_dir(tmp_path)
    (d / "b.md").write_text(TRIAL_TEXT.replace("id: flow-trial-1", "id: flow-trial-2"))
    assert ta.main(["tack-000001"], tasks=tasks, trials_dir=d, today=dt.date(2026, 10, 6)) == 2


def test_the_client_forces_json_when_pretty_output_is_configured(fake_tasks, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TASKS_FORMAT", "pretty")
    root = pick("on")
    tasks = fake_tasks(rec(root, process="planned", notes=[(IN, "started")]))
    assert ta.main([root], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 0
    assert capsys.readouterr().out.strip() == f"{T}: flow on (unit {root})"


def test_records_reads_the_local_checkout_for_its_own_prefix(fake_tasks, tmp_path, monkeypatch):
    tasks = fake_tasks(rec("tack-000001"))
    monkeypatch.setattr(ta, "local_prefix", lambda cwd=None: "tack")
    tasks.records("tack")
    tasks.records("obs")
    calls = [json.loads(line) for line in fake_tasks.log.read_text().splitlines() if line.startswith('["list"')]
    assert all("--json" in call for call in calls)
    assert "--project" not in calls[0]
    assert calls[1][calls[1].index("--project") + 1] == "obs"


def test_records_runs_shows_concurrently_and_preserves_order(fake_tasks, tmp_path, monkeypatch):
    ids = ["tack-000003", "tack-000001", "tack-000005", "tack-000002", "tack-000006", "tack-000004"]
    records = [rec(tid) for tid in ids]
    tasks = fake_tasks(*records)
    barrier = tmp_path / "barrier"
    barrier.mkdir()
    monkeypatch.setenv("FAKE_TASKS_BARRIER_DIR", str(barrier))
    monkeypatch.setenv("FAKE_TASKS_BARRIER_NEED", "2")

    out = tasks.records("tack")

    assert list(out) == ids
    assert out == {r["id"]: r for r in records}
    assert (barrier / "met").exists()


def test_records_bounds_concurrent_shows(fake_tasks, tmp_path, monkeypatch):
    ids = [f"tack-00000{i}" for i in range(1, 7)]
    tasks = fake_tasks(*(rec(tid) for tid in ids))
    barrier = tmp_path / "barrier"
    barrier.mkdir()
    monkeypatch.setattr(ta, "SHOW_WORKERS", 2)
    monkeypatch.setenv("FAKE_TASKS_BARRIER_DIR", str(barrier))
    monkeypatch.setenv("FAKE_TASKS_BARRIER_NEED", "2")
    monkeypatch.setenv("FAKE_TASKS_SHOW_DELAY", "0.02")

    out = tasks.records("tack")

    assert list(out) == ids
    observed = [int(line) for line in (barrier / "counts.log").read_text().splitlines()]
    assert max(observed) == 2


def test_records_fails_with_trial_error_on_first_failed_show(fake_tasks, monkeypatch):
    ids = ["tack-000001", "tack-000002", "tack-000003", "tack-000004", "tack-000005"]
    tasks = fake_tasks(*(rec(tid) for tid in ids))
    monkeypatch.setenv("FAKE_TASKS_FAIL_SHOW", "tack-000002,tack-000004")

    with pytest.raises(ta.TrialError, match="tasks show --json failed: boom on tack-000002"):
        tasks.records("tack")


def test_records_fails_with_trial_error_on_malformed_show(fake_tasks, monkeypatch):
    ids = ["tack-000001", "tack-000002", "tack-000003"]
    tasks = fake_tasks(*(rec(tid) for tid in ids))
    monkeypatch.setenv("FAKE_TASKS_BAD_SHOW", "tack-000002")

    with pytest.raises(ta.TrialError, match="tasks list/show output for tack is not the expected JSON"):
        tasks.records("tack")


def test_records_returns_empty_dict_for_empty_project(fake_tasks):
    assert fake_tasks().records("tack") == {}


def test_local_prefix_reads_the_checkout_config(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / ".config.toml").write_text('prefix = "obs"\n')
    assert ta.local_prefix(tmp_path) == "obs"
    bare = tmp_path / "bare"
    subprocess.run(["git", "init", "-q", str(bare)], check=True)
    assert ta.local_prefix(bare) is None


def enrolled(root, arm, *extra_notes, process="planned"):
    return rec(root, process=process, notes=[(IN, "started"), (IN, f"trial: {T} — enrolled — flow {arm}"),
                                             (IN, f"arm: {T} — unit {root} — flow {arm}"), *extra_notes])


def test_census_lists_enrolled_units_with_members_and_state():
    root = pick("on")
    t = tree(enrolled(root, "on", (IN, "gate: implementing .worktrees/x"), ("2026-11-01T00:00:00Z", "done")),
             rec("tack-f00001", parent=root, notes=[(IN, "started"), (IN, "gate: scoped — step"),
                                                    ("2026-10-20T00:00:00Z", "done")]))
    out = ta.census(TRIAL, t, TRIAL.close_by)
    [unit] = out["units"]
    assert unit["root"] == root and unit["arm"] == "on" and unit["decision"] == "recorded"
    assert unit["state"] == "done" and unit["first_done"] == "2026-11-01T00:00:00Z"
    assert [m["task"] for m in unit["members"]] == [root, "tack-f00001"]
    assert unit["treated"] is True and unit["compliant"] is True
    assert unit["stratum"]["project"] == "tack"
    assert out["decided_late"] == {"on": 0, "off": 0}


def test_scoped_gates_alone_leave_a_unit_untreated():
    root = pick("on")
    t = tree(enrolled(root, "on", (IN, "gate: scoped — adopted"), (LATER, "done")))
    [unit] = ta.census(TRIAL, t, TRIAL.close_by)["units"]
    assert (unit["treated"], unit["compliant"]) == (False, False)


def test_dropped_and_open_units_are_unassessable():
    a, b = pick("off"), pick("off", skip=(pick("off"),))
    t = tree(enrolled(a, "off", (LATER, "dropped"), process="direct"),
             enrolled(b, "off", process="direct"))
    units = {u["root"]: u for u in ta.census(TRIAL, t, TRIAL.close_by)["units"]}
    assert (units[a]["state"], units[a]["compliant"]) == ("dropped", None)
    assert (units[b]["state"], units[b]["compliant"]) == ("open", None)


def test_a_unit_with_no_lookups_is_decided_late():
    root = pick("off")
    t = tree(rec(root, notes=[(IN, "started"), (LATER, "done")]))
    out = ta.census(TRIAL, t, TRIAL.close_by)
    assert out["units"][0]["decision"] == "decided late"
    assert out["decided_late"] == {"on": 0, "off": 1}


def test_not_enrolled_units_are_left_out():
    root = pick("on")
    t = tree(rec(root, notes=[(BEFORE, "started")]))
    assert ta.census(TRIAL, t, TRIAL.close_by)["units"] == []


def test_a_moved_task_stays_in_its_recorded_unit_and_breaks_compliance():
    on_root, off_root, task = pick("on"), pick("off"), "tack-f00001"
    t = tree(enrolled(on_root, "on", (IN, "gate: implementing x"), (LATER, "done")),
             enrolled(off_root, "off", (LATER, "done")),
             rec(task, parent=off_root, notes=[(IN, "started"), (IN, f"arm: {T} — unit {on_root} — flow on"),
                                               (IN, f"arm: {T} — moved to unit {off_root} — flow off")]))
    out = ta.census(TRIAL, t, TRIAL.close_by)
    units = {u["root"]: u for u in out["units"]}
    assert task in [m["task"] for m in units[on_root]["members"]]
    assert task not in [m["task"] for m in units[off_root]["members"]]
    assert units[on_root]["compliant"] is False
    assert out["conflicts"] == [{"task": task, "recorded": on_root, "computed": off_root}]


def test_an_override_breaks_compliance():
    root = pick("off")
    t = tree(enrolled(root, "off", (IN, f"arm: {T} — override: user asked to stop"),
                      (LATER, "done"), process="direct"))
    [unit] = ta.census(TRIAL, t, TRIAL.close_by)["units"]
    assert (unit["treated"], unit["compliant"]) == (False, False)


def test_census_state_reads_close_by_and_keeps_the_first_done_date():
    root = pick("off")
    t = tree(enrolled(root, "off", ("2026-10-10T00:00:00Z", "done"), ("2026-12-15T00:00:00Z", "resumed"),
                      ("2027-01-11T00:00:00Z", "done"), process="direct"))
    [unit] = ta.census(TRIAL, t, TRIAL.close_by)["units"]
    assert unit["first_done"] == "2026-10-10T00:00:00Z"
    assert unit["state"] == "open" and unit["reopened"] is True


def test_a_root_moved_after_a_child_first_lookup_stays_in_its_unit_in_the_census():
    t, root, off_root, child, _, _ = child_first_then_root_moved()
    t.records[root]["notes"].append({"at": LATER, "by": "main", "text": "done"})
    units = {u["root"]: u for u in ta.census(TRIAL, t, TRIAL.close_by)["units"]}
    assert [m["task"] for m in units[root]["members"]] == [root, child]
    assert units[root]["members"][0]["moves"] == [{"unit": off_root, "arm": "off"}]
    assert units[root]["compliant"] is False
    assert root not in [m["task"] for m in units[off_root]["members"]]


def test_evidence_after_the_cutoff_leaves_the_census_unchanged():
    root = pick("on")
    before = tree(enrolled(root, "on", (LATER, "done")))
    after = tree(enrolled(root, "on", (LATER, "done"), ("2027-01-20T00:00:00Z", "gate: implementing late"),
                          ("2027-01-21T00:00:00Z", f"arm: {T} — override: late"),
                          ("2027-01-22T00:00:00Z", f"arm: {T} — moved to unit tack-ffffff — flow off")))
    assert ta.census(TRIAL, after, TRIAL.close_by) == ta.census(TRIAL, before, TRIAL.close_by)
    [unit] = ta.census(TRIAL, after, TRIAL.close_by)["units"]
    assert (unit["treated"], unit["compliant"]) == (False, False)


def test_compliance_and_status_lines_flag_a_halt():
    units = [{"root": f"tack-{i}", "arm": "on", "state": "done", "treated": i >= 4, "compliant": i >= 4}
             for i in range(16)] + \
            [{"root": f"obs-{i}", "arm": "off", "state": "done", "treated": False, "compliant": True}
             for i in range(15)]
    summary = ta.compliance(units)
    assert summary["on"] == {"enrolled": 16, "assessable": 16, "compliant": 12, "rate": 0.75}
    lines = ta.status_lines(TRIAL, {"as_of": "2026-11-20", "units": units})
    assert any(line.startswith("halt: compliance below 0.8 in on") for line in lines)
    assert any("docs/trials.md#halt" in line for line in lines if line.startswith("halt:"))


def test_trial_status_reflows_summary_and_rows_at_narrow_width():
    units = [{"root": "tack-000001", "arm": "on", "state": "done",
              "treated": True, "compliant": True}]
    lines = ta.status_lines(TRIAL, {"as_of": "2026-11-20", "units": units}, width=32)
    assert lines[0].startswith(TRIAL.id)
    assert any("tack-000001" in line for line in lines)
    assert any("1 compliant" in line for line in lines)
    assert all(len(line) <= 32 for line in lines)


def test_main_census_reads_every_trial_project(fake_tasks, tmp_path, capsys):
    tack_root, obs_root = pick("on"), pick("off", prefix="obs")
    tasks = fake_tasks(enrolled(tack_root, "on", (LATER, "done")),
                       enrolled(obs_root, "off", (LATER, "done"), process="direct"))
    assert ta.main(["census", T], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2027, 2, 20)) == 0
    out = json.loads(capsys.readouterr().out)
    assert sorted(u["root"] for u in out["units"]) == sorted([tack_root, obs_root])
    assert out["as_of"] == "2027-01-10"


def test_the_shipped_trial_file_loads_with_the_spec_dates():
    [trial] = [t for t in ta.load_trials(ta.TRIALS) if t.id == "flow-trial-1"]
    assert trial.projects == ("tack", "obs")
    assert trial.enroll == (dt.date(2026, 10, 5), dt.date(2026, 11, 19))
    assert (trial.close_by, trial.follow_up_to, trial.read_on) == (
        dt.date(2026, 12, 31), dt.date(2027, 1, 30), dt.date(2027, 2, 6))
    assert trial.follow_up_to - trial.close_by == dt.timedelta(days=30)


# --- final review fixes (F1-F11) ---

def test_the_shipped_trial_file_parses_without_yaml():
    assert [t.id for t in ta.load_trials(ta.TRIALS)] == ["flow-trial-1"]
    assert "import yaml" not in SCRIPT.read_text()


def test_unquoted_arms_are_strings_not_booleans():
    trial = ta.parse_trial(TRIAL_TEXT.replace('arms: ["on", "off"]', "arms: [on, off]"), "fixture")
    assert trial.factor == "flow"
    assert ta.parse_frontmatter("a: [on, 'off', \"x\"]\nb: 'q'\n\nc: plain\n", "f") == {
        "a": ["on", "off", "x"], "b": "q", "c": "plain"}


@pytest.mark.parametrize("front", ["id flow-trial-1", "a: [on, off", "a:\n  b: 1", "  a: 1", "a: 1\njunk"])
def test_malformed_frontmatter_raises_trial_error(front):
    with pytest.raises(ta.TrialError, match="fixture"):
        ta.parse_trial(f"---\n{front}\n---\n", "fixture")


def test_the_script_runs_where_yaml_cannot_be_imported(tmp_path):
    code = ("import sys, runpy; sys.modules['yaml'] = None; sys.argv = ['trial-arm', 'relay-000001']; "
            f"runpy.run_path({str(SCRIPT)!r}, run_name='__main__')")
    r = run_script(tmp_path, ["-c", code], rec("relay-000001", notes=[(IN, "started")]))
    shipped = ta.load_default(ta.DEFAULT_ARM)
    assert (r.returncode, r.stdout.strip()) == (
        0, f"not enrolled: no trial for relay — flow {shipped.arm} (default; scope: code)"), r.stderr


def write_exe(tmp_path, body):
    exe = tmp_path / "badtasks"
    exe.write_text("#!/bin/sh\n" + body)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


def test_main_exits_2_when_tasks_prints_non_json(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    tasks = ta.Tasks(write_exe(tmp_path, "echo not json\n"))
    assert ta.main(["tack-ffffff"], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 2
    assert "tasks show output for tack-ffffff" in capsys.readouterr().err


def test_main_exits_2_when_tasks_json_lacks_fields(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    tasks = ta.Tasks(write_exe(tmp_path, "echo '{}'\n"))
    assert ta.main(["tack-ffffff"], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 2


def test_main_exits_2_when_tasks_is_missing(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    tasks = ta.Tasks(str(tmp_path / "nonexistent"))
    assert ta.main(["tack-ffffff"], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 2
    assert "nonexistent" in capsys.readouterr().err


def test_local_prefix_exits_2_when_git_is_missing(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(ta.TrialError, match="git"):
        ta.local_prefix(str(tmp_path))


def test_a_parent_cycle_is_refused_by_lookup_and_census():
    a, b = "tack-aaaaa1", "tack-aaaaa2"
    t = tree(rec(a, parent=b, notes=[(IN, "started")]), rec(b, parent=a, notes=[(IN, "started")]))
    with pytest.raises(ta.TrialError, match="cycle"):
        ta.lookup(TRIAL, t, a)
    with pytest.raises(ta.TrialError, match="cycle"):
        ta.census(TRIAL, t, dt.date(2026, 12, 1))


def test_load_trials_refuses_a_missing_directory_but_not_an_empty_one(tmp_path):
    assert ta.load_trials(tmp_path) == []
    with pytest.raises(ta.TrialError, match="missing"):
        ta.load_trials(tmp_path / "missing")


def test_a_prose_gate_note_does_not_gate_a_task():
    prose = rec("tack-aaaaa1", notes=[(IN, "gate: and more")])
    real = rec("tack-aaaaa2", notes=[(IN, "gate: planned")])
    assert not ta.gated(prose) and ta.gated(real)
    assert ta.gates_past_scoped(prose) == [] and ta.gates_past_scoped(real) == ["planned"]


def test_closed_counts_as_treated():
    assert "closed" in ta.TREATED


def test_lifecycle_reads_notes_in_time_order():
    task = rec("tack-aaaaa1", notes=[(LATER, "done"), (IN, "started")])
    assert ta.first_start(task) == dt.datetime(2026, 10, 6, 10, tzinfo=dt.timezone.utc)
    assert ta.state_on(task, dt.date(2026, 10, 7)) == "open"
    assert ta.state_on(task, dt.date(2026, 12, 2)) == "done"
    assert ta.first_done(task) is not None


def test_override_notes_accept_hand_written_separators():
    for sep in ("—", "–", "--", "-"):
        task = rec("tack-aaaaa1", notes=[(IN, f"arm: {T} {sep} override: user said so")])
        assert ta.overridden(task, T), sep


def test_census_refuses_a_unit_whose_root_has_no_record():
    ghost = "tack-zzzzzz"
    arm = ta.arm_of(T, ghost)
    child = rec("tack-aaaaa1", notes=[(IN, "started"), (IN, f"arm: {T} — unit {ghost} — flow {arm}")])
    with pytest.raises(ta.TrialError, match=ghost):
        ta.census(TRIAL, tree(child), dt.date(2026, 12, 1))


# --- identity across a rename (evals/trial-identity.md) ---

def test_names_without_a_rename_are_the_identity():
    n = ta.Names({"tack": "tack", "obs": "obs"}, TRIAL.projects)
    assert n.trial_id("tack-a00001") == n.canonical("tack-a00001") == "tack-a00001"
    assert n.live("obs") == "obs"


def test_names_map_the_live_prefix_and_an_older_alias_to_the_listed_one():
    n = renamed_names()
    assert n.trial_id("hq-a00001") == n.trial_id("ai-a00001") == n.trial_id("tack-a00001") == "tack-a00001"
    assert n.canonical("tack-a00001") == "hq-a00001"
    assert n.canonical("obs-a00001") == "obs-a00001"
    assert n.live("tack") == "hq"


def test_names_recognise_a_live_prefix_nobody_asked_about():
    n = ta.Names({"tack": "hq", "obs": "obs"}, TRIAL.projects)
    assert n.trial_id("hq-a00001") == "tack-a00001"
    assert n.canonical("hq-a00001") == "hq-a00001"


def test_names_pass_an_unrelated_id_through():
    n = ta.Names({"tack": "hq", "hq": "hq", "obs": "obs", "relay": "relay"}, TRIAL.projects)
    assert n.trial_id("relay-a00001") == "relay-a00001"
    assert n.trial_id("zz-a00001") == "zz-a00001"


def test_names_refuse_two_listed_prefixes_for_one_project():
    with pytest.raises(ta.TrialError, match="one project"):
        ta.Names({"tack": "hq", "obs": "hq"}, TRIAL.projects)


def test_names_refuse_a_listed_prefix_that_was_not_resolved():
    with pytest.raises(ta.TrialError, match="obs was not resolved"):
        ta.Names({"tack": "tack"}, TRIAL.projects)


def test_resolve_prefixes_follows_aliases_and_leaves_out_an_optional_miss(fake_tasks, monkeypatch):
    renamed(monkeypatch)
    tasks = fake_tasks()
    assert ta.resolve_prefixes(tasks, {"tack", "obs"}, optional={"ai", "zz"}) == {
        "tack": "hq", "obs": "obs", "ai": "hq"}
    [call] = calls(fake_tasks)
    assert call[0] == "resolve" and "--json" in call and sorted(call[2:]) == ["ai", "obs", "tack", "zz"]


def test_resolve_prefixes_refuses_a_required_prefix_that_does_not_resolve(fake_tasks, monkeypatch):
    monkeypatch.setenv("FAKE_TASKS_LIVE", "hq,obs")
    with pytest.raises(ta.TrialError, match="project tack does not resolve"):
        ta.resolve_prefixes(fake_tasks(), {"tack", "obs"})


def test_resolve_prefixes_refuses_a_missing_answer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    exe = write_exe(tmp_path, "echo '{\"results\": [], \"warnings\": []}'\n")
    with pytest.raises(ta.TrialError, match="no answer for tack"):
        ta.resolve_prefixes(ta.Tasks(exe), {"tack"})


@pytest.mark.parametrize("answer", ['{"input": "zz", "status": "resolved"}',
                                    '{"input": "zz", "status": "resolved", "prefix": 7}',
                                    '{"input": "zz", "status": "maybe"}',
                                    '{"input": "zz"}'])
def test_resolve_prefixes_refuses_a_malformed_optional_answer(tmp_path, monkeypatch, answer):
    monkeypatch.chdir(tmp_path)
    exe = write_exe(tmp_path, f"echo '{{\"results\": [{answer}], \"warnings\": []}}'\n")
    with pytest.raises(ta.TrialError, match="malformed row"):
        ta.resolve_prefixes(ta.Tasks(exe), set(), optional={"zz"})


def test_resolve_prefixes_refuses_output_without_results(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ta.TrialError, match="tasks resolve"):
        ta.resolve_prefixes(ta.Tasks(write_exe(tmp_path, "echo '{}'\n")), {"tack"})


def test_trial_for_compares_live_prefixes():
    live_of = {"tack": "hq", "obs": "obs", "hq": "hq"}
    assert ta.trial_for([TRIAL], "hq", dt.date(2026, 10, 6), live_of) is TRIAL
    assert ta.trial_for([TRIAL], "relay", dt.date(2026, 10, 6), live_of) is None
    assert ta.trial_for([TRIAL], None, dt.date(2026, 10, 6), {"obs": "obs"}) is None


def test_overlap_compares_resolved_projects():
    other = ta.parse_trial(other_trial("hq"), "b")
    pairs = ta.overlapping_pairs([TRIAL, other])
    assert pairs == [(TRIAL, other)]
    with pytest.raises(ta.TrialError, match=r"overlap on \['hq'\]"):
        ta.refuse_overlap(pairs, {"tack": "hq", "obs": "obs", "hq": "hq"})
    ta.refuse_overlap(pairs, {"tack": "tack", "obs": "obs", "hq": "hq"})


def test_disjoint_windows_are_not_a_pair():
    assert ta.overlapping_pairs([TRIAL, ta.parse_trial(other_trial("hq", disjoint=True), "b")]) == []


def test_main_refuses_overlapping_tack_and_hq_trials(fake_tasks, tmp_path, monkeypatch, capsys):
    renamed(monkeypatch)
    d = trials_dir(tmp_path)
    (d / "b.md").write_text(other_trial("hq"))
    tasks = fake_tasks(rec("relay-000001", notes=[(IN, "started")]))
    assert ta.main(["relay-000001"], tasks=tasks, trials_dir=d, today=dt.date(2026, 10, 6)) == 2
    assert "overlap on ['hq']" in capsys.readouterr().err


def test_main_loads_disjoint_tack_and_hq_trials_without_resolving_hq(tmp_path, capsys):
    store = Store(rec("relay-000001", notes=[(IN, "started")]), live=("tack", "obs", "relay"))
    d = trials_dir(tmp_path)
    (d / "b.md").write_text(other_trial("hq", disjoint=True))
    assert ta.main(["relay-000001"], tasks=store, flow=store, trials_dir=d, default_file=default_arm(tmp_path, "off"),
                   today=dt.date(2026, 10, 6)) == 0
    assert capsys.readouterr().out.strip() == "not enrolled: no trial for relay — flow off (default; scope: code)"
    assert all("hq" not in call for call in store.calls)


def test_main_refuses_an_overlapping_pair_with_an_unresolvable_prefix(fake_tasks, tmp_path, capsys):
    d = trials_dir(tmp_path)
    (d / "b.md").write_text(other_trial("zz"))
    tasks = fake_tasks(rec("relay-000001", notes=[(IN, "started")]))
    assert ta.main(["relay-000001"], tasks=tasks, trials_dir=d, today=dt.date(2026, 10, 6)) == 2
    assert "project zz does not resolve" in capsys.readouterr().err


def closed_trial(trial_id, projects, enroll, close_by):
    """A trial long closed before flow-trial-1 opens, with dates that satisfy parse_trial."""
    close = dt.date.fromisoformat(close_by)
    follow_up = close + dt.timedelta(days=ta.FOLLOW_UP_DAYS)
    return TRIAL_TEXT.replace("id: flow-trial-1", f"id: {trial_id}").replace(
        "projects: [tack, obs]", f"projects: [{projects}]").replace(
        "enroll: 2026-10-05..2026-11-29", f"enroll: {enroll}").replace(
        "close_by: 2027-01-10", f"close_by: {close_by}").replace(
        "follow_up_to: 2027-02-09", f"follow_up_to: {follow_up}").replace(
        "read_on: 2027-02-16", f"read_on: {follow_up + dt.timedelta(days=7)}")


def with_closed_overlapping_pair(tmp_path):
    """flow-trial-1 plus two closed trials that overlap each other but not it; one names
    zz, which no longer resolves."""
    d = trials_dir(tmp_path)
    (d / "old-a.md").write_text(closed_trial("old-a", "zz", "2025-01-01..2025-02-01", "2025-03-01"))
    (d / "old-b.md").write_text(closed_trial("old-b", "obs", "2025-02-01..2025-03-01", "2025-04-01"))
    return d


def test_a_closed_overlapping_pair_never_blocks_a_lookup_or_status_of_an_active_trial(tmp_path, capsys):
    d = with_closed_overlapping_pair(tmp_path)
    store = Store(rec("relay-000001", notes=[(IN, "started")]))
    assert ta.main(["relay-000001"], tasks=store, flow=store, trials_dir=d, default_file=default_arm(tmp_path, "off"),
                   today=dt.date(2026, 10, 6)) == 0
    assert capsys.readouterr().out.strip() == "not enrolled: no trial for relay — flow off (default; scope: code)"
    assert ta.main(["status", T], tasks=store, trials_dir=d, today=dt.date(2026, 10, 6)) == 0
    assert all("zz" not in call for call in store.calls)


def test_a_closed_overlapping_pair_never_blocks_a_census_of_another_trial(fake_tasks, tmp_path, capsys):
    d = with_closed_overlapping_pair(tmp_path)
    assert ta.main(["census", T], tasks=fake_tasks(), trials_dir=d, today=dt.date(2027, 2, 20)) == 0
    assert json.loads(capsys.readouterr().out)["units"] == []


def test_a_census_of_a_trial_in_the_closed_pair_still_refuses_its_unresolvable_partner(fake_tasks, tmp_path,
                                                                                         capsys):
    d = with_closed_overlapping_pair(tmp_path)
    assert ta.main(["census", "old-b"], tasks=fake_tasks(), trials_dir=d, today=dt.date(2026, 10, 6)) == 2
    assert "project zz does not resolve" in capsys.readouterr().err


def test_main_on_a_flows_task_refuses_when_a_listed_prefix_cannot_resolve(fake_tasks, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_TASKS_LIVE", "obs,flows")
    assert ta.main(["flows-000001"], tasks=fake_tasks(rec("flows-000001")), trials_dir=trials_dir(tmp_path),
                   today=dt.date(2026, 10, 6)) == 2
    assert "project tack does not resolve" in capsys.readouterr().err


def test_main_on_an_unregistered_prefix_is_not_enrolled(tmp_path, capsys):
    for arg, prefix in (("zz-000001", "zz"), ("4f2a9c", "4f2a9c")):
        store = Store(rec(arg, notes=[(IN, "started")]))
        assert ta.main([arg], tasks=store, flow=store, trials_dir=trials_dir(tmp_path),
                       default_file=default_arm(tmp_path, "on"), today=dt.date(2026, 10, 6)) == 0
        assert capsys.readouterr().out.strip() == f"not enrolled: no trial for {prefix} — flow on (default; scope: code)"


def test_trial_records_put_ids_parents_and_note_units_in_trial_form():
    source = {"hq-000002": rec("hq-000002", parent="hq-000001", notes=[
        (IN, f"arm: {T} — unit hq-000001 — flow on"),
        (IN, f"arm: {T} — moved to unit ai-000003 — flow off"),
        (IN, "unit hq-000001 in prose")])}
    out = ta.trial_records(source, renamed_names())
    assert list(out) == ["tack-000002"]
    task = out["tack-000002"]
    assert (task["id"], task["parent"]) == ("tack-000002", "tack-000001")
    assert [n["text"] for n in task["notes"]] == [f"arm: {T} — unit tack-000001 — flow on",
                                                  f"arm: {T} — moved to unit tack-000003 — flow off",
                                                  "unit hq-000001 in prose"]
    assert source["hq-000002"]["id"] == "hq-000002"


def test_main_on_any_spelling_returns_the_recorded_arm_and_writes_nothing(fake_tasks, tmp_path, monkeypatch, capsys):
    renamed(monkeypatch)
    root = planted()
    arm = ta.arm_of(T, root)
    tasks = fake_tasks(dict(enrolled(root, arm), id=hq(root)))
    for spelled in (hq(root), root, "ai-" + root.partition("-")[2]):
        assert ta.main([spelled], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 0
        assert capsys.readouterr().out.strip() == f"{T}: flow {arm} (unit {root})"
    lists = [call for call in calls(fake_tasks) if call[0] == "list"]
    assert lists and all(call[call.index("--project") + 1] == "hq" for call in lists)
    assert not [call for call in calls(fake_tasks) if call[0] == "note"]


def test_a_child_added_after_the_rename_writes_tack_units_to_hq_targets(fake_tasks, tmp_path, monkeypatch, capsys):
    renamed(monkeypatch)
    root = planted()
    arm = ta.arm_of(T, root)
    child = "hq-f00001"
    tasks = fake_tasks(dict(enrolled(root, arm), id=hq(root)), rec(child, parent=hq(root), notes=[(IN, "started")]))
    assert ta.main([child], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 0
    assert capsys.readouterr().out.strip() == f"{T}: flow {arm} (unit {root})"
    store = json.loads(fake_tasks.store.read_text())
    assert store[child]["notes"][-1]["text"] == f"arm: {T} — unit {root} — flow {arm}"


def test_a_unit_first_started_after_the_rename_hashes_its_listed_form(fake_tasks, tmp_path, monkeypatch, capsys):
    renamed(monkeypatch)
    root = planted()
    arm = ta.arm_of(T, root)
    tasks = fake_tasks(rec(hq(root), process="planned", notes=[(IN, "started")]))
    assert ta.main([hq(root)], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 0
    assert capsys.readouterr().out.strip() == f"{T}: flow {arm} (unit {root})"
    notes = [n["text"] for n in json.loads(fake_tasks.store.read_text())[hq(root)]["notes"]]
    assert notes[-2:] == [f"trial: {T} — enrolled — flow {arm}", f"arm: {T} — unit {root} — flow {arm}"]


def test_main_on_a_host_without_the_alias_exits_2_and_writes_nothing(fake_tasks, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_TASKS_LIVE", "hq,obs,relay")
    tasks = fake_tasks(rec("hq-a00001", notes=[(IN, "started")]))
    assert ta.main(["hq-a00001"], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 2
    assert "project tack does not resolve" in capsys.readouterr().err
    assert not [call for call in calls(fake_tasks) if call[0] in ("list", "note")]


def test_records_read_the_local_checkout_under_the_live_prefix(fake_tasks, tmp_path, monkeypatch, capsys):
    renamed(monkeypatch)
    monkeypatch.setattr(ta, "local_prefix", lambda cwd=None: "hq")
    root = planted()
    tasks = fake_tasks(dict(enrolled(root, ta.arm_of(T, root)), id=hq(root)))
    assert ta.main([hq(root)], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2026, 10, 6)) == 0
    lists = [call for call in calls(fake_tasks) if call[0] == "list"]
    assert lists and all("--project" not in call for call in lists)


def test_census_units_carry_their_trial_id():
    root = pick("on")
    [unit] = ta.census(TRIAL, tree(enrolled(root, "on", (LATER, "done"))), TRIAL.close_by)["units"]
    assert unit["unit"] == unit["root"] == root


def test_published_census_is_canonical_and_keeps_the_trial_id():
    report = {"trial": T, "as_of": "2027-01-10", "close_by": "2027-01-10", "decided_late": {"on": 0, "off": 0},
              "units": [{"root": "tack-000001", "unit": "tack-000001", "arm": "on",
                         "stratum": {"project": "tack", "size": None, "complexity": None, "process": "planned"},
                         "members": [{"task": "tack-000002", "moves": [{"unit": "tack-000003", "arm": "on"}]}]}],
              "conflicts": [{"task": "tack-000002", "recorded": "tack-000001", "computed": "tack-000003"}]}
    out = ta.published(report, renamed_names())
    [unit] = out["units"]
    assert (unit["root"], unit["unit"], unit["stratum"]["project"]) == ("hq-000001", "tack-000001", "hq")
    assert unit["members"] == [{"task": "hq-000002", "moves": [{"unit": "hq-000003", "arm": "on"}]}]
    assert out["conflicts"] == [{"task": "hq-000002", "recorded": "hq-000001", "computed": "hq-000003"}]
    assert report["units"][0]["root"] == "tack-000001"


def test_main_census_after_a_rename_is_canonical(fake_tasks, tmp_path, monkeypatch, capsys):
    renamed(monkeypatch)
    root, obs_root = planted(), pick("off", prefix="obs")
    arm = ta.arm_of(T, root)
    tasks = fake_tasks(dict(enrolled(root, arm, (LATER, "done")), id=hq(root)),
                       enrolled(obs_root, "off", (LATER, "done"), process="direct"))
    assert ta.main(["census", T], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2027, 2, 20)) == 0
    by_root = {u["root"]: u for u in json.loads(capsys.readouterr().out)["units"]}
    assert set(by_root) == {hq(root), obs_root}
    assert (by_root[hq(root)]["unit"], by_root[hq(root)]["arm"]) == (root, arm)
    assert by_root[hq(root)]["stratum"]["project"] == "hq"
    assert by_root[hq(root)]["members"][0]["task"] == hq(root)
    assert by_root[obs_root]["unit"] == obs_root


def test_main_status_after_a_rename_prints_canonical_roots(fake_tasks, tmp_path, monkeypatch, capsys):
    renamed(monkeypatch)
    root = planted()
    tasks = fake_tasks(dict(enrolled(root, ta.arm_of(T, root), (LATER, "done")), id=hq(root)))
    assert ta.main(["status", T], tasks=tasks, trials_dir=trials_dir(tmp_path), today=dt.date(2027, 2, 20)) == 0
    lines = capsys.readouterr().out.splitlines()
    assert any(line.startswith(f"{hq(root)} flow {ta.arm_of(T, root)}") for line in lines)


def test_main_census_on_a_host_without_the_alias_exits_2(fake_tasks, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FAKE_TASKS_LIVE", "hq,obs")
    assert ta.main(["census", T], tasks=fake_tasks(), trials_dir=trials_dir(tmp_path), today=dt.date(2027, 2, 20)) == 2
    assert "project tack does not resolve" in capsys.readouterr().err


# --- routing: the default arm, ongoing flow work and the trial through read_on ---

class Store:
    """Task records in memory, answering as tasks and as flow-state (whose derivation it runs),
    so routing tests start no subprocess."""

    def __init__(self, *records, live=("tack", "obs", "relay", "flows")):
        self.data = {r["id"]: r for r in records}
        self.live = live
        self.calls = []

    def resolve(self, inputs):
        self.calls.append(("resolve", *inputs))
        return {p: {"input": p, "status": "resolved", "prefix": p} if p in self.live
                else {"input": p, "status": "unregistered", "prefix": p} for p in inputs}

    def records(self, prefix):
        self.calls.append(("list", prefix))
        return {i: r for i, r in self.data.items() if ta._prefix(i) == prefix}

    def show(self, task_id):
        self.calls.append(("show", task_id))
        if "-" not in task_id:
            task_id = next((i for i in self.data if i.partition("-")[2] == task_id), task_id)
        if task_id not in self.data:
            raise ta.MissingTask(task_id)
        return self.data[task_id]

    def note(self, task_id, text):
        self.calls.append(("note", task_id, text))
        self.data[task_id]["notes"].append({"at": LATER, "by": "main", "text": text})

    def judge(self, task_id):
        self.calls.append(("flow-state", task_id))
        record = self.data[task_id]
        children = [r for r in self.data.values() if r.get("parent") == task_id]
        d = gate_state.derive_parent(record, children) if children else gate_state.derive_leaf(record)
        return ta.FlowWork(d.state, gate_state.passed_scoped(record))


def default_arm(tmp_path, arm, scope="code"):
    path = tmp_path / "default-arm.toml"
    path.write_text(f'default = "{arm}"\nscope = "{scope}"\n')
    return path


def routing_word(line):
    """The routing the session follows: the trial's arm or the line's `flow on|off`."""
    m = re.search(r"\bflow (on|off)\b", line)
    assert m, line
    return f"flow {m.group(1)}"


SHIPPED = ta.find_trial(ta.load_trials(ta.TRIALS), T)
DAYS = (dt.date(2026, 12, 31), dt.date(2027, 1, 1), dt.date(2027, 2, 6), dt.date(2027, 2, 7))
LATE = "2026-12-20T10:00:00Z"
OFF_UNIT, ON_UNIT = pick("off"), pick("on")
OFF_CHILD = "tack-f00001"


def population():
    """flow-trial-1's enrolled units, as registered, beside unenrolled work in and out of its projects."""
    return Store(
        enrolled(OFF_UNIT, "off"),
        rec(OFF_CHILD, parent=OFF_UNIT, notes=[(LATER, "started")]),
        enrolled(ON_UNIT, "on", (IN, "gate: scoped — adopted"), (IN, "gate: implementing .worktrees/on")),
        rec("tack-e00001", notes=[(LATE, "started")]),
        rec("relay-e00001", notes=[(LATE, "started")]),
        *[rec(f"{p}-e00002", notes=[(LATE, "started"), (LATE, "gate: scoped — adopted"),
                                     (LATE, "gate: implementing .worktrees/g")]) for p in ("tack", "relay")],
        *[rec(f"{p}-e00003", process="planned", notes=[(LATE, "started"), (LATE, "gate: scoped — adopted"),
                                                        (LATE, "gate: designed docs/s.md"),
                                                        (LATE, "gate: planned docs/p.md")]) for p in ("tack", "relay")],
        *[rec(f"{p}-e00004", parent=f"{p}-e00003", step="Task 1: first step",
              notes=[(LATE, "started"), (LATE, f"gate: scoped — step of {p}-e00003 plan")]) for p in ("tack", "relay")],
        *[rec(f"{p}-e00006", parent=f"{p}-e00003", notes=[(LATE, "started")]) for p in ("tack", "relay")],
        *[rec(f"{p}-e00005", notes=[(LATE, "started"), (LATE, "gate: scoped — adopted")]) for p in ("tack", "relay")],
    )


def route(store, task_id, today, default, tmp_path, capsys):
    code = ta.main([task_id], tasks=store, flow=store, trials_dir=ta.TRIALS,
                   default_file=default_arm(tmp_path, default), today=today)
    out = capsys.readouterr()
    assert code == 0, out.err
    return out.out.strip()


def outside(prefix, today, task_id, unit=None):
    """The reason a task the trial does not govern prints on `today`."""
    if prefix == "tack" and today <= SHIPPED.read_on:
        return f"unit {unit or task_id} first started 2026-12-20, outside enroll"
    return f"no trial for {prefix}"


def test_the_routing_days_bracket_close_by_and_read_on():
    assert (SHIPPED.close_by, SHIPPED.read_on) == (DAYS[0], DAYS[2])


def test_the_shipped_default_arm_is_valid_and_scoped_to_code():
    shipped = ta.load_default(ta.DEFAULT_ARM)
    assert shipped.arm in ("on", "off") and shipped.scope == "code"


@pytest.mark.parametrize("default", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("task_id", [OFF_UNIT, OFF_CHILD])
def test_an_enrolled_off_unit_and_its_child_stay_off_through_read_on(task_id, today, default, tmp_path, capsys):
    line = route(population(), task_id, today, default, tmp_path, capsys)
    if today <= SHIPPED.read_on:
        assert line == f"{T}: flow off (unit {OFF_UNIT})"
        assert routing_word(line) == "flow off"
    else:
        assert line == f"not enrolled: no trial for tack — flow {default} (default; scope: code)"
        assert routing_word(line) == f"flow {default}"


@pytest.mark.parametrize("default", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
def test_an_enrolled_on_unit_stays_on_and_continues_after_read_on(today, default, tmp_path, capsys):
    line = route(population(), ON_UNIT, today, default, tmp_path, capsys)
    if today <= SHIPPED.read_on:
        assert line == f"{T}: flow on (unit {ON_UNIT})"
    else:
        assert line == "not enrolled: no trial for tack — flow on (continuing: implementing)"
    assert routing_word(line) == "flow on"


@pytest.mark.parametrize("default", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("task_id", ["tack-e00001", "relay-e00001"])
def test_unenrolled_work_in_and_out_of_trial_projects_follows_the_default(task_id, today, default, tmp_path, capsys):
    line = route(population(), task_id, today, default, tmp_path, capsys)
    reason = outside(ta._prefix(task_id), today, task_id)
    assert line == f"not enrolled: {reason} — flow {default} (default; scope: code)"
    assert routing_word(line) == f"flow {default}"


@pytest.mark.parametrize("default", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("prefix", ["tack", "relay"])
def test_unenrolled_work_gated_past_scoped_continues_under_flow(prefix, today, default, tmp_path, capsys):
    task_id = f"{prefix}-e00002"
    line = route(population(), task_id, today, default, tmp_path, capsys)
    assert line == f"not enrolled: {outside(prefix, today, task_id)} — flow on (continuing: implementing)"
    assert routing_word(line) == "flow on"


@pytest.mark.parametrize("default", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("prefix", ["tack", "relay"])
def test_a_step_of_a_planned_parent_gated_past_scoped_continues_under_flow(prefix, today, default, tmp_path, capsys):
    task_id, parent = f"{prefix}-e00004", f"{prefix}-e00003"
    line = route(population(), task_id, today, default, tmp_path, capsys)
    assert line == f"not enrolled: {outside(prefix, today, task_id, unit=parent)} — flow on (continuing: planned)"
    assert routing_word(line) == "flow on"


@pytest.mark.parametrize("default", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("prefix", ["tack", "relay"])
def test_unenrolled_work_with_only_a_scoped_gate_follows_the_default(prefix, today, default, tmp_path, capsys):
    task_id = f"{prefix}-e00005"
    line = route(population(), task_id, today, default, tmp_path, capsys)
    assert line == f"not enrolled: {outside(prefix, today, task_id)} — flow {default} (default; scope: code)"
    assert routing_word(line) == f"flow {default}"


def test_a_child_of_a_direct_parent_does_not_continue_its_flow(tmp_path, capsys):
    store = Store(rec("relay-e00010", notes=[(LATE, "started"), (LATE, "gate: scoped — adopted"),
                                             (LATE, "gate: implementing .worktrees/d")]),
                  rec("relay-e00011", parent="relay-e00010", notes=[(LATE, "started")]))
    line = route(store, "relay-e00011", DAYS[1], "off", tmp_path, capsys)
    assert line == "not enrolled: no trial for relay — flow off (default; scope: code)"


def test_a_cancelled_gate_does_not_continue_flow(tmp_path, capsys):
    store = Store(rec("relay-e00012", notes=[(LATE, "started"), (LATE, "gate: scoped — adopted"),
                                             (LATE, "gate: implementing .worktrees/c"),
                                             (LATE, "gate: implementing tree:zz")]))
    line = route(store, "relay-e00012", DAYS[1], "off", tmp_path, capsys)
    assert line == "not enrolled: no trial for relay — flow off (default; scope: code)"


@pytest.mark.parametrize("arm", ["on", "off"])
@pytest.mark.parametrize("dest", ["flows", "tack"])
def test_protect_agrees_with_lookup_for_moved_unit_descendant_in_readout(arm, dest, tmp_path, capsys):
    old, records = moved_unit(dest, arm)
    store = Store(*records)
    child = f"{dest}-d00003"
    assert route(store, child, DAYS[1], "off", tmp_path, capsys) == f"{T}: flow {arm} (unit {old})"
    assert ta.main(["protect", child], tasks=store, today=DAYS[1]) == 0
    assert json.loads(capsys.readouterr().out) == {"protected": True}
    assert not any(call[0] == "note" for call in store.calls)


@pytest.mark.parametrize("today,writes", [(DAYS[0], True), (DAYS[1], False), (DAYS[2], False)])
def test_trial_notes_are_written_through_close_by_and_never_after(today, writes, tmp_path, capsys):
    store = population()
    route(store, OFF_CHILD, today, "on", tmp_path, capsys)
    route(store, "tack-e00001", today, "on", tmp_path, capsys)
    noted = [call[1:] for call in store.calls if call[0] == "note"]
    if writes:
        assert noted == [(OFF_CHILD, f"arm: {T} — unit {OFF_UNIT} — flow off"),
                         ("tack-e00001", f"trial: {T} — not enrolled: unit tack-e00001 first started 2026-12-20, outside enroll"),
                         ("tack-e00001", f"arm: {T} — unit tack-e00001 — not enrolled")]
    else:
        assert noted == []


@pytest.mark.parametrize("text,match", [
    (None, "default-arm.toml is missing"),
    ('default = "maybe"\nscope = "code"\n', "default must be on or off"),
    ('default = "on"\nscope = "all"\n', "scope must be code"),
    ('default = "on"\n', "must set exactly default and scope"),
    ('default = "on"\nscope = "code"\nextra = 1\n', "must set exactly default and scope"),
    ("default = on\n", "cannot read default-arm.toml"),
])
def test_a_missing_or_invalid_default_arm_stops_only_default_routing(text, match, tmp_path, capsys):
    path = tmp_path / "default-arm.toml"
    if text is not None:
        path.write_text(text)

    def run(task_id):
        code = ta.main([task_id], tasks=population(), flow=population(), trials_dir=ta.TRIALS, default_file=path,
                       today=DAYS[0])
        out = capsys.readouterr()
        return code, out.out.strip(), out.err

    assert run(OFF_UNIT)[:2] == (0, f"{T}: flow off (unit {OFF_UNIT})")
    assert run(ON_UNIT)[:2] == (0, f"{T}: flow on (unit {ON_UNIT})")
    assert run("relay-e00002")[:2] == (0, "not enrolled: no trial for relay — flow on (continuing: implementing)")
    code, out, err = run("relay-e00001")
    assert (code, out) == (2, "") and match in err


def run_script(tmp_path, args, *records):
    """Run trial-arm in a subprocess against the fake tasks, with an environment built key by key."""
    exe, store, log, home = tmp_path / "tasks", tmp_path / "store.json", tmp_path / "log.jsonl", tmp_path / "home"
    exe.write_text(FAKE_TASKS)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    store.write_text(json.dumps({r["id"]: r for r in records}))
    log.write_text("")
    home.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TRIAL_ARM_TASKS": str(exe),
           "FAKE_TASKS_STORE": str(store), "FAKE_TASKS_LOG": str(log)}
    return subprocess.run([sys.executable, *args], cwd=tmp_path, text=True, capture_output=True, env=env)


def test_the_script_asks_flow_state_whether_work_continues(tmp_path):
    gated = rec("relay-e00002", notes=[(LATE, "started"), (LATE, "gate: scoped — adopted"),
                                       (LATE, "gate: implementing .worktrees/g")])
    r = run_script(tmp_path, [str(SCRIPT), "relay-e00002"], gated)
    assert (r.returncode, r.stdout.strip()) == (
        0, "not enrolled: no trial for relay — flow on (continuing: implementing)"), r.stderr


def test_the_script_continues_a_step_of_an_inconsistent_planned_parent(tmp_path):
    """flow-state exits 3 on the parent (the fake shows no children); its state still routes."""
    parent = rec("relay-e00003", process="planned", notes=[(LATE, "started"), (LATE, "gate: scoped — adopted"),
                                                           (LATE, "gate: planned docs/p.md")])
    step = rec("relay-e00004", parent="relay-e00003", step="Task 1: first step",
               notes=[(LATE, "started"), (LATE, "gate: scoped — step")])
    r = run_script(tmp_path, [str(SCRIPT), "relay-e00004"], parent, step)
    assert (r.returncode, r.stdout.strip()) == (
        0, "not enrolled: no trial for relay — flow on (continuing: planned)"), r.stderr


def test_the_script_exits_2_when_flow_state_cannot_judge(tmp_path):
    r = run_script(tmp_path, [str(SCRIPT), "relay-e0000f"], {"id": "relay-e0000f", "notes": []})
    assert r.returncode == 2 and "flow-state relay-e0000f" in r.stderr


@pytest.mark.parametrize("task_id", ["relay-e0000f", "tack-e0000f", "e0000f"])
def test_the_script_exits_1_for_a_task_tasks_cannot_find(task_id, tmp_path):
    r = run_script(tmp_path, [str(SCRIPT), task_id], rec("relay-000001", notes=[(IN, "started")]))
    assert (r.returncode, r.stdout) == (1, ""), r.stderr
    assert f"no task {task_id}" in r.stderr


def test_the_script_exits_2_for_an_id_tasks_cannot_resolve(tmp_path):
    exe = tmp_path / "bin" / "tasks"
    exe.parent.mkdir()
    exe.write_text("#!/bin/sh\necho '{\"error\": {\"kind\": \"unresolvable_id\", \"detail\": \"no project zz\"}}' >&2\nexit 1\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    home = tmp_path / "home"
    home.mkdir()
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "TRIAL_ARM_TASKS": str(exe)}
    r = subprocess.run([sys.executable, str(SCRIPT), "zz-000001"], cwd=tmp_path, text=True, capture_output=True, env=env)
    assert r.returncode == 2 and "unresolvable_id" in r.stderr


@pytest.mark.parametrize("default", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("prefix", ["tack", "relay"])
def test_an_ordinary_child_of_a_gated_planned_parent_follows_the_default(prefix, today, default, tmp_path, capsys):
    """Only a declared plan step (the tracker's step field) continues its parent's flow."""
    task_id, parent = f"{prefix}-e00006", f"{prefix}-e00003"
    line = route(population(), task_id, today, default, tmp_path, capsys)
    assert line == f"not enrolled: {outside(prefix, today, task_id, unit=parent)} — flow {default} (default; scope: code)"
    assert routing_word(line) == f"flow {default}"


@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("task_id", [OFF_UNIT, OFF_CHILD, ON_UNIT])
def test_a_short_id_routes_like_the_full_id(task_id, today, tmp_path, capsys):
    full = route(population(), task_id, today, "on", tmp_path, capsys)
    short = route(population(), task_id.partition("-")[2], today, "on", tmp_path, capsys)
    assert short == full


def second_trial(projects, enroll, close_by):
    """A registration on `projects` with valid dates, enrolling over `enroll`."""
    return closed_trial("flow-trial-2", projects, enroll, close_by)


def test_overlap_counts_each_trial_through_its_read_on():
    later = ta.parse_trial(second_trial("obs", "2027-01-20..2027-02-10", "2027-02-20"), "b")
    assert TRIAL.close_by < later.enroll[0] <= TRIAL.read_on
    assert ta.overlapping_pairs([TRIAL, later]) == [(TRIAL, later)]
    after = ta.parse_trial(second_trial("obs", "2027-02-17..2027-02-20", "2027-02-28"), "c")
    assert ta.overlapping_pairs([TRIAL, after]) == []


def test_main_refuses_a_second_trial_opening_between_close_by_and_read_on(tmp_path, capsys):
    d = trials_dir(tmp_path)
    (d / "b.md").write_text(second_trial("obs", "2027-01-20..2027-02-10", "2027-02-20"))
    store = Store(rec("obs-000001", notes=[("2027-01-21T00:00:00Z", "started")]))
    assert ta.main(["obs-000001"], tasks=store, flow=store, trials_dir=d, default_file=default_arm(tmp_path, "off"),
                   today=dt.date(2027, 1, 25)) == 2
    assert "overlap on ['obs']" in capsys.readouterr().err


# --- units across project moves (review round 2) ---

OBS_ON, OBS_OFF = pick("on", "obs"), pick("off", "obs")


def carried(old, new, arm, *, parent=None, process="planned", unit=None, decided=True):
    """The tombstone `old` and the record `new` of a move, each carrying the trial notes recorded
    before it, as `tasks move` copies them."""
    unit = unit or old
    notes = [(IN, "started"), *([(IN, f"trial: {T} — enrolled — flow {arm}")] if decided else []),
             (IN, f"arm: {T} — unit {unit} — flow {arm}")]
    tomb = rec(old, process=process, status="moved", notes=[*notes, (LATER, f"moved to {new}")])
    tomb["moved_to"] = new
    dest = rec(new, process=process, parent=parent, notes=[*notes, (LATER, f"moved from {old}")])
    dest["moved_from"] = old
    return tomb, dest


def moved_unit(dest, arm):
    """An enrolled obs unit moved to project `dest` with its descendants: the moved root, a child that
    moved with it, and a child and grandchild created after the move."""
    old = OBS_ON if arm == "on" else OBS_OFF
    root = f"{dest}-d00001"
    tomb, moved = carried(old, root, arm)
    child_tomb, moved_child = carried("obs-c00002", f"{dest}-d00004", arm, parent=root, process="direct",
                                      unit=old, decided=False)
    child_tomb["parent"] = old
    return old, [tomb, moved, child_tomb, moved_child,
                 rec(f"{dest}-d00002", parent=root, process="planned", notes=[(LATE, "started")]),
                 rec(f"{dest}-d00003", parent=f"{dest}-d00002", notes=[(LATE, "started")])]


@pytest.mark.parametrize("arm", ["on", "off"])
@pytest.mark.parametrize("today", DAYS)
@pytest.mark.parametrize("dest", ["flows", "tack"])
@pytest.mark.parametrize("member", ["d00001", "d00004", "d00002", "d00003"],
                         ids=["moved root", "child moved with it", "child after the move", "grandchild"])
def test_a_moved_unit_keeps_its_arm_for_its_root_and_every_descendant(member, dest, today, arm, tmp_path, capsys):
    old, records = moved_unit(dest, arm)
    other = "off" if arm == "on" else "on"
    line = route(Store(*records), f"{dest}-{member}", today, other, tmp_path, capsys)
    if today <= SHIPPED.read_on:
        assert line == f"{T}: flow {arm} (unit {old})"
    else:
        assert line == f"not enrolled: no trial for {dest} — flow {other} (default; scope: code)"


@pytest.mark.parametrize("arm", ["on", "off"])
@pytest.mark.parametrize("dest", ["flows", "tack"])
def test_protect_agrees_with_lookup_for_moved_unit_descendant_in_readout(arm, dest, tmp_path, capsys):
    old, records = moved_unit(dest, arm)
    store = Store(*records)
    child = f"{dest}-d00003"
    assert route(store, child, DAYS[1], "off", tmp_path, capsys) == f"{T}: flow {arm} (unit {old})"
    assert ta.main(["protect", child], tasks=store, today=DAYS[1]) == 0
    assert json.loads(capsys.readouterr().out) == {"protected": True}
    assert not any(call[0] == "note" for call in store.calls)


@pytest.mark.parametrize("today,writes", [(DAYS[0], True), (DAYS[1], False)])
@pytest.mark.parametrize("dest", ["flows", "tack"])
def test_a_descendant_of_a_moved_unit_records_its_membership_only_on_itself(dest, today, writes, tmp_path, capsys):
    old, records = moved_unit(dest, "off")
    store = Store(*records)
    route(store, f"{dest}-d00003", today, "on", tmp_path, capsys)
    noted = [call[1:] for call in store.calls if call[0] == "note"]
    assert noted == ([(f"{dest}-d00003", f"arm: {T} — unit {old} — flow off")] if writes else [])


def test_a_moved_unit_whose_root_decision_disagrees_exits_2(tmp_path, capsys):
    old, records = moved_unit("flows", "off")
    records[0]["notes"] = [n for n in records[0]["notes"] if not n["text"].startswith("trial:")]
    store = Store(*records)
    assert ta.main(["flows-d00002"], tasks=store, flow=store, trials_dir=ta.TRIALS,
                   default_file=default_arm(tmp_path, "on"), today=DAYS[0]) == 2
    assert "does not authenticate" in capsys.readouterr().err


def test_a_moved_unit_whose_root_is_missing_exits_2(tmp_path, capsys):
    old, records = moved_unit("flows", "off")
    store = Store(*records[1:])
    assert ta.main(["flows-d00002"], tasks=store, flow=store, trials_dir=ta.TRIALS,
                   default_file=default_arm(tmp_path, "on"), today=DAYS[0]) == 2
    assert f"trial unit root {old}" in capsys.readouterr().err


def reparent(store, task_id, parent, today, tmp_path, capsys):
    store.data[task_id]["parent"] = parent
    store.calls.clear()
    line = route(store, task_id, today, "on", tmp_path, capsys)
    return line, [call[1:] for call in store.calls if call[0] == "note"]


@pytest.mark.parametrize("moved", [False, True], ids=["created here", "moved here without membership"])
@pytest.mark.parametrize("dest", ["tack", "flows"])
def test_membership_recorded_after_a_move_follows_reparenting(dest, moved, tmp_path, capsys):
    if dest == "tack":
        on_unit = ON_UNIT
        units = [enrolled(ON_UNIT, "on"), enrolled(OFF_UNIT, "off")]
    else:
        on_unit = OBS_ON
        units = [*carried(OBS_ON, "flows-d00011", "on"), *carried(OBS_OFF, "flows-d00012", "off")]
    on_parent, off_parent = (ON_UNIT, OFF_UNIT) if dest == "tack" else ("flows-d00011", "flows-d00012")
    task = rec(f"{dest}-d00010", parent=on_parent, notes=[(LATE, "started")])
    extra = []
    if moved:
        task["moved_from"] = "relay-d00010"
        extra = [dict(rec("relay-d00010", status="moved", notes=[(LATE, "started")]), moved_to=task["id"])]
    store = Store(*units, task, *extra)
    first, first_notes = reparent(store, task["id"], on_parent, DAYS[0], tmp_path, capsys)
    assert first == f"{T}: flow on (unit {on_unit})"
    assert first_notes == [(task["id"], f"arm: {T} — unit {on_unit} — flow on")]
    second, second_notes = reparent(store, task["id"], off_parent, DAYS[0], tmp_path, capsys)
    # The move note names the physical root the task now runs under, as for any re-parenting.
    assert second == f"{T}: flow off (moved from unit {on_unit} to unit {off_parent})"
    assert second_notes == [(task["id"], f"arm: {T} — moved to unit {off_parent} — flow off")]


def test_membership_carried_across_a_move_follows_a_later_reparenting(tmp_path, capsys):
    tomb, task = carried(OBS_ON, "tack-d00013", "on", process="direct", unit=OBS_ON, decided=False)
    task["parent"] = OFF_UNIT
    store = Store(enrolled(OFF_UNIT, "off"), dict(rec(OBS_ON, status="moved", notes=[
        (IN, "started"), (IN, f"trial: {T} — enrolled — flow on"), (IN, f"arm: {T} — unit {OBS_ON} — flow on")])), task)
    line = route(store, "tack-d00013", DAYS[0], "on", tmp_path, capsys)
    assert line == f"{T}: flow off (moved from unit {OBS_ON} to unit {OFF_UNIT})"


@pytest.mark.parametrize("gated", [False, True])
@pytest.mark.parametrize("today", DAYS)
def test_an_unavailable_predecessor_never_blocks_routing(gated, today, tmp_path, capsys):
    gates = [(LATE, "gate: scoped — adopted"), (LATE, "gate: implementing .worktrees/m")] if gated else []
    task = rec("flows-d00020", notes=[(LATE, "started"), *gates])
    task["moved_from"] = "zz-d00020"
    line = route(Store(task), "flows-d00020", today, "off", tmp_path, capsys)
    tail = "flow on (continuing: implementing)" if gated else "flow off (default; scope: code)"
    assert line == f"not enrolled: no trial for flows — {tail}"


@pytest.mark.parametrize("answer", [{"id": None}, {"id": ""}, {"id": 7}, {}, "x", None],
                         ids=["null id", "empty id", "number id", "no id", "string", "null"])
@pytest.mark.parametrize("today", [DAYS[0], DAYS[3]])
def test_malformed_tasks_show_output_exits_2_naming_tasks_show(answer, today, tmp_path, capsys):
    store = Store(rec("relay-000001"))
    store.show = lambda task_id: answer
    assert ta.main(["relay-000001"], tasks=store, flow=store, trials_dir=ta.TRIALS,
                   default_file=default_arm(tmp_path, "off"), today=today) == 2
    assert "tasks show output for relay-000001" in capsys.readouterr().err


@pytest.mark.parametrize("prefix", ["tack", "flows"])
def test_a_missing_parent_ends_the_unit_climb_in_any_project(prefix, tmp_path, capsys):
    """As Tree.parent ignores a parent with no record, the climb outside the trial's projects stops there too."""
    task = rec(f"{prefix}-d00030", parent=f"{prefix}-dfffff", notes=[(LATE, "started")])
    line = route(Store(task), task["id"], DAYS[0], "off", tmp_path, capsys)
    reason = (f"unit {prefix}-d00030 first started 2026-12-20, outside enroll" if prefix == "tack"
              else "no trial for flows")
    assert line == f"not enrolled: {reason} — flow off (default; scope: code)"


def test_a_parent_cycle_outside_the_trials_projects_exits_2(tmp_path, capsys):
    a = rec("flows-d00031", parent="flows-d00032", process="planned", notes=[(LATE, "started")])
    b = rec("flows-d00032", parent="flows-d00031", process="planned", notes=[(LATE, "started")])
    store = Store(a, b)
    assert ta.main(["flows-d00031"], tasks=store, flow=store, trials_dir=ta.TRIALS,
                   default_file=default_arm(tmp_path, "off"), today=DAYS[0]) == 2
    assert "parent cycle: flows-d00031 -> flows-d00032 -> flows-d00031" in capsys.readouterr().err


@pytest.mark.parametrize("member", ["d00001", "d00003"])
def test_carried_trial_precedes_destination_trial(member, tmp_path, capsys):
    registrations = trials_dir(tmp_path)
    (registrations / "second.md").write_text(second_trial("flows", "2026-10-05..2026-11-29", "2027-01-10"))
    old, records = moved_unit("flows", "off")
    store = Store(*records)
    assert ta.main([f"flows-{member}"], tasks=store, flow=store, trials_dir=registrations, today=DAYS[0]) == 0
    assert capsys.readouterr().out.strip() == f"{T}: flow off (unit {old})"
    assert not any(call[0] == "note" and "flow-trial-2" in call[2] for call in store.calls)


def test_protect_missing_predecessor_is_a_data_error(capsys):
    old, records = moved_unit("flows", "off")
    store = Store(*records[1:])
    assert ta.main(["protect", "flows-d00001"], tasks=store, today=DAYS[1]) == 2
    assert old in capsys.readouterr().err
    assert ta.main(["protect", old], tasks=store, today=DAYS[1]) == 1


def test_malformed_carried_ancestor_id_names_parent(capsys):
    _, records = moved_unit("flows", "on")
    store = Store(*records)
    store.data["flows-d00001"]["id"] = None
    assert ta.main(["flows-d00003"], tasks=store, today=DAYS[0]) == 2
    assert "tasks show output for flows-d00001" in capsys.readouterr().err


@pytest.mark.parametrize("day", [DAYS[0], DAYS[2]])
def test_moved_member_executes_destination_trial_arm_without_reenrollment(day, tmp_path, capsys):
    registrations = trials_dir(tmp_path)
    (registrations / "second.md").write_text(other_trial("flows"))
    old, records = moved_unit("flows", "off")
    parent = next(f"flows-{i:06x}" for i in range(50) if ta.arm_of("flow-trial-2", f"flows-{i:06x}") == "on")
    records[1]["parent"] = parent
    store = Store(*records, rec(parent, process="planned", notes=[
        (IN, "started"), (IN, "trial: flow-trial-2 — enrolled — flow on"),
        (IN, f"arm: flow-trial-2 — unit {parent} — flow on")]))
    assert ta.main(["flows-d00001"], tasks=store, flow=store, trials_dir=registrations, today=day) == 0
    assert capsys.readouterr().out.strip() == f"{T}: flow on (moved from unit {old} to unit {parent})"
    writes = [call[1:] for call in store.calls if call[0] == "note"]
    assert writes == ([("flows-d00001", f"arm: {T} — moved to unit {parent} — flow on")] if day == DAYS[0] else [])
