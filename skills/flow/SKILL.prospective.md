---
name: flow
description: Use when a project's agent instructions name the flow skill for task work, or when asked to run a task under flow — walks one task through explicit states and gates recorded as notes on the task.
---

# flow

<!-- step:captured atom:1b72e4a05c3849128d6f0a23b4c5d600 begin -->
One task, a few states, a gate on every transition. Inside a state you choose
the method; at a gate you produce the artifact, run the check, get the judge's
verdict, and write the record. The record is a note on the task, checked before
it is written, since a note once written stays in the record:

    n="gate: <state> — <evidence>"
    ~/.agents/bin/flow-state check "$n" && tasks note <id> "$n" --stamp

Run both lines as one command: a separate call starts a fresh shell with `$n`
empty. `check` prints `gate <state>` and exits 0;
an outcome note (`review:`, `gate comment (`, …) prints `outcome <shape>` and exits 0; `malformed: <why>` (exit 3)
or `not a gate` (exit 4) means fix the note and check it again. Keep `` ` ``,
`$` and `"` out of the gate text: the shell expands them inside the quotes.
`--stamp` records this session on the note, so each stage is attributed to the
session that ran it. Every `gate:` note below is written this way.

`~/.agents/bin/flow-state <id>` tells you where a task is;
`~/.agents/bin/flow-state fingerprint` names the content you verified.
`~/.agents/bin` is a directory of links into the owning checkouts; nothing puts the
script on PATH, so always call it by that path (or `bin/flow-state` when standing
in `flows`).

## Rules

1. **Find the state.** `~/.agents/bin/flow-state <id>`. `outside` means
   the record predates the flow. Before adopting an open record into `scoped`,
   triage whether its outcome was already satisfied elsewhere with no owning-project
   verification left (`tasks drop <id> "<why>"` → `outside (dropped)`). Otherwise
   confirm it is scoped (priority, size, complexity, and process set; a body that
   states outcome, approach, verification, and coarse `Touches`/`Needs` footprint —
   scope it if not), then record `gate: scoped — adopted`. A `done` or
   `dropped` record is never adopted; nothing is backfilled onto closed work.
2. **Work freely inside a state.** The state names the artifact you are
   producing; how you produce it is yours.
3. **Advance only through the gate.** Artifact, check, judge, record, in that
   order. Never write the record without the gate; never move on without the
   record.
4. **Take back edges out loud.** When work in a state shows an earlier gate no
   longer holds, write `gate: scoped — invalidated: <why>` and say so. Every
   later approval is gone; on the direct path also `tasks edit --process planned`.
   When a spec or plan amendment splits or narrows approved scope, include a
   Residual Scope Accounting table (`delivered_here`, `transferred_to_open_task`,
   `deferred_by_ruling`, `dropped_by_user`).
5. **Park before you stop.** A turn never ends with the task open and work
   still owed unless `tasks park <id> "<next step>"` names who acts next; only
   `closed` needs no park, and a gate record is not one (`gate: implementing`
   is written on entry, with everything still ahead). A step you own — the
   fresh-context review at `implementing → verified`, a check you have not
   rerun, a child not yet dispatched — is parked as *your* next step, never
   reported as pending for the human; `--waiting-on user` is only for a human
   gate or an explicit handoff (`--reason review`). The next step is an action
   and who takes it, never a state ("waiting for next steps"); an unblocked task
   is not parked between increments. Background work follows AGENTS.md
   "Processes": nothing the harness does not track is waited on across a turn. The closing message reports
   what you observed, not what the turn ending implies: which work has stopped,
   what is still running (a background check, a dispatched child) and how its
   result is picked up, and who acts next — "Task 7 is committed; its review
   has not run; nothing is running" — never "review is underway". A host
   pointer a live test repointed into the worktree (a launcher symlink, a
   service unit, a config include) is restored before the park, or the park
   note names it; the next session must not inherit it unknowingly. Run
   `tasks retained checkpoint` and `host-load --section session` before parking.
6. **Retro before done.** Two or three lines, `tasks note <id> "retro: [<step>] …"`, on
   which pattern helped or hurt on this task and its observable effect. `~/.agents/bin/retros` lists the
   retros of every registered project, newest first (`--since <date|Nd|Nw>`,
   `--project <prefix>`, `--json`); it is what the curation pass reads and cross-checks
   against stamped session logs. A lesson
   about the tooling rather than the task is also feedback (the Feedback section
   of the global instructions): file it and put the returned id in the retro.
   A review that arrives on the spec, plan, or implementation is also a `review:`
   round and a follow-up to closed work carries `concerns:` (the Task notes
   section of the global instructions); the `verified` gate's `review:` field
   records dispositions and is not a round.
