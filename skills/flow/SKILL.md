---
name: flow
description: Use when a project's agent instructions name the flow skill for task work, or when asked to run a task under flow — walks one task through explicit states and gates recorded as notes on the task.
---

# flow

One task, a few states, a gate on every transition. Inside a state you choose
the method; at a gate you produce the artifact, run the check, get the judge's
verdict, and write the record. The record is a note on the task, checked before
it is written, since a note once written stays in the record:

    n="gate: <state> — <evidence>"
    ~/.agents/bin/flow-state check "$n" && tasks note <id> "$n" --stamp

Run both lines as one command: a separate call starts a fresh shell with `$n`
empty. `check` prints `gate <state>` and exits 0; `malformed: <why>` (exit 3)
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
   the record predates the flow. An open one is adopted: confirm it is scoped
   (process set, a body that says outcome, approach, verification — scope it
   if not), then record `gate: scoped — adopted`. A `done` or
   `dropped` record is never adopted; nothing is backfilled onto closed work.
2. **Work freely inside a state.** The state names the artifact you are
   producing; how you produce it is yours.
3. **Advance only through the gate.** Artifact, check, judge, record, in that
   order. Never write the record without the gate; never move on without the
   record.
4. **Take back edges out loud.** When work in a state shows an earlier gate no
   longer holds, write `gate: scoped — invalidated: <why>` and say so. Every
   later approval is gone; on the direct path also `tasks edit --process planned`.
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
   note names it; the next session must not inherit it unknowingly.
6. **Retro before done.** Two or three lines, `tasks note <id> "retro: …"`, on
   which pattern helped or hurt on this task. `~/.agents/bin/retros` lists the
   retros of every registered project, newest first (`--since <date|Nd|Nw>`,
   `--project <prefix>`, `--json`); it is what the curation pass reads. A lesson
   about the tooling rather than the task is also feedback (the Feedback section
   of the global instructions): file it and put the returned id in the retro.
   A review that arrives on the spec, plan, or implementation is also a `review:`
   round and a follow-up to closed work carries `concerns:` (the Task notes
   section of the global instructions); the `verified` gate's `review:` field
   records dispositions and is not a round.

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
| scoped → designed (planned) | design spec | file exists, no placeholders | **human** | `tasks edit --spec`, `gate: designed <path>` |
| designed → planned (planned) | plan with `### Task N:` headings, one child per heading filed scoped | `tasks check` clean | **human** | `tasks edit --plan`, children with `--step`, `gate: planned <path>` |
| scoped → implementing (direct) | task worktree | `git worktree list` | you | `tasks start`, `gate: implementing <worktree>` |
| implementing → verified | verification output; each review finding with severity and disposition | commands ran against covered tree `<f>`; tests exist before the code they cover, and each new test was seen to fail against a targeted break of the behaviour it checks; code that reads a live store (task records, session stores, an index) ran over every record of the real store it reads, and `checks:` names that run; `flow-state check` passes on the note before it is written (see the gate-note grammar below) | a reviewer without your context, dispatched by you, read the diff at `<f>` against the raw evidence it rests on (sources, transcripts, records, not your summary), hand-traced its hardest assertions, and tried its failure paths and, where it touches files or hooks, the delete and rename cases; then you | `gate: verified tree:<f> — checks: <commands and results, without ";">; review: none \| <severity> <disposition> [<owner-id>] <text>, …; reviewer: <harness/model \| harness \| human \| none> [session:<harness:id>]` |
| verified → closed | retro, the landing commit | `tasks check` clean; covered tree still `<f>` | you | `retro:`, `tasks done`, one commit (below) |

The gate-note grammar is at `flow/gate-notes.md` under the registered flows
checkout. Run `tasks resolve flows --json`, verify that `results` contains
exactly one row with `status: "resolved"`, and open `flow/gate-notes.md`
relative to that row's `root`.

A finding is `important` or `minor`, `addressed` or `deferred`; its text has no
comma or semicolon. The `checks:` text has no semicolon either, since `;` separates
the fields: join its commands with commas or "and". `important deferred` is not
a verdict: address it or do not write the gate. A deferred finding names its
owner, the open task that takes it up, as the first token of its text:
`minor deferred flows-0a0b0c rename the helper`. File that follow-up (or pick an
open task that covers it) before the gate, from the main checkout or the task
worktree: `flow-state check` reads the owner in both. It refuses a deferred
finding with no owner id, or one whose owner is closed in either checkout or
found in neither (done, dropped, moved or not found; for a moved owner, name
the id it moved to). The reviewer label says what
kind of reviewer was used and nothing more; add `session:<harness:id>` when the
reviewer ran in its own session (a Codex thread, a cross-harness review). A
Claude Code subagent shares your session id, so it gets the label only. A bare
harness (`codex`) means the reviewer's model could not be verified; never guess
one. `none` means no independent review happened; the skill does not close on it.

## Planned parent and children

The parent reaches `planned`; its children are filed there with `--parent`,
`--step`, `--complexity`, `--process` and a body that is their scope brief,
plus `gate: scoped — step of <parent> plan`. Each direct child runs
`implementing → verified → closed` in the parent's worktree. The parent is
`implementing` from the first child that starts until its own integration
verification (whole branch, full suite, one fresh review of the combined
diff), which needs every child closed. A child whose invalidation changes the
plan writes `gate: scoped — invalidated` on the parent too. A child's
implementer may commit before its review, as subagent-driven development does;
the child's closing commit then carries its `tasks/` changes and whatever is
still uncommitted (see Closing sequence).

Any brief that hands work to an implementer (a child's scope brief, a subagent
dispatch) carries the contract the piece must satisfy, or its path, and a
one-line why for each detail that looks removable: an implementer who does not
know why a detail exists simplifies it away.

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

## Closing sequence

`<f>` is `~/.agents/bin/flow-state fingerprint` at the moment verification ran. It hashes
the working tree, uncommitted edits included, minus `tasks/`, `docs/specs/`,
`docs/plans/` (in a linked or detached checkout, minus nothing: those paths are the code's own); a
dirty submodule makes it refuse until clean.

1. Verify; any fix moves `<f>`, so re-run until the checks pass on the tree you will land.
2. `n="gate: verified tree:<f> — checks: …; review: …; reviewer: …"` (the shape above), then `~/.agents/bin/flow-state check "$n" && tasks note <id> "$n" --stamp && ~/.agents/bin/flow-state <id>`; the last must print `verified (findings: …)`, not `inconsistent`, and exits 3 on `inconsistent`, so the chain stops there; a changed tree prints `implementing (… covered content changed)` and exits 0, which step 4 catches
3. `tasks note <id> "retro: …"`
4. Stage what will land; require `fingerprint --index` = `fingerprint` = `<f>` (both via `~/.agents/bin/flow-state`). A half-staged file fails here — fix it before anything is closed.
5. `tasks done <id> "…"`; stage the `tasks/` change (linked: `<prefix>/tasks/` in the overlay; detached: nothing, `tasks done` commits in the records repository).
6. One commit: code and every `tasks/` change from 2–5 (linked: the code commit, then the overlay commit; detached: the code commit alone, taken before step 5's `tasks done`).
7. `~/.agents/bin/flow-state fingerprint --head` must equal `<f>`.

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

The reference machine is `docs/flow-machine.md` in the `flows` checkout.
