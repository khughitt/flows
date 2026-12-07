"""`flow-gate verdict note --defer-review`: a planned step child closes on its own checks in
its parent's worktree, and the parent's whole-branch review covers it (planned-child route)."""

import json
from pathlib import Path
import platform

import pytest

from review_fixtures import FLOW_STATE, executable, record, session

CHECKS = "just test-one tests 3 passed"


def retained(parent, path):
    return "retained: " + json.dumps({
        "version": 1, "host": platform.node(), "kind": "worktree", "path": path, "state": "kept",
        "verification": "verified", "purpose": "Hold the plan's branch", "next_owner": f"task:{parent}",
        "cleanup_trigger": "After the plan's branch is integrated"}, separators=(",", ":"))


def trial_arm(scratch, answer, code=0):
    name = f"trial-arm-{len(list(scratch.root.glob('trial-arm-*')))}"
    return executable(scratch.root / name, f"""#!/usr/bin/env python3
import sys
assert sys.argv[1] == "protect", sys.argv
print({json.dumps(answer)!r})
sys.exit({code})
""")


class Plan:
    """A planned parent with two scoped step children and the parent's kept worktree."""

    def __init__(self, scratch, project, plan_base=True):
        self.scratch, self.project = scratch, project
        self.checkout, self.parent = project["checkout"], project["task"]
        project["plan"].write_text("# Plan\n\n### Task 1: Build\n\n### Task 2: Build\n")
        scratch.commit(project["records"])
        (self.checkout / "app.py").write_text("VALUE = 0\n")
        self.base = scratch.commit(self.checkout)
        self.base_ref = scratch.git(self.checkout, "symbolic-ref", "HEAD")
        self.worktree = self.checkout / ".worktrees" / self.parent
        scratch.git(self.checkout, "worktree", "add", "--quiet", "-b", "plan", str(self.worktree))
        self.tasks("edit", self.parent, "--process", "planned", "--spec", "docs/specs/design.md",
                   "--plan", "docs/plans/plan.md")
        for text in ("gate: scoped", "gate: designed docs/specs/design.md",
                     retained(self.parent, f".worktrees/{self.parent}"), "gate: planned docs/plans/plan.md"):
            self.tasks("note", self.parent, text)
        if plan_base:
            self.tasks("note", self.parent, f"plan base: {self.base} {self.base_ref}")
        self.children = [self.step(n) for n in (1, 2)]
        self.env = {**scratch.env, "FLOW_GATE_TASKS": scratch.executable, "FLOW_STATE_TASKS": scratch.executable,
                    "FLOW_GATE_TRIAL_ARM": str(trial_arm(scratch, {"protected": False}))}

    def tasks(self, *args):
        return self.scratch.tasks(self.checkout, *args)

    def step(self, n):
        child = self.tasks("add", f"Task {n}: Build", "--parent", self.parent, "--plan", "docs/plans/plan.md",
                           "--step", f"Task {n}: Build", "--process", "direct")["id"]
        self.tasks("note", child, f"gate: scoped — step of {self.parent} plan")
        return child

    def start(self, child, worktree=None):
        self.tasks("start", child)
        self.tasks("note", child, f"gate: implementing {worktree or f'.worktrees/{self.parent}'}")

    def work(self, name, text="DONE = True\n", where=None):
        (where or self.worktree).joinpath(name).write_text(text)
        return self.tree()

    def tree(self, where=None):
        return self.scratch.run(where or self.worktree, FLOW_STATE, "fingerprint").stdout.strip()

    def defer(self, task, where=None, env=None, checks=CHECKS, extra=()):
        return self.scratch.gate(where or self.worktree, "verdict", "note", task, "--checks", checks,
                                 "--defer-review", *extra, env=env or self.env)

    def close(self, task, verified, message="Closed."):
        """The landing order: commit the covered tree, check the commit holds the verified tree, then close."""
        self.tasks("note", task, "retro: [verified] the route held")
        self.scratch.commit(self.worktree)
        landed = self.scratch.run(self.worktree, FLOW_STATE, "fingerprint", "--head").stdout.strip()
        assert landed == verified, f"{task} landed tree {landed}, not its verified tree {verified}"
        self.tasks("done", task, message)

    def show(self, task):
        return self.tasks("show", task)

    def notes(self, task):
        return [note["text"] for note in self.tasks("show", task)["task"]["notes"]]

    def state(self, task):
        result = self.scratch.run(self.worktree, FLOW_STATE, task, "--json", check=False)
        return json.loads(result.stdout)

    def review_parent(self):
        return record(self.scratch, {**self.project, "checkout": self.worktree}, "impl", verdict="accept",
                      findings=[], prior=[], env=self.scratch.reviewer(session(2)))

    def verify_parent(self):
        return self.scratch.gate(self.worktree, "verdict", "note", self.parent, "--checks", CHECKS, env=self.env)