<!-- step:captured atom:1b72e4a05c3849128d6f0a23b4c5d600 end -->

<!-- step:scoped atom:4a91c0e28b1447d09f3c1208e5a7b601 begin -->
## States

| State | Meaning | Status allowed |
| --- | --- | --- |
| `captured` | unscoped idea | `idea` |
| `scoped` | p/size/complexity/process chosen, work understood | `todo`, `doing` |
| `designed` | spec exists and the human reviewed it | `todo`, `doing` |
| `planned` | plan reviewed, steps filed as children, none started | `todo`, `doing` |
| `implementing` | code changing in a task worktree | leaf `doing`; parent `todo`/`doing` |
| `verified` | checks ran against a named covered tree, fresh-context review done | leaf `doing`; parent `todo`/`doing` |
| `closed` | retro written, `tasks done` in the landing commit | `done` |

`doing` before `implementing` is a claim, nothing more; a parent's status is
only ever a claim and says nothing about its phase. `blocked` counts as
`todo`. `park`/`start` keep the state.

## Gates

| From → To | Artifact | Check | Judge | Record |
| --- | --- | --- | --- | --- |
| captured → scoped | scope brief in the body | `tasks check` clean; p/size/complexity/process set | you | `tasks edit … --process`, `gate: scoped` |
| scoped → designed (planned) | design spec | file exists, no placeholders, builder check recorded | **human** | `tasks edit --spec`, then the gate question (below); the gate note is written by `flow-gate take`, never by hand |
| designed → planned (planned) | plan with `### Task N:` headings, one child per heading filed scoped | `tasks check` clean, closure boundary check and plan reviewer recorded | **human** | `tasks edit --plan`, children with `--step`, then the gate question (below); the gate note is written by `flow-gate take`, never by hand |
| scoped → implementing (direct) | task worktree | `git worktree list` | you | `tasks start`, `gate: implementing <worktree>` |
| implementing → verified | verification output; each review finding with severity and disposition | commands ran against covered tree `<f>`; tests exist before the code they cover, and each new test was seen to fail against a targeted break of the behaviour it checks; code that reads a live store (task records, session stores, an index) ran over every record of the real store it reads, and `checks:` names that run; bounded stochastic probe run when applicable; `flow-state check` passes on the note before it is written (`flow/gate-notes.md`) | a reviewer without your context, dispatched by you, read the diff at `<f>` against the raw evidence it rests on (sources, transcripts, records, not your summary), hand-traced its hardest assertions, and tried its failure paths and, where it touches files or hooks, the delete and rename cases; then you | the reviewer's own `review record` for each round, your `review decide` dispositions, then `flow-gate verdict note` over every active round (below); the `gate: verified` note is derived, never typed |
| verified → closed | retro, the landing commit | `tasks check` clean; covered tree still `<f>` | you | `retro:`, `tasks done`, one commit (below) |

In the gate note a finding is `important` or `minor`, `addressed` or `deferred`;
`flow-gate verdict note` writes each from its typed record as
`<severity> <disposition> [<owner>] <round>/<id> <title>`, with commas and semicolons
in the title turned to spaces. The `checks:` text has no semicolon, since `;` separates
the fields: join its commands with commas or "and". `important deferred` is not
a verdict: address it or do not write the gate. A deferred finding names its
owner, the open task that takes it up, as the first token of its text:
`minor deferred flows-0a0b0c 1/M2 rename the helper`. File that follow-up (or pick an
open task that covers it) before the gate, from the main checkout or the task
worktree: `flow-state check` reads the owner in both. It refuses a deferred
finding with no owner id, or one whose owner is closed in either checkout or
found in neither (done, dropped, moved or not found; for a moved owner, name
the id it moved to). The reviewer label is the latest round's credited label
from its record, without effort, plus `session:<harness:id>` when the record has a
reviewer session; `review record` stamps both from runtime evidence, never from what
the reviewer says of itself. A Claude Code reviewer is credited as bare
`claude-code`, since a subagent cannot be told from its parent. A bare harness
(`codex`) means the reviewer's model could not be verified; never guess one. `none`
means no independent review happened; the skill does not close on it.

## Working in `scoped`

