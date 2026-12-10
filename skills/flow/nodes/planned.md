### Planned parent and children

Before the parent reaches `planned`, file its children with `--parent`,
`--step`, `--complexity`, `--process` and a body that is their scope brief,
plus `gate: scoped — step of <parent> plan`. The parent is `implementing` from
the first child that starts until its own integration verification: the whole
branch, checks under the checkout's test policy, and one fresh-context review
of the combined diff at the final tree, under the corrective rules in `nodes/implementing.md` for
its stage. Never write `gate: implementing` on a planned parent (except
`gate: implementing — reopened: <why>` after a failed close); `flow-state`
derives it once a child leaves `scoped`. A child whose invalidation changes the
plan writes `gate: scoped — invalidated: <why>` on the parent too, in the
parent's record. A done child with no effective gate history blocks adoption.
Finish that parent outside flow. Dropped children neither need gates nor advance
the parent. If all filed children were dropped, the parent stays planned until
integration verification.

A planned leaf without step children is inconsistent: when an approved plan
settles its work (a milestone with its own branch and review), make it direct
with `tasks edit <id> --process direct` and a note citing the plan revision; when
the user chose `planned` for it, a flow-off override is the user's call.

**Who owns the worktree.** The parent owns `.worktrees/<parent-id>` from
creation through its combined review, integration and its own close; only the
parent releases it. Each direct child works in it: it moves its claim there
(`tasks -C .worktrees/<parent-id> start <child>`), enters with
`gate: implementing .worktrees/<parent-id>`, and runs `implementing → verified
→ closed` there, closing its record from that worktree. At closing step 8 a child
keeps its rulings and deferred minors but releases nothing. A child's
implementer may commit before its review; the child's closing commit then
carries its `tasks/` changes and whatever is still uncommitted.

Parent verification is refused while any child is open, on every route: every
child must be closed consistently (or dropped) before the parent's verified
gate is written.

Before the parent's review, and after any approval wait or park, check that the
plan's base branch has not moved (`git merge-base --is-ancestor <base> HEAD`);
if it has, merge it in (not a rebase) and verify again (global Decisions).

Any brief that hands work to an implementer (a child's scope brief, a subagent
dispatch) carries the contract the piece must satisfy, or its path, and a
one-line why for each detail that looks removable: an implementer who does not
know why a detail exists simplifies it away. Fold the deferred minors that fall
in the next child's footprint into its brief (supported: in the dispatch
handoff, never the frozen plan), a behaviour fix with its own RED test, and
note on the parent which child now owns each.

### Children's verified gate

*Supported, and trial units:* each child takes the review procedure in `nodes/implementing.md`,
with its own fresh review and rounds.

*Early stage:* a child closes `implementing → verified` on its own checks and
covered tree, with no review claimed:

    ~/.agents/bin/flow-gate verdict note <child> --checks "<…>" --defer-review

It writes `gate: verified tree:<f> — checks: <…>; review: deferred to
<parent-id>; reviewer: none`, then closes by the closing sequence in `nodes/verified.md`.
The writer refuses unless all of these hold:

1. The child is `doing`, has `--step`, and its parent's last effective gate is
   `planned`.
2. The child was never reviewed: no impl round anywhere in its history and no
   verified gate other than a deferral, also after a reopen. A reviewed child
   keeps the normal route.
3. The parent keeps exactly one same-project worktree on this host (`tasks
   retained state`), the child's latest implementing gate names it, and the
   writer runs there. A child with its own worktree or in another checkout
   keeps its own review.
4. The parent's latest `plan base:` note binds the fork and integration branch.
   The fork is an ancestor of both branches and they have a unique merge base.
5. Changes since that merge base, including working-tree and untracked paths,
   belong to registered experimental or pre-release projects. A changed
   gitlink or a removed project boundary refuses deferral.
6. `trial-arm protect` does not protect the child.

The note is published only while the parent revision used to decide eligibility still matches.
An identical retry exits 0 and writes nothing; a different note at the same
tree is refused; after more work, defer again to bind the new tree.

A deferred gate is never a review: `flow-state` reports `review deferred to
<id>` and accepts it only when `<id>` is the child's parent, and a parent's own
`verified` gate cannot defer. The parent closes only on its typed whole-branch
review of the tree the last child left, after every child has closed.

### Execution Setup

*Supported, and trial units:* the ledger is required. Follow the
execution-workspace procedure in `~/.agents/skills/references/retained-item-records.md`
(**Execution workspaces (active placement)**), calling lore's scripts by
explicit path from the parent's worktree (`LORE_ROOT` is lore's registered
checkout from `tasks projects`; `PLAN` the frozen plan; `N` the task number):