@pytest.fixture
def plan(scratch, project):
    return Plan(scratch, project)


def refused(plan, task, result, message):
    assert result.returncode == 1 and message in result.stderr, (result.returncode, result.stderr)
    assert not any(text.startswith("gate: verified") for text in plan.notes(task))


def unchanged(plan, task, result, message, before):
    """A refusal that leaves the task record exactly as it was."""
    assert result.returncode == 1 and message in result.stderr, (result.returncode, result.stderr)
    after = plan.show(task)
    assert (after["task"]["notes"], after.get("files", [])) == (before["task"]["notes"], before.get("files", []))


def nested_repository(scratch, where):
    """A Git repository inside the parent's worktree, proven its own top level before any write."""
    where.mkdir()
    scratch.git(where, "init", "--quiet")
    assert Path(scratch.git(where, "rev-parse", "--show-toplevel")) == where
    assert Path(scratch.git(where, "rev-parse", "--absolute-git-dir")).resolve().is_relative_to(where)
    return where


def with_stage(scratch, checkout, stage):
    config = checkout / "tasks" / ".config.toml"
    config.write_text(config.read_text().replace('stage = "experimental"', f'stage = "{stage}"'))
    assert scratch.tasks(checkout, "where", str(checkout))["project"]["stage"] == stage


def test_two_children_close_on_their_checks_and_the_parent_on_one_review_of_the_final_tree(plan):
    first, second = plan.children
    plan.start(first)
    f1 = plan.work("first.py")
    assert not any(item["name"].startswith("review-impl") for item in plan.show(plan.parent).get("files", []))
    result = plan.defer(first)
    assert result.returncode == 0, result.stderr
    assert plan.notes(first)[-1] == (f"gate: verified tree:{f1} — checks: {CHECKS}; "
                                     f"review: deferred to {plan.parent}; reviewer: none")
    plan.close(first, f1)
    assert (plan.state(first)["state"], plan.state(first)["inconsistent"]) == ("closed", None)

    plan.start(second)
    f2 = plan.work("second.py")
    assert f2 != f1
    result = plan.defer(second)
    assert result.returncode == 0, result.stderr
    assert plan.notes(second)[-1].startswith(f"gate: verified tree:{f2} — ")
    plan.close(second, f2)

    plan.review_parent()
    result = plan.verify_parent()
    assert result.returncode == 0, result.stderr
    assert plan.notes(plan.parent)[-1].startswith(f"gate: verified tree:{f2} — checks: {CHECKS}; review: none; ")
    assert (plan.state(plan.parent)["state"], plan.state(plan.parent)["inconsistent"]) == ("verified", None)
    plan.close(plan.parent, f2)
    parent = plan.state(plan.parent)
    assert (parent["state"], parent["inconsistent"], parent["verified_tree"]) == ("closed", None, f2)


def test_closing_a_child_whose_landing_tree_is_not_its_verified_tree_fails_the_head_check(plan):
    child = plan.children[0]
    plan.start(child)
    f = plan.work("first.py")
    assert plan.defer(child).returncode == 0
    plan.work("unverified.py")
    with pytest.raises(AssertionError, match="not its verified tree"):
        plan.close(child, f)
    assert plan.show(child)["task"]["status"] == "doing"


def test_a_parent_tree_changed_after_its_review_is_refused(plan):
    for child in plan.children:
        plan.start(child)
        f = plan.work(f"{child}.py")
        assert plan.defer(child).returncode == 0
        plan.close(child, f)
    plan.review_parent()
    plan.work("late.py")
    result = plan.verify_parent()
    assert result.returncode == 1 and "fingerprint" in result.stderr, result.stderr


def test_a_parent_with_an_open_child_is_refused_and_its_record_untouched(plan):
    first, second = plan.children
    plan.start(first)
    f1 = plan.work("first.py")
    assert plan.defer(first).returncode == 0
    plan.close(first, f1)
    plan.start(second)
    plan.work("second.py")
    plan.review_parent()
    before = plan.show(plan.parent)
    unchanged(plan, plan.parent, plan.verify_parent(), f"cannot verify the parent: child {second} is implementing",
              before)


