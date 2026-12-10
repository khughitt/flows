One task, a few states, a gate on every transition. Inside a state you choose
the method; at a gate you produce the artifact, run the check, get the judge's
verdict, and write the record. Write the manual `scoped` and `implementing`
gate notes with these forms:

    gate: scoped — <evidence>
    gate: implementing <worktree>
    gate: implementing — reopened: <why>

Start ordinary implementing detail with the worktree path. The dashed
`reopened:` form is the back edge after a failed close. Set the note and run
the check and write in one shell call:

    n="gate: implementing <worktree>"
    ~/.agents/bin/flow-state check <id> "$n" && tasks note <id> "$n" --stamp

`check` prints the predicted state or the refusal. Keep `` ` ``, `$` and `"` out
of gate text.
`flow-gate take` writes `designed` and `planned`; `flow-gate verdict note`
writes `verified`. `~/.agents/bin/flow-state <id>` tells you where a task is;
`~/.agents/bin/flow-state fingerprint` names the content you verified. Call
them by that path (`bin/flow-state` in `flows`): nothing puts them on PATH.

### Rules

1. **Find the state first.** At pickup, before a worktree or spec, run
   `flow-state <id>`. For `outside` or `captured`, follow **captured** below.
   Flow runs on tasks that change a code checkout. Record-only, research,
   operational-run and closeout tasks stay outside it.
2. **Work freely inside a state.** How you produce its artifact is yours.
3. **Advance only through the gate.** Artifact, check, judge, record, in that
   order; never the record without the gate, never onward without the record.
4. **Take back edges out loud.** When an earlier gate no longer holds, say so.
   For invalidated scope, follow the back edge to **scoped** under
   **implementing**. A changed fingerprint or failed close has its own back edge.
5. **Park before you stop.** A turn never ends with the task open and work
   owed unless `tasks park <id> "<next step>"` names who acts next; only
   `closed` needs no park. A step you own (the review, a rerun, an undispatched
   child) is your next step, not the human's. The global instructions hold the
   rest: park and turn-end reports (Decisions, Common decisions), background
   work and `host-load` (Processes), repointed host pointers (Git), retained
   items (supported-workflow.md, Retained items and plan workspaces).
6. **Retro before done.** `tasks note <id> "retro: [<step>] …"`, `<step>` the
   state the lesson belongs to (`scoped` … `verified`): which pattern
   helped or hurt and its observable effect. A tooling lesson is also
   feedback (global Feedback); put its id in the retro. Reviews of a spec,
   plan or implementation are `review:` rounds, follow-ups to closed work
   carry `concerns:` (global Task notes); the `verified` gate's `review:`
   field records dispositions, not a round.

### States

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

For note grammar, read `flow/gate-notes.md` from the resolved
`tasks resolve flows --json` root.

### Stage

Use `tasks where <path>` at scoping (global Decisions, Project maturity).
Experimental and pre-release take early rules. Supported work and trial units
through `read_on` (`~/.agents/bin/trial-arm protect <id>`) take supported rules.
Every stage keeps states, checked gate notes, typed human gates, the
fingerprint and closing sequence, the retro, one fresh review at `verified`.
Tests follow the `.tt.toml` at the invoking checkout's Git top level (global
Tests), not the stage; RED → GREEN is mandatory for every correction. Hygiene
is the project's declared route, not a hard-coded `just check`.

### Where the record lives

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
