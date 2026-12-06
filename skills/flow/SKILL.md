---
name: flow
description: Use when a project's agent instructions name the flow skill for task work, or when asked to run a task under flow — walks one task through explicit states and gates recorded as notes on the task.
---

# flow

<!-- step:captured atom:1b72e4a05c3849128d6f0a23b4c5d600 begin -->
One task, a few states, a gate on every transition. Inside a state you choose
the method; at a gate you produce the artifact, run the check, get the judge's
verdict, and write the record. Write the manual `scoped` and `implementing`
gate notes as one command (a separate call starts a shell with `$n` empty):

    n="gate: <state> — <evidence>"
    ~/.agents/bin/flow-state check <id> "$n" && tasks note <id> "$n" --stamp

`check` prints the predicted state or the refusal. Keep `` ` ``, `$` and `"` out
of gate text.
`flow-gate take` writes `designed` and `planned`; `flow-gate verdict note`
writes `verified`. `~/.agents/bin/flow-state <id>` tells you where a task is;
`~/.agents/bin/flow-state fingerprint` names the content you verified. Call
them by that path (`bin/flow-state` in `flows`): nothing puts them on PATH.

## Rules

1. **Find the state first.** At pickup, before a worktree or spec, run
   `flow-state <id>`. `outside`: no gate yet, even if a scope pass set the
   fields. Drop an open record whose outcome was met elsewhere with no
   verification left (`tasks drop <id> "<why>"`). Otherwise make sure it is
   scoped (priority, size, complexity, process; a body stating outcome,
   approach, verification and `Touches`/`Needs`), then check and stamp
   `gate: scoped — adopted`. Never adopt a `done` or `dropped` record. Flow
   runs on tasks that change a code checkout; record-only, research,
   operational-run and closeout tasks stay outside it.
2. **Work freely inside a state.** How you produce its artifact is yours.
3. **Advance only through the gate.** Artifact, check, judge, record, in that
   order; never the record without the gate, never onward without the record.
4. **Take back edges out loud.** When an earlier gate no longer holds, write
   `gate: scoped — invalidated: <why>` and say so. Every later approval is
   gone; on the direct path also `tasks edit --process planned`.
5. **Park before you stop.** A turn never ends with the task open and work
   owed unless `tasks park <id> "<next step>"` names who acts next; only
   `closed` needs no park. A step you own (the review, a rerun, an undispatched
   child) is your next step, not the human's. The global instructions hold the
   rest: park and turn-end reports (Decisions, Common decisions), background
   work and `host-load` (Processes), repointed host pointers (Git), retained
   items (supported-workflow.md, Retained items and plan workspaces).
6. **Retro before done.** `tasks note <id> "retro: [<step>] …"`: which pattern
   helped or hurt and its observable effect. A tooling lesson is also
   feedback (global Feedback); put its id in the retro. Reviews of a spec,
   plan or implementation are `review:` rounds, follow-ups to closed work
   carry `concerns:` (global Task notes); the `verified` gate's `review:`
   field records dispositions, not a round.
<!-- step:captured atom:1b72e4a05c3849128d6f0a23b4c5d600 end -->

<!-- step:scoped atom:4a91c0e28b1447d09f3c1208e5a7b601 begin -->
## States

| State | Meaning | Status |
| --- | --- | --- |
| `captured` | unscoped idea | `idea` |
| `scoped` | gate recorded; p/size/complexity/process chosen | `todo`, `doing` |
| `designed` | human-reviewed spec | `todo`, `doing` |
| `planned` | reviewed plan, steps filed as children | `todo`, `doing` |
| `implementing` | code changing in a task worktree | leaf `doing`; parent `todo`/`doing` |
| `verified` | checks on a named covered tree; reviewed, or deferred to the parent | leaf `doing`; parent `todo`/`doing` |
| `closed` | retro, `tasks done` in the landing commit | `done` |

`doing` before `implementing` is a claim; `blocked` counts as `todo`.

## Gates

| From → To | Check | Judge | Record |
| --- | --- | --- | --- |
| captured → scoped | `tasks check` clean; scope set | you | `gate: scoped` |
| scoped → designed (planned) | spec, builder check | **human** | typed gate (`planned.md`) |
| designed → planned (planned) | plan, children, plan reviewer | **human** | typed gate (`planned.md`) |
| scoped → implementing (direct) | `git worktree list` | you | `gate: implementing <worktree>` |
| implementing → verified | checks ran on covered tree `<f>`; each new test seen to fail against a targeted break; live-store code ran over every record of the real store (`checks:` names it); probe when applicable | a fresh-context reviewer read the diff at `<f>` against raw evidence, hand-traced its hardest assertions and tried failure, delete and rename paths; then you | review rounds, dispositions, derived gate |
| verified → closed | `tasks check` clean; tree still `<f>` | you | `retro:`, `tasks done`, one commit |

For note grammar, read `flow/gate-notes.md` from the resolved
`tasks resolve flows --json` root.

## Stage