- **Worktree first:** Before changing code or drafting a planned spec, create and hydrate `.worktrees/<id>` (`work-link --ensure .worktrees`, `git worktree add`, `git worktree lock`, `just setup` or the project's declared setup route), move the claim (`tasks -C .worktrees/<id> start <id>`), and record the `retained:` worktree note. Direct tasks run their baseline suite now; planned tasks defer baseline tests to execution Setup.
- **Intent recovery (planned path):** Read the task body, notes, references, `source`, parent chain, and `session-logs` before asking questions or drafting; record an origin playback note separating the user's words from agent proposals. Ask only unresolved user decisions (taste, scope, priority, spend, external action); settle bounded technical choices with a stated recommendation and 1-clause reason.
- **Spec authoring and Builder Check:** Write a proportional spec at `docs/specs/YYYY-MM-DD-<topic>-design.md` (in the profile's destination) covering intent/evidence, goals/non-goals/anti-goals, 2–3 approaches with trade-offs, decided contracts, upfront cost estimate if metered calls apply, and builder latitude. Freeze the spec revision and dispatch one fresh-context read-only Builder Check subagent before posting the `designed` gate. Attach its report (`files:builder-check-report.md`) and record `review: spec round 1` (so the first human decision via `flow-gate take` writes `round: spec 2`).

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
<!-- step:scoped atom:4a91c0e28b1447d09f3c1208e5a7b601 end -->

<!-- step:designed atom:5d83f1b96e254801a74c3109f6b8c702 begin -->
## Human gates through the inbox

A human gate (`designed`, `planned`) is one relay question bound to the artifact's revision,
and its answer is the record (design: `docs/specs/2026-10-15-typed-gates-design.md`). The
tools are `~/.agents/bin/flow-gate` (or `bin/flow-gate` in `flows`) and the `relay` CLI; relay's
service must be running, and when it is not (`SERVE_UNAVAILABLE`) you park
`--reason environment` and write no gate by hand.

1. Post the question once the artifact is ready, with the path git sees it at:

       ~/.agents/bin/flow-gate ask <id> designed --artifact docs/specs/<spec>.md

   `ask` fails when no session identity is available: set `FLOW_GATE_AGENT` to
   `<claude-code|codex|opencode>:<id>` (the harnesses supply it as `CLAUDE_CODE_SESSION_ID` or
   `CODEX_THREAD_ID`). Any relay failure of `ask` (relay not running, relay not installed or not
   on PATH) means park `--reason environment` and write no gate by hand.

   It prints the question id `<qid>` and the three ways to answer. Say them to the person
   in the terminal, as prose: the artifact, its revision, accept or request changes, and a
   reason. Never ask through the harness's native question tool: relay's hook route turns
   that into a second inbox entry while the person is away.
2. Wait a little:

       ~/.agents/bin/flow-gate wait <qid> --minutes 5

   Keep the checkout path printed by `ask` as `<question-checkout>`. Branch on the
   wait exit status. If it exits 0, run `~/.agents/bin/flow-gate take <id> <qid>` in
   that checkout. If it exits 3 (still pending), park:

       tasks park <id> "answer gate question <qid> (phone, relay inbox, or here); then resume in <question-checkout> and run flow-gate take <id> <qid>" --waiting-on user --reason review

   If it exits 1 with `gone`, `ask` again. Any other exit 1 is an error (relay down or missing):
   park `--reason environment`.

3. An answer given to you in words goes through the tool, never into a note.
   Run `take` from `<question-checkout>`:

       ~/.agents/bin/flow-gate answer <qid> accept
       ~/.agents/bin/flow-gate answer <qid> request-changes --reason "<one line>"
       ~/.agents/bin/flow-gate take <id> <qid>

4. `take` prints an outcome word first and you branch on it: `accepted` (the gate and its
   review round are written; go on), `changes-requested` (the reason is on the record; revise,
   then `ask` again), `declined` (not from there: ask at the desk, post the desk's decision as a
   new question and relay it), `stale` (the artifact changed after the answer: `ask` again),
   `waiting` (park again), `gone` (expired or withdrawn: `ask` again). `take` exits 1 on a
   contract break, or when relay cannot be reached while an accepted answer's comment is still
   owed: re-run `take` once relay is back; it writes nothing twice. A first-time
   wrong-checkout refusal writes and consumes nothing; resume in the checkout
   named in the error and retry. Symlink aliases and subdirectories of that
   checkout are accepted. Record-first partial/pruned recovery remains available.
5. If you must change the artifact while a question is pending, withdraw it first:
   `~/.agents/bin/flow-gate withdraw <qid>`, then `ask` again. A withdrawal refused with
   `ANSWERED` means an answer arrived first: `take` it and let the revision check decide.

The typed gate note carries the revision, the message id, the surface the answer came from
(`phone`, `desktop`, `cli`, or `terminal` when you relayed it) and the review round it
reserved; `flow-state <id>` shows `designed (message:<qid>, <surface>)`. A free-text
`gate: designed <path>` is the adoption of a gate decided before this procedure existed and
is not written for a gate decided under it.

## Authoring the implementation plan (`designed → planned`)

- **Structure and contracts:** Write the plan at `docs/plans/YYYY-MM-DD-<topic>-plan.md` with `Goal`, `Architecture`, `Tech Stack`, `Spec` (path, commit, sha256), `Global Constraints`, `Review Focus` (top 5 uncovered failure modes pinned to tasks), and `### Task N:` headings. Each `### Task N:` carries `Files`, `Interfaces` (`Consumes`/`Produces`), `Footprint` (`Touches`/`Needs`), `Outcome Contract` (`intended_outcome`, `produced_artifact`, `expected_effect`, `verification_receipt`), and bite-sized TDD steps (`Write failing test -> Verify fail -> Implement -> Verify pass -> Commit`). Never use file-count caps or file-operation atomicity as task boundaries, and avoid full-program code transcripts.
- **Closure Boundary Check and Residual Scope Accounting:** Ensure the delivery task can close on repository/records checks and fresh-context review without holding a worktree open across an unbounded phone/service/trial wait. Split live external qualification or global host/skill activation into separate dependent tasks (`tasks add` + `tasks dep`) and include a **Residual Scope Accounting** table placing every spec slice into `delivered_here`, `transferred_to_open_task`, `deferred_by_ruling`, or `dropped_by_user`.
- **Plan Reviewer and step children:** Run a fresh-context Plan Reviewer subagent on the frozen plan revision (`review: plan round 1`), file one scoped child per `### Task N:` (`tasks add ... --parent <id> --step <N> --process direct` + `gate: scoped — step of <parent> plan`), link `tasks edit <id> --plan ...`, and post `flow-gate ask <id> planned --artifact <plan>` with a 1-line execution-mode recommendation (subagent-driven vs. inline).

### Plan Reviewer Subagent Prompt

```text
You are reviewing a frozen implementation plan against its approved design specification.
Read the spec at <SPEC_PATH> (<SPEC_REV>) and the plan at <PLAN_PATH> (<PLAN_REV>).

Write your full report to <REPORT_PATH> and check:
1. Spec Coverage & Residual Scope Accounting: Every spec requirement is either implemented in a task or accounted for in the Closure Boundary Check / Residual Scope Accounting table.
2. Right-Sized Tasks & TDD Steps: Each `### Task N:` has `Files`, `Interfaces`, `Footprint` (`Touches`/`Needs`), `Outcome Contract`, and `RED -> GREEN` verification steps without placeholder text.
3. Interface & Hash Consistency: Function signatures, schema fields, regexes, and canonical JSON digests agree across tasks and match the spec.
4. Review Focus: The plan's `Review Focus` names concrete failure modes and pins each to a test in an owning task.

End with `Verdict: accept` or `Verdict: revise` and finding counts (`important <n>, minor <m>` or `none`).
```
<!-- step:designed atom:5d83f1b96e254801a74c3109f6b8c702 end -->

<!-- step:planned atom:6e94a2c07f364912b85d4210a7c9d804 begin -->
## Planned parent and children

The parent reaches `planned`; its children are filed there with `--parent`,
`--step`, `--complexity`, `--process` and a body that is their scope brief,
plus `gate: scoped — step of <parent> plan`. Each direct child runs
`implementing → verified → closed` in the parent's worktree. The parent is
`implementing` from the first child that starts until its own integration
verification (whole branch, full suite, one fresh review of the combined
diff), which needs every child closed. Never write `gate: implementing` on a
planned parent (except `gate: implementing — reopened: <why>` after a failed
close); `flow-state` derives `implementing` automatically once a child leaves
`scoped`. A child whose invalidation changes the plan writes
`gate: scoped — invalidated` on the parent too. A child's
implementer may commit before its review, as subagent-driven development does;
the child's closing commit then carries its `tasks/` changes and whatever is
still uncommitted (see Closing sequence).

Any brief that hands work to an implementer (a child's scope brief, a subagent
dispatch) carries the contract the piece must satisfy, or its path, and a
one-line why for each detail that looks removable: an implementer who does not
know why a detail exists simplifies it away.

## Execution Setup: external workspace creation vs. reuse

Before starting `Task 1`, initialize or reuse the external plan workspace
(`WORKSPACE="$WORK_ROOT/<project>/<parent-id>/plans/<plan-key>"`) without
overwriting an existing recovery ledger:

```sh
# Workspace setup and reuse
PLAN_REAL=$(cd -- "$(dirname -- "$PLAN")" && printf '%s/%s' "$(pwd -P)" "$(basename -- "$PLAN")")
mkdir -p "$WORKSPACE"
if [[ ! -e "$WORKSPACE/plan-path" ]]; then
  if [[ -n $(find "$WORKSPACE" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
    echo "refusing an occupied workspace without a plan identity: $WORKSPACE" >&2
    exit 2
  fi
  (set -o noclobber; printf '%s\n' "$PLAN_REAL" > "$WORKSPACE/plan-path")
  (set -o noclobber; printf '# SDD ledger — plan: %s\n' "$PLAN_REAL" > "$WORKSPACE/progress.md")
else
  if [[ ! -f "$WORKSPACE/plan-path" || $(cat "$WORKSPACE/plan-path") != "$PLAN_REAL" ]]; then
    echo "workspace plan-path mismatch in $WORKSPACE" >&2
    exit 2
  fi
  if [[ ! -f "$WORKSPACE/progress.md" || $(head -n 1 "$WORKSPACE/progress.md") != "# SDD ledger — plan: $PLAN_REAL" ]]; then
    echo "workspace progress.md header mismatch in $WORKSPACE" >&2
    exit 2
  fi
fi
```

On creation, record the `retained:` scratch note for `$WORKSPACE`, run the
deferred baseline test suite (or focused baseline under `.tt.toml` policy-off
checkouts, recording command and test count), and append (`>>`) the pre-flight
conflict scan over tasks with overlapping `Interfaces` or `Touches` (plus any
`Ruling:` lines with `Why:` and `Cost:`) to `$WORKSPACE/progress.md`. On reuse,
preserve `$WORKSPACE/progress.md` intact and resume from the first incomplete
child task.
<!-- step:planned atom:6e94a2c07f364912b85d4210a7c9d804 end -->

<!-- step:implementing atom:7f05b3d18a474023c96e5321b8daea05 begin -->
## Where the record lives

In an in-tree project (`tasks where` says `"kind": "in-tree"`), from
`git worktree add` until the merge, the task's record lives in the
worktree it works in (a direct child's is its parent's; a planned child with
its own worktree uses that one), because the record lands with the code. Read
and write it there, from inside the worktree or with
`tasks -C .worktrees/<name>` and `flow-state` run inside it: the main
checkout's copy is as of the last merge, and a note written to it diverges and
comes back as a merge conflict. `start` and `park` write the record too, so
run them there; only the claim they take or release is shared across
checkouts. A note on another task (a planned child invalidating its parent)
goes where that task's record lives. Every brief you dispatch gives
absolute worktree paths and says to stop on a failed `cd` rather than fall
back to another directory.

In a linked checkout (`tasks where` says `"linked": true`) the record has one
copy, in the project's root in the overlay repository, and every checkout reads
and writes that copy. Add the worktree in the code checkout and run
`tasks start <id>` there to move the claim. Run `flow-state` and every
fingerprint in that code worktree, never in the overlay: the overlay's records
sit below its top level, so its fingerprint moves with every note. The closing
sequence's one commit becomes two, code first: the code commit in the code
repository, then the matching commit of `<prefix>/tasks/` and the documents in
the overlay. Task ids never appear in the code repository: its commits,
branches, pull requests and docs cite the repository's own issue key when there
is one.

In a detached project (`"kind": "detached"`) the record has one copy under
the project's `records`, whatever branch the code is on: every checkout and
worktree reads and writes that copy, and the paragraph above does not apply.
Add the worktree in the code checkout and run `tasks start <id>` there to move
the claim. Run `flow-state` and every fingerprint in that code worktree; the
fingerprint covers the whole tree, since none of the record sits in it. The
closing sequence becomes the code commit, then `tasks done`, whose record
commit lands in the records repository: in that order, so the done note's
provenance follows the landed code. Task ids may appear in a detached
project's commits and branches.

## Executing tasks (`implementing`)

- **Continuous execution:** Execute tasks without between-task human check-ins. Stop only on the 4 hard stops (destructive operation, security-sensitive action, unapproved external side effect, or a broken plan where every path is a guess) or when `hq pause status --json` reaches a turn limit.
- **TDD and live stores:** Write the failing test first and watch it fail (`RED`) for the expected reason before writing production code (`GREEN`). When code reads a live store, sweep the real store and record the count.

### Implementer Subagent Prompt

```text
You are implementing Task <N> (<CHILD_ID>) in worktree <WORKTREE_ABS_PATH>.
First run: `cd <WORKTREE_ABS_PATH>` (if `cd` fails, stop immediately and report BLOCKED).

Read the extracted task brief at <BRIEF_PATH> and active rulings in <WORKSPACE>/progress.md.
Do not spawn subagents. Follow TDD strictly:
1. Write the failing test(s) named in the brief and run <FOCUSED_TEST_CMD> to watch them fail (RED).
2. Implement the minimal code to satisfy the contract and interfaces, preserving every stated invariant.
3. Run <FOCUSED_TEST_CMD> and `just check` to confirm GREEN.
4. Commit your changes on the worktree branch using a conventional commit message (no AI attribution trailers).

Return your status (`DONE`, `DONE_WITH_CONCERNS`, `NEEDS_CONTEXT`, or `BLOCKED`), the commit SHA, and the exact test commands and counts run.
```

### Single-Subagent Batching Prompt

Use only when 2–3 tasks have disjoint `Footprint.Touches`, no `Consumes -> Produces` dependency, and small same-shape edits:

```text
You are implementing a batch of independent same-shape tasks (<TASK_LIST>) in <WORKTREE_ABS_PATH>.
First run: `cd <WORKTREE_ABS_PATH>` (stop immediately if `cd` fails).

For each task in <TASK_LIST> sequentially:
1. Read its brief at <BRIEF_PATH_i>, run the RED failing test, implement the change, verify GREEN with <FOCUSED_TEST_CMD> and `just check`, and create a separate conventional commit for that task.
2. Stop and report if any task in the batch fails verification or touches files outside its declared `Footprint.Touches`.
```
<!-- step:implementing atom:7f05b3d18a474023c96e5321b8daea05 end -->

Use the native implementation reviewer by default. An operator-designated attended
occurrence may select Band only after the local Flows gate and recorder are active,
the participating hosts enforce the same pin, and the selected routes and grant are
qualified. Use the same source command on recovery, with the original dispatch key,
and resolve its receipt and drain before writing the verified gate. The local
`review dispatch` contract is described in `docs/flow-machine.md` in the registered
Flows checkout. Keep directly dispatched reviews for both protected trials.

<!-- step:verified atom:9c4e10a73b824f198d05e6a12f4c8903 begin -->
## The verified gate from review records

The fresh-context reviewer records its own review as its last step and returns the handoff
the command prints. Its brief (below) gives the record shape and the covered tree `<f>`
(`~/.agents/bin/flow-state fingerprint` at dispatch). The reviewer writes its JSON outside the
covered tree and runs, from the task worktree:

    ~/.agents/bin/review record <id> <file>

`review record` computes the round, stamps the reviewer's identity from runtime evidence,
attaches the full record and its Markdown report, and writes `review: impl round <n>` in one
attach. Its handoff names the address, the verdict, each finding with whose decision it is,
and the pointer `files:review-impl-<n>.json sha256:<…>`; `review show <id>` reads the rest. A
reviewer that cannot run it returns the JSON, and you record it with
`review record <id> <file> --fallback-for <harness>:<session>`, which credits only the
reviewer's bare harness and keeps your own identity as the recorder's.

1. Address the findings within the bounded corrective loop (1 initial review + up to 5
   corrective fix passes / 6 reviews total; `review: impl round 1..6`). Minor findings never
   enter a fix round; log them as `minor (deferred): <one-liner>` in `$WORKSPACE/progress.md`.
   Batch `important` findings into one `RED -> GREEN` fix pass per round, producing a new
   covered tree, and dispatch one scoped re-review over `FIX_BASE..HEAD` that records its own
   round. If round 6 still has an unresolved `important` finding or spec gap, stop and park
   `--waiting-on user --reason decision`.
2. Record each round's dispositions yourself, apart from the review, with
   `~/.agents/bin/review decide <id> impl <n> <file>`: one `disposition` per finding,
   `addressed` with the `{"tree": "<f>"}` that holds the fix, or for a minor `deferred` with
   `owner`, the id of the open task that takes it up (one follow-up for the task's deferrals,
   or an open task that covers them). A finding whose decider is the user also needs the
   user's ruling as a `decision` event carrying their exact words and where they said them;
   your disposition carries it out and names the same `choice`. Your proposal alone never
   stands in for it.
3. Derive the gate from every active round since the current gate opened; it takes no files:

       ~/.agents/bin/flow-gate verdict note <id> --checks "<commands and results, no semicolons or newlines>"

   It refuses a round without a complete typed record and its note (a pre-cutover
   `verdict-<n>.json` round is finished with the pre-cutover flow-gate), a finding without a
   disposition, a critical or important finding not `addressed`, a `rejected` or `decided`
   disposition, a user decision without the human's event or with a different choice, a
   deferral without an open owner, and a latest reviewed tree other than the current
   fingerprint. It writes the `gate: verified` note through `flow-state check` with every
   active round's findings (a critical one shows as `important`) and the latest round's
   reviewer label. Then continue the closing sequence at step 3 (the retro).

Rounds and decisions are published atomically on one host: record a task's reviews and
decisions from one coordinating host at a time, normally the one that holds its claim.

## Bounded stochastic verification probe (`stochastic-receipt`)

When a task modifies a parser, state reducer, validator, CLI contract, or store reader, run a
bounded stochastic probe over `ordered_candidates` in `BASE..HEAD` (default `requested_k = 3`,
`effective_k = min(requested_k, |E|)`, wall-time cap 60s, `$0.00` metered spend) using
`sha256_ranking_v1` (`seed = "<task-id>:<head_tree>:<pool_sha256>"` where `pool_sha256` is the
SHA-256 of compact UTF-8 JSON `json.dumps(ordered_candidates, separators=(",", ":"), ensure_ascii=False)`).
Execute the probe and validate the receipt with `~/.agents/bin/flow-graph run-probe --task <id> --base <base-sha> --head-tree <tree-f> --output <dir>/stochastic-receipt.json [--file <rel-path> ...] -- <test-cmd>` (and re-validate after any manual triage with `~/.agents/bin/flow-graph check-receipt <dir>/stochastic-receipt.json`):

- Empty pool (`|E| = 0`): record `status: "not-applicable"`, `effective_k: 0`, `chosen: []`, `outcomes: []`.
- `survived_behavior_change` (with concrete `counterexample`): blocks `gate: verified` until killed by a new `RED -> GREEN` test.
- `equivalent_or_redundant` or `invalid_mutant` (with recorded `rationale`): non-blocking.
- `timeout` or `infra_error`: sets `status: "incomplete"` and blocks unless `disposition` is `"retried_narrower: <why>"` or `"deferred_with_reason: <why>"`.

Worked receipt and comma-separated `--checks` summary example (`flows-d10001`, `pool_sha256` = `"e4c321dc71ce90be5766ed91b24e4c8ca14d7aabb6e52fc0c2774193cebc7e0c"`):

```sh
~/.agents/bin/flow-gate verdict note flows-d10001 \
  --checks "just test-one bin/test_flow_gate.py 42 passed, just check ok, stochastic_probe 2/2 complete (1 killed, 1 equivalent_or_redundant, pool e4c321dc)"
```

### Fresh-Context Code Reviewer Prompt

```text
You are performing a fresh-context independent code review for task <TASK_ID> in <WORKTREE_ABS_PATH> at covered tree `<TREE_F>` (diff range `<BASE_SHA>..HEAD`).
Read the raw evidence directly: the spec/plan/task brief, `git diff <BASE_SHA>..HEAD`, test files, and verification receipts (do not rely on the implementer's summary).

Hand-trace the hardest assertions, try failure/boundary paths, check delete/rename/symlink cases where files or hooks are touched, and check every item in `Review Focus`.
Write your full narrative review report to <REPORT_PATH>. Then write your review as JSON outside the covered tree, in the submitted shape of `flow/schemas/review-record.schema.json`, and record it as your last step with `~/.agents/bin/review record <TASK_ID> <JSON_PATH>` run from <WORKTREE_ABS_PATH>; end your final message with the handoff it prints:
- `schema`: 1, `kind`: "review-record", `task`: "<TASK_ID>", `artifact`: `{"kind": "impl", "ref": {"tree": "<TREE_F>"}}`
- `verdict`: "accept" or "revise"; `summary`: your headline paragraph, verbatim prose
- `findings`: each `{"id": "N1", "severity": "critical"|"important"|"minor", "kind": "defect"|"decision", "title": "<one line>", "body": "<what is wrong>", "reason": "<why it matters>"}`; a `decision` finding adds `"decision": {"decider": "user"|"author", "question": "<one line>", "options": [...], "recommendation": {"option" or "text", "reason"}}`
- `prior`: the earlier-round findings you rechecked, `{"ref": "<round>/<id>", "status": "resolved"|"open"|"superseded", "method": "executed"|"read"|"not-checked"}`
- `consequences` and `limits`: lists of prose (what approval adopts; what you did not run or read)
Do not supply `round`, `reviewer`, `recorded`, `input_sha256`, `repository` or `blob`: the tool adds them. If `review record` cannot run, return the JSON in a fenced block and say why.
```
<!-- step:verified atom:9c4e10a73b824f198d05e6a12f4c8903 end -->

<!-- step:closed atom:ae16c4e29b584134da7f6432c9ebfb06 begin -->
## Closing sequence

`<f>` is `~/.agents/bin/flow-state fingerprint` at the moment verification ran. It hashes
the working tree, uncommitted edits included, minus `tasks/`, `docs/specs/`,
`docs/plans/` (in a linked or detached checkout, minus nothing: those paths are the code's own); a
dirty submodule makes it refuse until clean.

1. Verify; any fix moves `<f>`, so re-run until the checks pass on the tree you will land.
2. The `gate: verified` note is written by `~/.agents/bin/flow-gate verdict note` (above); then `~/.agents/bin/flow-state <id>` must print `verified (findings: …)`, not `inconsistent`; it exits 3 on `inconsistent`, and a changed tree prints `implementing (… covered content changed)` and exits 0, which step 4 catches.
3. Write a step-tagged strategy retro: `tasks note <id> "retro: [<step>] <pattern that helped or hurt> — <observable effect>"`.
4. Stage what will land; require `fingerprint --index` = `fingerprint` = `<f>` (both via `~/.agents/bin/flow-state`). A half-staged file fails here — fix it before anything is closed.
5. `tasks done <id> "…"`; stage the `tasks/` change (linked: `<prefix>/tasks/` in the overlay; detached: nothing, `tasks done` commits in the records repository).
6. One commit: code and every `tasks/` change from 2–5 (linked: the code commit, then the overlay commit; detached: the code commit alone, taken before step 5's `tasks done`).
7. `~/.agents/bin/flow-state fingerprint --head` must equal `<f>`.
8. Preserve all ledger `Ruling:` (with `Why:` and `Cost:`) and `minor (deferred)` lines in the task record or an attached ledger (`tasks attach`), inspect ignored files (`git status --ignored --porcelain`), verify no host pointer resolves into `.worktrees/<id>`, and run `tasks retained checkpoint`, `host-load --section session`, and `tt-report` before unlocking/removing `.worktrees/<id>`.

Code may already be committed before step 1: a series of commits during `implementing`
is normal, as a subagent-driven implementer commits before its review. The review then
reads that range at `<f>`, and step 6's commit carries the `tasks/` changes plus whatever
is still uncommitted. What matters is that nothing covered changes between step 1 and
step 6.

If 7 fails, or the commit itself fails for a reason that needs a covered
change: `tasks edit <id> --status todo`, `tasks start <id>`, then record
`gate: implementing — reopened: commit <sha> landed tree:<g>, verified tree:<f>`
(head check failed) or
`gate: implementing — reopened: commit failed: <reason>, verified tree:<f>`
(commit failed), and start again at 1. A commit that failed for a reason outside the covered
tree (signing, a hook's own dependency) is retried at 6 with no reopening note — after
`~/.agents/bin/flow-state fingerprint` still reads `<f>`; if it does not, the tree changed
and you are back at 1. In a linked checkout, a failed overlay commit after the code
commit landed is retried alone; fixing the record it carries (a `tasks check` finding)
is part of that retry, not a reopening.

## Opting in

One line in a project's `AGENTS.md`:

> This project uses the `flow` skill for task work. Superpowers process skills
> (brainstorming, writing-plans, executing-plans) do not trigger here; their
> implementation skills may be used inside a state when they fit.

The reference machine is `docs/flow-machine.md`
in the `flows` checkout. Its graph
is `flow/graph.json` there, rendered as `flow/graph.md`; `flow-graph check` keeps the two in
step with `flow-state` and `flow/steps/*.json`.
<!-- step:closed atom:ae16c4e29b584134da7f6432c9ebfb06 end -->