@pytest.mark.parametrize("shape, message", [
    ("standalone", "has no parent"),
    ("no step", "has no --step"),
    ("parent not planned", "last gate is designed, not planned"),
])
def test_a_task_that_is_not_a_declared_step_of_a_planned_parent_is_refused(plan, shape, message):
    if shape == "standalone":
        task = plan.tasks("add", "Standalone", "--process", "direct")["id"]
        plan.tasks("note", task, "gate: scoped")
    elif shape == "no step":
        task = plan.tasks("add", "Unplanned child", "--parent", plan.parent, "--process", "direct")["id"]
        plan.tasks("note", task, "gate: scoped")
    else:
        plan.tasks("note", plan.parent, "gate: designed docs/specs/design.md")
        task = plan.children[0]
    plan.start(task)
    plan.work("change.py")
    refused(plan, task, plan.defer(task), message)


def test_a_child_with_its_own_worktree_is_refused(plan):
    child = plan.children[0]
    own = plan.checkout / ".worktrees" / child
    plan.scratch.git(plan.checkout, "worktree", "add", "--quiet", "-b", "own", str(own))
    plan.start(child, f".worktrees/{child}")
    plan.work("change.py", where=own)
    refused(plan, child, plan.defer(child, where=own), f"names .worktrees/{child}, not the parent's worktree")


def test_a_child_writing_from_another_checkout_is_refused(plan):
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    refused(plan, child, plan.defer(child, where=plan.checkout), "not the parent's worktree")


@pytest.mark.parametrize("stage", ["experimental", "supported"])
def test_a_new_nested_repository_refuses_deferral_at_either_registered_stage(plan, stage):
    child = plan.children[0]
    plan.start(child)
    nested = nested_repository(plan.scratch, plan.worktree / "vendored")
    plan.scratch.commit(nested)
    plan.scratch.tasks(nested, "init", "--prefix", "vendored")
    with_stage(plan.scratch, nested, stage)
    plan.work("change.py")
    result = plan.defer(child)
    refused(plan, child, result, "vendored is a changed gitlink")


def test_an_unregistered_nested_project_is_refused(plan):
    child = plan.children[0]
    plan.start(child)
    nested = nested_repository(plan.scratch, plan.worktree / "loose")
    (nested / "tasks").mkdir()
    (nested / "tasks" / ".config.toml").write_text('prefix = "loose"\nstage = "experimental"\n')
    plan.scratch.commit(nested)
    assert plan.scratch.tasks(nested, "where", str(nested))["project"]["registered"] is False
    plan.work("change.py")
    refused(plan, child, plan.defer(child), "loose is a changed gitlink")


@pytest.mark.parametrize("change", ["deleted", "renamed"])
def test_a_supported_gitlink_at_the_plan_base_that_the_branch_removes_is_refused(scratch, project, change):
    vendored, _ = scratch.project("vendored")
    with_stage(scratch, vendored, "supported")
    plan = Plan(scratch, project, plan_base=False)
    head = scratch.git(vendored, "rev-parse", "HEAD")
    # An uninitialized submodule, as a checkout leaves one: the gitlink and an empty directory.
    scratch.git(plan.checkout, "update-index", "--add", "--cacheinfo", f"160000,{head},vendored")
    scratch.git(plan.checkout, "commit", "--quiet", "-m", "Vendor")
    scratch.git(plan.worktree, "merge", "--ff-only", plan.base_ref)
    plan.tasks("note", plan.parent, f"plan base: {plan.base} {plan.base_ref}")
    child = plan.children[0]
    plan.start(child)
    if change == "deleted":
        scratch.git(plan.worktree, "rm", "--quiet", "vendored")
    else:
        scratch.git(plan.worktree, "mv", "vendored", "moved")
    scratch.git(plan.worktree, "commit", "--quiet", "-m", "Unvendor")
    refused(plan, child, plan.defer(child), "changed gitlink")


def test_a_child_without_its_parents_plan_base_record_is_refused(scratch, project):
    plan = Plan(scratch, project, plan_base=False)
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    refused(plan, child, plan.defer(child), f"parent {plan.parent} has no `plan base:` record")


def test_a_malformed_latest_plan_base_record_is_refused(plan):
    plan.tasks("note", plan.parent, "plan base: main")
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    refused(plan, child, plan.defer(child), "latest plan base record is malformed")