Use `tasks where <path>` at scoping (global Decisions, Project maturity).
Experimental and pre-release take early rules. Supported work and trial units
through `read_on` (`~/.agents/bin/trial-arm protect <id>`) take supported rules.
Every stage keeps states, checked gate notes, typed human gates, the
fingerprint and closing sequence, the retro, one fresh review at `verified`.
Tests follow the `.tt.toml` at the invoking checkout's Git top level (global
Tests), not the stage; RED → GREEN is mandatory for every correction. Hygiene
is the project's declared route, not a hard-coded `just check`.

## Working in `scoped`

Once `flow-state` says `scoped` (rule 1), before code or a planned spec,
create, lock and hydrate `.worktrees/<id>` (global Git). Move the claim
(`tasks -C .worktrees/<id> start <id>`). Record `retained:` as Retention-1
JSON (`"version":1`) per `~/.agents/skills/references/retained-item-records.md`.
Run the direct baseline now. For planned work, read `planned.md` first and
record the parent's plan base at `git worktree add`.
<!-- step:scoped atom:4a91c0e28b1447d09f3c1208e5a7b601 end -->

<!-- step:implementing atom:7f05b3d18a474023c96e5321b8daea05 begin -->
## Where the record lives

In-tree (`tasks where`: `"kind": "in-tree"`): from `git worktree add` to the
merge the record lives in the worktree (a step child's is its parent's) and
lands with the code. Run `tasks` (`-C .worktrees/<name>`), `start`, `park` and
`flow-state` there; a note written in the main checkout returns as a merge
conflict. Only the claim is shared. Briefs give absolute worktree paths and
stop on a failed `cd`.

Linked (`"linked": true`): one record copy in the overlay. Add the worktree in
the code checkout, `tasks start <id>` there, and run `flow-state` there, never
in the overlay. The closing commit is two, code first, then the overlay's
`<prefix>/tasks/` and documents. No task ids in the code repository.

Detached (`"kind": "detached"`): one copy under the project's `records`. Add
the worktree and fingerprint in the code checkout (the whole tree is covered).
Close with the code commit, the head check, then `tasks done`, which commits
the record.

## Working in `implementing`

Watch each new test fail (RED) for the expected reason before the code
(GREEN). Break the behaviour on the branch, never through a stash (that runs
against the base), and keep the RED output. Code that reads a live store
sweeps the real store; record the count. Planned children: `planned.md`.
<!-- step:implementing atom:7f05b3d18a474023c96e5321b8daea05 end -->

Use the native reviewer by default. Band serves only an operator-designated
attended occurrence, under `review dispatch` in `docs/flow-machine.md`; resolve
its receipt and drain before the gate. Protected trials dispatch directly.

<!-- step:verified atom:9c4e10a73b824f198d05e6a12f4c8903 begin -->
## The verified gate from review records

Run the registered flows root's `bin/review` by path from the worktree;
`docs/flow-machine.md` there (**Review records and decisions**) has the JSON
and failure contract. First read `review show <id> --kind impl` and the notes:
active rounds follow the last gate note. Resolve an incomplete record before a
new round; finish an earlier-procedure window under that procedure.

1. **Prepare.** Rerun the checks on the tree you will gate, settle every case
   a test names, and sweep for any pattern you fixed in one place. For direct
   work, record 3–5 task-specific failure modes or boundary inputs in Review
   Focus before verification and pin a test to each.
2. **Review.** Give the reviewer (prompt below) the `fingerprint` tree. It
   publishes its round with `<flows-root>/bin/review record <id> <file>`
   before you act (else record its JSON with `--fallback-for
   <harness>:<session>`).
3. **Correct.** The gate binds to the tree the latest review read, so any
   covered change after it, a minor fix included, needs a review of the new
   tree. Tests show a fix works; the re-review shows a reviewer read the
   gated tree.
   - *Early:* settle every finding before touching code. Important ones go into one
     RED → GREEN fix pass; a minor joins it or is deferred to an open owner.
     A disposition in task records alone needs no re-review. If covered
     content changed, one scoped re-review of the fix (prompt below) is the
     next round. If it leaves an important finding, or more covered change is
     needed, park `--waiting-on user --reason decision` with a recommendation.
   - *Supported, trial units:* up to 6 reviews (`review: impl round 1..6`); each round is
     one fix pass for its important findings and one scoped re-review; minors
     are `minor (deferred)` ledger lines with an owner. Round 6 still open:
     park `--waiting-on user --reason decision`.
4. **Decide.** `<flows-root>/bin/review decide <id> impl <round> <file>`
   (`flow/schemas/review-decisions.schema.json`): address critical and
   important findings; a deferred minor names its open owner; a user-decided
   finding records the person's own ruling, their words as the choice or the
   option id they name. A delegated decision or your reading of their words
   does not pass the gate.
5. **Derive.** It needs every active round's record and dispositions and a
   latest review on the current fingerprint:

       ~/.agents/bin/flow-gate verdict note <id> --checks "<commands and results, no semicolons or newlines>"