1. Setup: create `WORKSPACE="$WORK_ROOT/<project>/<parent-id>/plans/<plan-key>"`
   empty and record a Retention-1 JSON `retained:` note on the parent. As the
   first write there, `"$LORE_ROOT/bin/plan-workspace-init" "$WORKSPACE" "$PLAN"`.
   Append (`>>`) the baseline log and the pre-flight conflict scan over tasks
   with overlapping `Interfaces` or `Touches` (plus any `Ruling:` lines with
   `Why:` and `Cost:`) to `$WORKSPACE/progress.md` after it.
2. Each child's start, before any code change:
   `"$LORE_ROOT/bin/plan-task-start" "$WORKSPACE" "$PLAN" "$N"`. Its printed
   brief is the implementer's `<BRIEF_PATH>`; keep its printed `BASE`.
3. Each child's completion, after its implementation commit and again after
   each corrective commit:
   `"$LORE_ROOT/bin/plan-task-done" "$WORKSPACE" "$PLAN" "$N" "$BASE" -- <focused test command>`.

On resume, reuse the workspace with its ledger intact and continue from the
first incomplete child.

*Early stage:* the ledger is optional. Without one, the conflict scan, rulings
(with `Why:` and `Cost:`) and deferred minors go in task notes on the parent,
and a child's brief is its scope brief.

Either way, run the deferred baseline now under the checkout's test policy and
record its command and test count.

### Executing tasks

- **Continuous execution:** Execute tasks without between-task human check-ins. Stop only on the 4 hard stops (destructive operation, security-sensitive action, unapproved external side effect, or a broken plan where every path is a guess) or when `hq pause status --json` shows an enforced limit crossed, under the global Decisions turn-pause rule (reaching a limit exactly is allowed; compaction is advisory).
- **TDD and live stores:** as in `nodes/implementing.md`.

For supported work and retained trial units using subagents, send the review
report back to the implementer for corrective rounds 1–3. In rounds 4–5,
dispatch a fresh implementer on a more capable model tier.

**Dispatching implementers.** Set the implementer's model for the child's
complexity: a mechanical child need not inherit the session's top model. Give
each dispatch its brief, the rulings and the current tree, never earlier
children's transcripts, and have long output (logs, full test runs) written to
a `<slug>-report.md` in the plan workspace (without one, the task's
`$WORK_ROOT` scratch), returning its path, so neither the
implementer's context nor yours grows with each child.

**Inline execution.** When the person chose inline, the controller runs each
child itself in the parent's worktree, in plan order: `tasks -C
.worktrees/<parent-id> start <child>`, its implementing gate, RED → GREEN from
its brief, its verified gate (early: `--defer-review`; supported: its own fresh
review), and its closing sequence, then the next child. The stops above apply
unchanged.

### Implementer Subagent Prompt

```text
You are implementing Task <N> (<CHILD_ID>) in worktree <WORKTREE_ABS_PATH>.
First run: `cd <WORKTREE_ABS_PATH>` (if `cd` fails, stop immediately and report BLOCKED).

Read the extracted task brief at <BRIEF_PATH> and the active rulings in <RULINGS> (the ledger, or the parent's task notes when there is none).
Do not spawn subagents. Follow TDD strictly:
1. Write the failing test(s) named in the brief and run <FOCUSED_TEST_CMD> to watch them fail (RED) for the expected reason. Break the behaviour on this branch, never through a stash (which runs against the base), and keep the RED output.
2. Implement the minimal code to satisfy the contract and interfaces, preserving every stated invariant.
3. Run <FOCUSED_TEST_CMD> and <HYGIENE_CMD> (the project's declared hygiene route) to confirm GREEN, then the checkout's prescribed pre-commit checks under its effective test policy.
4. Commit your changes on the worktree branch using a conventional commit message (no AI attribution trailers).

Write long output (full logs and test runs) to <REPORT_PATH>, not into your reply.
Return your status (`DONE`, `DONE_WITH_CONCERNS`, `NEEDS_CONTEXT`, or `BLOCKED`), the commit SHA, the exact test commands and counts run, the RED output, and <REPORT_PATH> if you wrote it.
```

### Single-Subagent Batching Prompt

Use only when 2–3 tasks have disjoint `Footprint.Touches`, no `Consumes -> Produces` dependency, and small same-shape edits:

```text
You are implementing a batch of independent same-shape tasks (<TASK_LIST>) in <WORKTREE_ABS_PATH>.
First run: `cd <WORKTREE_ABS_PATH>` (stop immediately if `cd` fails).

For each task in <TASK_LIST> sequentially:
1. Read its brief at <BRIEF_PATH_i>, run the RED failing test (keep its output), implement the change, verify GREEN with <FOCUSED_TEST_CMD> and <HYGIENE_CMD> (then the checkout's prescribed pre-commit checks), and create a separate conventional commit for that task.
2. Stop and report if any task in the batch fails verification or touches files outside its declared `Footprint.Touches`.
```