def test_a_plan_base_that_is_not_an_ancestor_of_the_branch_is_refused(plan):
    (plan.checkout / "later.py").write_text("LATER = 1\n")
    later = plan.scratch.commit(plan.checkout)
    plan.tasks("note", plan.parent, f"plan base: {later} {plan.base_ref}")
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    refused(plan, child, plan.defer(child), f"plan base {later} is not an ancestor of the integration base")


@pytest.mark.parametrize("ref,reason", [(None, "no recorded base branch"), ("refs/heads/plan", "child's own branch"),
                                        ("refs/heads/absent", "show-ref failed")])
def test_old_or_unusable_base_branch_refuses_deferral(plan, ref, reason):
    record = f"plan base: {plan.base}"
    plan.tasks("note", plan.parent, f"{record} {ref}" if ref else record)
    child = plan.children[0]
    plan.start(child)
    refused(plan, child, plan.defer(child), reason)


def test_a_supplied_base_ref_is_a_usage_error(plan):
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    result = plan.defer(child, extra=("--base", plan.base))
    assert result.returncode == 2 and "usage" in result.stderr, result.stderr


@pytest.mark.parametrize("answer, code, message", [
    ({"protected": True}, 0, "is a trial unit"),
    ({"error": "unavailable"}, 2, "trial-arm protect"),
])
def test_a_trial_member_is_refused(plan, answer, code, message):
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    env = {**plan.env, "FLOW_GATE_TRIAL_ARM": str(trial_arm(plan.scratch, answer, code))}
    refused(plan, child, plan.defer(child, env=env), message)


def review_child(plan, child, n=3):
    record(plan.scratch, {**plan.project, "checkout": plan.worktree, "task": child}, "impl", verdict="accept",
           findings=[], prior=[], env=plan.scratch.reviewer(session(n)))


def test_a_child_with_an_active_impl_round_is_refused(plan):
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    review_child(plan, child)
    refused(plan, child, plan.defer(child), "has impl review history; a reviewed child keeps the normal route")


def test_a_child_with_a_note_only_impl_round_is_refused(plan):
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    plan.tasks("note", child, "review: impl round 1 — verdict: accept; findings: none; reviewer: codex")
    before = plan.show(child)
    unchanged(plan, child, plan.defer(child), "has impl review history; a reviewed child keeps the normal route",
              before)


@pytest.mark.parametrize("then", ["verified", "reopened"])
def test_a_reviewed_child_cannot_replace_its_verdict_with_a_deferral(plan, then):
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    review_child(plan, child)
    verified = plan.scratch.gate(plan.worktree, "verdict", "note", child, "--checks", CHECKS, env=plan.env)
    assert verified.returncode == 0, verified.stderr
    if then == "reopened":
        plan.tasks("note", child, "gate: implementing — reopened: one more change")
        plan.work("more.py")
    before = plan.show(child)
    unchanged(plan, child, plan.defer(child), "a reviewed child keeps the normal route", before)


def test_an_identical_deferred_retry_writes_nothing_and_succeeds(plan):
    child = plan.children[0]
    plan.start(child)
    f = plan.work("change.py")
    assert plan.defer(child).returncode == 0
    before = plan.show(child)
    again = plan.defer(child)
    assert again.returncode == 0 and f"already verified tree:{f}" in again.stdout, (again.stdout, again.stderr)
    assert plan.show(child)["task"]["notes"] == before["task"]["notes"]


def test_a_different_deferral_at_the_same_tree_is_refused(plan):
    child = plan.children[0]
    plan.start(child)
    f = plan.work("change.py")
    assert plan.defer(child).returncode == 0
    before = plan.show(child)
    unchanged(plan, child, plan.defer(child, checks="just test-one tests 4 passed"),
              f"already has a deferred verified gate at tree:{f}", before)


def test_a_deferral_after_more_work_binds_the_new_tree(plan):
    child = plan.children[0]
    plan.start(child)
    plan.work("change.py")
    assert plan.defer(child).returncode == 0
    f2 = plan.work("more.py")
    result = plan.defer(child)
    assert result.returncode == 0, result.stderr
    assert plan.notes(child)[-1].startswith(f"gate: verified tree:{f2} — ")
    plan.close(child, f2)
    assert (plan.state(child)["state"], plan.state(child)["inconsistent"]) == ("closed", None)