An early-stage planned step child that qualifies (`planned.md`, **Children's
verified gate**) instead closes on its checks with `--defer-review`; the
gate says `review: deferred to <parent-id>`, which is not a review.

## Stochastic probe (`stochastic-receipt`)

For Python parser, state reducer, validator, CLI contract or store reader
changes, probe `if`/`elif` guards in regular files in `<f>` (`ast_if_guard_disable_v1`).
Non-Python changes use targeted manual breaks.
`~/.agents/bin/flow-graph run-probe --task <id> --base <base-sha> --head-tree <f> --output <dir>/stochastic-receipt.json [--file <rel-path> ...] -- <test-cmd>`
(k 3, 60 s, `$0.00`). Triage, then `check-receipt <receipt>`. Empty pool:
`not-applicable`. Give equivalent or invalid mutants a rationale. Kill
`survived_behavior_change` with a new RED → GREEN test before advancing.
For `timeout` or `infra_error`, set `disposition` to `retried_narrower:` or
`deferred_with_reason:` before advancing. In `--checks`, e.g. `stochastic_probe 2/2
complete (1 killed, 1 equivalent_or_redundant, pool e4c321dc)`.

### Fresh-Context Code Reviewer Prompt

```text
You are performing a fresh-context independent code review for task <TASK_ID> in <WORKTREE_ABS_PATH> at covered tree `<TREE_F>`.
Read the raw evidence: the spec/plan/brief, `git diff <BASE_SHA> <TREE_F> --` (a corrective re-review: `git diff <PREV_REVIEWED_TREE> <TREE_F> --`; never `<BASE_SHA>..HEAD`; in-tree, ignore the excluded tasks/, docs/specs/, docs/plans/), tests and receipts, not the implementer's summary.
Confirm you have a shell, then execute as well as read: hand-trace the hardest assertions, run hostile and boundary inputs and the downstream consumer, try delete/rename/symlink cases where files or hooks are touched, and check every `Review Focus` item.
Write your full report to <REPORT_PATH>. Write your review as JSON outside the covered tree in the submitted shape of <FLOWS_ROOT>/flow/schemas/review-record.schema.json (`artifact` `{"kind": "impl", "ref": {"tree": "<TREE_F>"}}`; findings with severity critical|important|minor and kind defect|decision; `verdict`, `summary`, `prior` rechecks, `consequences`, `limits` naming what you did not run; omit `round`, `reviewer`, `recorded`, `input_sha256`, `repository`, `blob`), and as your last step run `<FLOWS_ROOT>/bin/review record <TASK_ID> <JSON_PATH>` from <WORKTREE_ABS_PATH>; end with the handoff it prints. If it cannot run, return the JSON in a fenced block and say why.
```
<!-- step:verified atom:9c4e10a73b824f198d05e6a12f4c8903 end -->

<!-- step:closed atom:ae16c4e29b584134da7f6432c9ebfb06 begin -->
## Closing sequence

`<f>` is `flow-state fingerprint` when verification ran: the working tree with
uncommitted edits, minus `tasks/`, `docs/specs/`, `docs/plans/` (linked or
detached: minus nothing); a dirty submodule refuses.

1. Verify; any fix moves `<f>`, so rerun until the checks pass on the tree you will land.
2. Derive the gate. `~/.agents/bin/flow-state <id>` must say `verified (…)`;
   `inconsistent` exits 3, a changed tree says `implementing (… changed)`.
3. Retro: `tasks note <id> "retro: [<step>] <pattern> — <observable effect>"`.
4. Stage what lands; require `fingerprint --index` = `fingerprint` = `<f>`
   (a half-staged file fails here: fix it before closing anything).
5. `tasks done <id> "…"`; stage the `tasks/` change (linked: in the overlay).
6. One commit of code and every `tasks/` change from 2–5 (linked: code, then overlay).
7. `~/.agents/bin/flow-state fingerprint --head` must equal `<f>`.
8. Keep each `Ruling:` (with `Why:`, `Cost:`) and `minor (deferred)` line in
   the record, then release the worktree under the global Git rules and the
   retained-item check. A step child in its parent's worktree releases
   nothing: the parent keeps it until its own close.

Detached: after 4, commit the code, require step 7, then run `tasks done`.

Earlier commits are fine: the review reads the range at `<f>`; nothing covered
may change between steps 1 and 6.

If 7 fails, or the commit fails for a reason needing a covered change: if
`tasks done` ran, `tasks edit <id> --status todo` and `tasks start <id>`; record
`gate: implementing — reopened: commit <sha> landed tree:<g>, verified tree:<f>`
or `gate: implementing — reopened: commit failed: <reason>, verified tree:<f>`,
and restart at 1. A failure outside the covered tree (signing, a hook's own
dependency) retries step 6 without reopening, once `fingerprint` still reads
`<f>`. A failed overlay commit after the code commit is retried alone, a
`tasks check` fix to its record included.
<!-- step:closed atom:ae16c4e29b584134da7f6432c9ebfb06 end -->
