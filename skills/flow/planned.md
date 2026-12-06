# flow: planned work

Read at `scoped → designed` for a task whose process is `planned`. `SKILL.md`
beside this file still governs every state; this file adds the spec, the human
gates, the plan and planned execution.

<!-- step:designed atom:5d83f1b96e254801a74c3109f6b8c702 begin -->
## What follows the stage

The stage and test policy come from the core's **Stage** section. Supported
work and each flow-trial unit through `read_on` take the supported column;
experimental and pre-release work the early one.

| Obligation | Supported, and trial units | Experimental and pre-release |
| --- | --- | --- |
| Corrective review rounds | up to 6 reviews per gate | one review and at most one scoped re-review (core, **The verified gate from review records**) |
| A step child's `verified` gate | its own fresh review | its own checks; the parent's whole-branch review covers it (**Children's verified gate**) |
| Plan-workspace ledger | required (**Execution Setup**) | optional; without one, rulings (with `Why:` and `Cost:`) and deferred minors go in task notes |
| Builder Check and Plan Reviewer | kept | kept |

At every stage use the invoking checkout's effective test policy and its declared
hygiene route. Run focused tests during implementation. Before committing, run
the project's prescribed pre-commit checks. A policy-on project with only one
documented test command may require the full suite there. Use the global Tests
rule for the baseline and integration checks.

## The parent's worktree

Record the fork commit and the local branch the plan will integrate into when
creating the worktree. Capture the full ref of that base branch in the main
checkout before creating the plan branch (for example, `refs/heads/main`).
Immediately after creation, write the pair on the parent:

    n="plan base: $(git -C .worktrees/<id> rev-parse HEAD) <full-base-ref>"
    ~/.agents/bin/flow-state check "$n" && tasks -C .worktrees/<id> note <id> "$n"

The writer uses the latest record and compares from the unique merge base
of the named branch and the plan's HEAD. A historical commit-only record
leaves the child on its ordinary review route.

## The spec (`scoped → designed`)

- **Intent recovery:** Read the task body, notes, references, `source`, parent
  chain, and `session-logs` before asking questions or drafting; record an
  origin playback note separating the user's words from agent proposals. Ask
  only unresolved user decisions (taste, scope, priority, spend, external
  action); settle bounded technical choices with a stated recommendation and
  a one-clause reason.
- **Spec authoring and Builder Check:** Write a proportional spec at
  `docs/specs/YYYY-MM-DD-<topic>-design.md` (in the profile's destination)
  covering intent/evidence, goals/non-goals/anti-goals, 2–3 approaches with
  trade-offs, decided contracts, an upfront cost estimate if metered calls
  apply, and builder latitude. Freeze the spec revision and dispatch one
  fresh-context read-only Builder Check subagent before posting the `designed`
  gate. Attach its report (`files:builder-check-report.md`) and record
  `review: spec round 1` (so the first human decision via `flow-gate take`
  writes `round: spec 2`).
- **Residual scope:** When a spec or plan amendment splits or narrows approved
  scope, include a Residual Scope Accounting table (`delivered_here`,
  `transferred_to_open_task`, `deferred_by_ruling`, `dropped_by_user`).

### Builder Check Subagent Prompt

Dispatch a read-only subagent with no session history:

```text
You are reviewing a frozen design specification from a builder's perspective before human review.
Read the spec at <SPEC_PATH> (commit/sha256: <SPEC_REV>) and the referenced files/contracts it touches.

Write your full report to <REPORT_PATH> and return a concise summary. Check:
1. Completeness & Feasibility: Can an implementer build this without guessing contracts, schemas, or file boundaries?
2. Internal Consistency: Do schemas, CLI signatures, state transitions, and worked examples agree?
3. Scope & Closure Boundary: Does the design separate local code/records delivery from live external qualification or global host activation?
4. Builder Questions: List any open questions and classify each as:
   - answered (already settled by the text or existing code),
   - minor (bounded technical call the author can settle with a recommendation), or
   - user's (genuinely requires human taste, scope, priority, or spend approval).

End with `Verdict: accept` or `Verdict: revise` and finding counts (`important <n>, minor <m>` or `none`).
```

## Human gates through the inbox

For a new `designed` or `planned` gate, use one Relay question bound to the
artifact's exact bytes. Follow `docs/runbooks/typed-gate-live.md` in the
registered flows checkout for the command and receipt checks.

1. Link the artifact first (`designed`: `tasks edit <id> --spec <path>`;
   `planned`: `tasks edit <id> --plan <path>`), since `flow-state` needs the
   link. For planned, file and scope the step children before posting. Freeze
   the artifact and ask from the gated task's checkout:

       ~/.agents/bin/flow-gate ask <id> <designed|planned> --artifact <path>

   Add `--dry-run` to see the predicted state without contacting Relay. Both
   modes check the linked file and simulate acceptance against the current
   task and children. A later record change can alter the result. Use a
   checkout-relative path or an absolute path for detached records. Keep the file and path accessible through take. If session
   identity is missing, set `FLOW_GATE_AGENT` to the current
   `<claude-code|codex|opencode>:<id>`. If Relay is unavailable, park for the
   environment repair. The gate advances through an accepted answer taken by
   the tool.
2. Keep the question id and checkout printed by `ask`. Read the full artifact
   blob at `question.body.artifact.revision` in `relay inbox show <qid> --json`.
   Tell the person how to answer that
   question from the inbox or terminal. When parking for review, open a named
   Tasks decision with `--id <qid> --kind question --origin workflow` and pin
   the artifact by repository, path and commit or by path and SHA-256.
   Park with `--waiting-on user --reason review --decision <qid>` and name the
   checkout and take command in the next step. Use Relay to collect the answer.
3. Resume in the printed checkout and reclaim the task. If the person answered
   in words, relay their answer with
   `~/.agents/bin/flow-gate answer <qid> accept|request-changes [--reason <text>]`. Take the
   saved answer:

       ~/.agents/bin/flow-gate take <id> <qid>

   Continue on `accepted` after checking the typed gate and the consumed
   receipt. The gate names the artifact revision, message id, answer surface
   and review round. On `accepted`, `changes-requested` or `declined`, settle
   any linked Tasks decision with `tasks decision answer <id> <qid> --reply …`
   and cite the human answer using `--by` and `--source`. For
   `changes-requested`, revise and post a new question. For `declined`, return
   to the person for a decision. For `stale` or `gone`, inspect the task record
   and withdraw a linked decision if its question is retired before posting
   again. On `waiting`, keep the same question and decision pending. On a
   wrong-checkout error, retry from the named checkout.
   If a write succeeded but receipt consumption
   or comment recovery failed, retry take for the same id.
4. Before revising while a question is pending, run
   `~/.agents/bin/flow-gate withdraw <qid>`. On success, also withdraw the
   linked Tasks decision with `tasks decision withdraw <id> <qid> --reason …`.
   If Relay reports `ANSWERED`, take that answer and let the revision check decide.

## Authoring the implementation plan (`designed → planned`)

- **Structure and contracts:** Write the plan at `docs/plans/YYYY-MM-DD-<topic>-plan.md` with `Goal`, `Architecture`, `Tech Stack`, `Spec` (path, commit, sha256), `Global Constraints`, `Review Focus` (top 5 uncovered failure modes pinned to tasks), and `### Task N:` headings. Each `### Task N:` carries `Files`, `Interfaces` (`Consumes`/`Produces`), `Footprint` (`Touches`/`Needs`), `Outcome Contract` (`intended_outcome`, `produced_artifact`, `expected_effect`, `verification_receipt`), and bite-sized TDD steps (`Write failing test -> Verify fail -> Implement -> Verify pass -> Commit`). Never use file-count caps or file-operation atomicity as task boundaries, and avoid full-program code transcripts.
- **Closure Boundary Check and Residual Scope Accounting:** Ensure the delivery task can close on repository/records checks and fresh-context review without holding a worktree open across an unbounded phone/service/trial wait. Split live external qualification or global host/skill activation into separate dependent tasks (`tasks add` + `tasks dep`) and include a **Residual Scope Accounting** table placing every spec slice into `delivered_here`, `transferred_to_open_task`, `deferred_by_ruling`, or `dropped_by_user`.
- **Plan Reviewer and step children:** Run a fresh-context Plan Reviewer subagent on the frozen plan revision (`review: plan round 1`), file one scoped child per `### Task N:` (`tasks add ... --parent <id> --plan <plan> --step "Task N: <title>" --process direct` + `gate: scoped — step of <parent> plan`). Pass the full heading text to `--step` with the Markdown heading markers omitted. Run `tasks check` and require it clean once the children are filed. Then link `tasks edit <id> --plan ...` and post `flow-gate ask <id> planned --artifact <plan>` with a 1-line execution-mode recommendation (subagent-driven vs. inline).

### Plan Reviewer Subagent Prompt

```text
You are reviewing a frozen implementation plan against its approved design specification.
Read the spec at <SPEC_PATH> (<SPEC_REV>) and the plan at <PLAN_PATH> (<PLAN_REV>).

Write your full report to <REPORT_PATH> and check:
1. Spec Coverage & Residual Scope Accounting: Every spec requirement is either implemented in a task or accounted for in the Closure Boundary Check / Residual Scope Accounting table.
2. Right-Sized Tasks & TDD Steps: Each `### Task N:` has `Files`, `Interfaces`, `Footprint` (`Touches`/`Needs`), `Outcome Contract`, and `RED -> GREEN` verification steps without placeholder text.
3. Interface & Hash Consistency: Function signatures, schema fields, regexes, and canonical JSON digests agree across tasks and match the spec.
4. Review Focus: The plan's `Review Focus` names concrete failure modes and pins each to a test in an owning task.
5. Beyond the text: Probe each rule against the code it lands in, including neighbouring files the plan does not list, and check that each phase is failure-atomic (a failure partway leaves a state the next run can recover from).

End with `Verdict: accept` or `Verdict: revise` and finding counts (`important <n>, minor <m>` or `none`).
```
<!-- step:designed atom:5d83f1b96e254801a74c3109f6b8c702 end -->

<!-- step:planned atom:6e94a2c07f364912b85d4210a7c9d804 begin -->
## Planned parent and children

The parent reaches `planned`; its children are filed there with `--parent`,
`--step`, `--complexity`, `--process` and a body that is their scope brief,
plus `gate: scoped — step of <parent> plan`. The parent is `implementing` from
the first child that starts until its own integration verification: the whole
branch, checks under the checkout's test policy, and one fresh-context review
of the combined diff at the final tree, under the core's corrective rules for
its stage. Never write `gate: implementing` on a planned parent (except
`gate: implementing — reopened: <why>` after a failed close); `flow-state`
derives it once a child leaves `scoped`. A child whose invalidation changes the
plan writes `gate: scoped — invalidated: <why>` on the parent too, in the
parent's record. A done child with no effective gate history blocks adoption.
Finish that parent outside flow. Dropped children neither need gates nor advance
the parent. If all filed children were dropped, the parent stays planned until
integration verification.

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
know why a detail exists simplifies it away.

### Children's verified gate

*Supported, and trial units:* each child takes the core's review procedure,
with its own fresh review and rounds.

*Early stage:* a child closes `implementing → verified` on its own checks and
covered tree, with no review claimed:

    ~/.agents/bin/flow-gate verdict note <child> --checks "<…>" --defer-review

It writes `gate: verified tree:<f> — checks: <…>; review: deferred to
<parent-id>; reviewer: none`, then closes by the core's closing sequence.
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

## Execution Setup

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

## Executing tasks

- **Continuous execution:** Execute tasks without between-task human check-ins. Stop only on the 4 hard stops (destructive operation, security-sensitive action, unapproved external side effect, or a broken plan where every path is a guess) or when `hq pause status --json` shows an enforced limit crossed, under the global Decisions turn-pause rule (reaching a limit exactly is allowed; compaction is advisory).
- **TDD and live stores:** as in the core's **Working in `implementing`**.

For supported work and retained trial units using subagents, send the review
report back to the implementer for corrective rounds 1–3. In rounds 4–5,
dispatch a fresh implementer on a more capable model tier.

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

Return your status (`DONE`, `DONE_WITH_CONCERNS`, `NEEDS_CONTEXT`, or `BLOCKED`), the commit SHA, the exact test commands and counts run, and the RED output.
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
<!-- step:planned atom:6e94a2c07f364912b85d4210a7c9d804 end -->