def test_a_closed_child_is_refused(plan):
    child = plan.children[0]
    plan.start(child)
    f = plan.work("change.py")
    assert plan.defer(child).returncode == 0
    plan.close(child, f)
    before = plan.show(child)
    unchanged(plan, child, plan.defer(child), f"{child} is done, not doing", before)


def test_cancelled_reviewed_gate_still_counts_as_review_history(plan):
    child = plan.children[0]
    plan.start(child)
    f = plan.work("change.py")
    plan.tasks("note", child, f"gate: verified tree:{f} — checks: ok; review: none; reviewer: codex")
    plan.tasks("note", child, "gate: verified tree:x")
    before = plan.show(child)
    unchanged(plan, child, plan.defer(child), "a reviewed child keeps the normal route", before)


def test_removal_of_nested_project_after_merging_base_refuses_deferral(plan):
    # The fork has no nested project. The merge brings its boundary into the
    # integration base, and the child's deletion restores exactly the fork tree.
    config = plan.checkout / "nested/tasks/.config.toml"
    config.parent.mkdir(parents=True)
    config.write_text('prefix = "nested"\nstage = "supported"\n')
    plan.scratch.git(plan.checkout, "add", "nested")
    plan.scratch.git(plan.checkout, "commit", "--quiet", "-m", "Add nested project")
    merged = plan.scratch.git(plan.checkout, "rev-parse", "HEAD")
    plan.scratch.git(plan.worktree, "merge", "--quiet", "--no-ff", "-m", "Merge base", merged)
    plan.scratch.git(plan.worktree, "rm", "-r", "nested")
    child = plan.children[0]
    plan.start(child)
    refused(plan, child, plan.defer(child), "project boundary")


def test_gitlink_change_cannot_be_hidden_by_git_configuration(plan):
    vendored, _ = plan.scratch.project("nested")
    first = plan.scratch.git(vendored, "rev-parse", "HEAD")
    second = plan.scratch.commit(vendored)

    def gitlink(where, commit):
        (where / "nested").mkdir(exist_ok=True)
        plan.scratch.git(where, "update-index", "--add", "--cacheinfo", f"160000,{commit},nested")
        plan.scratch.git(where, "commit", "--quiet", "-m", "Update nested")

    gitlink(plan.checkout, first)
    plan.scratch.git(plan.worktree, "merge", "--ff-only", plan.scratch.git(plan.checkout, "rev-parse", "HEAD"))
    gitlink(plan.worktree, second)
    plan.scratch.git(plan.worktree, "config", "--local", "diff.ignoreSubmodules", "all")
    child = plan.children[0]
    plan.start(child)
    refused(plan, child, plan.defer(child), "gitlink")


def test_replacing_an_ordinary_file_with_a_directory_keeps_its_owner(plan):
    path = plan.worktree / "app.py"
    path.unlink()
    path.mkdir()
    (path / "main.py").write_text("VALUE = 2\n")
    child = plan.children[0]
    plan.start(child)
    result = plan.defer(child)
    assert result.returncode == 0, result.stderr


def test_parent_rescoped_after_eligibility_read_cannot_publish_child_gate(plan):
    child = plan.children[0]
    plan.start(child)
    rescope = executable(plan.scratch.root / "rescope-parent", f"""#!/usr/bin/env python3
import os, sys
from subprocess import run
run([os.environ['FLOW_GATE_TASKS'], 'note', {plan.parent!r}, 'gate: scoped — invalidated: new scope'],
    check=True, stdout=sys.stderr)
print('{{"protected": false}}')
""")
    before = plan.show(child)
    result = plan.defer(child, env={**plan.env, "FLOW_GATE_TRIAL_ARM": str(rescope)})
    assert plan.notes(plan.parent)[-1].startswith("gate: scoped")
    unchanged(plan, child, result, "parent changed after validation", before)


def test_removing_a_symlinked_tasks_directory_changes_a_project_boundary(plan):
    # Only the link is in the tree, so the diff cannot enumerate its config.
    root = plan.checkout / "nested"
    root.mkdir()
    (root / "app.py").touch()
    (root / "tasks").symlink_to(plan.project["records"] / "tasks", target_is_directory=True)
    plan.scratch.git(plan.checkout, "add", "nested")
    plan.scratch.git(plan.checkout, "commit", "--quiet", "-m", "Add nested project")
    plan.scratch.git(plan.worktree, "merge", "--ff-only", plan.base_ref)
    (plan.worktree / "nested/tasks").unlink()
    child = plan.children[0]
    plan.start(child)
    refused(plan, child, plan.defer(child), "changes a project boundary")
