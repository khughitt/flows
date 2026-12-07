# Gate notes: the grammar

Type: data model; document types 1. Gate and outcome note text is currently
unversioned. This is the parser contract used by the [flow machine](../docs/flow-machine.md)
and [gate tools](../docs/runbooks/typed-gate-live.md); the JSONL corpus supplies
shared positive and negative examples.

A gate note is a task note whose text, after stripping surrounding whitespace,
begins with `gate:`. `bin/flow-state` is the reference parser
(`parse_note`); `flow/gate-notes.jsonl` is the corpus every parser of
these notes is tested against. State derivation belongs to the
[current machine reference](../docs/flow-machine.md#state-derivation).

## Kinds

`parse_note(text)` returns one of three kinds.

- `not-a-gate`: the stripped text does not begin with `gate:`. Prose that
  mentions "gate:" later in the sentence, and every `retro:` note, are this.
  A retro is `retro:` followed by text; the derivation reads it by position
  (after the verified gate), never by content.
- `gate`: `gate:` followed by optional whitespace, a run of letters that is
  one of `scoped`, `designed`, `planned`, `implementing`, `verified`, then
  optional detail. The detail is the remainder, stripped; a leading em dash
  is part of the detail, and `scoped—adopted` is `scoped` with detail
  `—adopted`.
- `malformed`: the stripped text begins with `gate:` and the rest is not a
  gate. The reasons are listed below. A malformed note is a failed attempt at
  the state it names: the derivation cancels the gates at the tail of the
  history that name that state, stops at a back edge, and forgets the attempt
  once a later well-formed gate supersedes it (the machine's state derivation).

Notes are append-only, so a malformed note stays in the record once written.
`flow-state check "<note>"` runs `parse_note` on a note before it is written:
`gate <state>` (exit 0), `malformed: <why>` (exit 3), or `not a gate` (exit 4); also
`outcome <shape>` (exit 0) for a well-formed outcome note and `malformed: outcome <shape>:
does not match its shape` (exit 3) for a text that begins with a shape's head and does
not match it; the heads are `review: `, `concerns: `, `gate comment (`,
`changes requested (`, `declined (` and `stale answer (`. It
also refuses, as malformed, a `verified` gate without a `tree:` token or a
verdict, and a deferred finding that names no open owner (below), all of which
the derivation still accepts in old records.

An ordinary implementing note starts its detail with the worktree path
(`gate: implementing <worktree>`). Deferred review reads the first token as
that path. The pre-write check refuses empty detail or a leading em dash or
hyphen (exit 3). A reopen back edge can start with its dash and `reopened:`
marker. Historical implementing notes with empty or dashed detail still parse
as gates.

For a proposed gate, use `flow-state check <id> "<note>"`. It applies the same
note checks and then projects the transition on the task and its children. Exit
0 prints the predicted state, exit 3 names a record refusal, and exit 1 reports
a failed read. Outcome and plan base checks keep the one-argument behavior.
[The machine reference](../docs/flow-machine.md#checking-a-proposed-gate)
describes the predecessor rules and snapshot limits.

## Back edges

A back edge is a gate whose detail leads with a marker matching its state:
`gate: scoped — invalidated: <why>` or `gate: implementing — reopened: <why>`
(the dash may be an em dash or one or more hyphens). The words elsewhere in a
detail, including inside finding text, mark nothing. The derivation's
cancellation for a malformed note stops at a back edge. Record-aware checks
require a nonblank reason and refuse a mismatched marker.

## Tree

The first `tree:` token in the detail, wherever it appears, names the covered
tree; its value is the run of letters and digits after the colon. A token
starts at a word boundary, so `worktree:` is not one. A `verified` gate
without one is still a gate: the derivation reports it as
`verified gate without tree:<hash>`. A first token whose value is not exactly
40 lowercase hex characters makes the note malformed; later tokens (a reopen
note names two trees) are free text.

## The verified verdict

When a `verified` detail contains `review:`, the detail after the tree token
and an optional leading dash is a list of fields separated by `;`, each
`name: value` with a non-empty value, every name exactly once, in any order,
no other names:

    checks: <free text without ";">
    review: none | deferred to <task-id> | <finding>, <finding>, ...
    reviewer: <label> [session:<qualified id>]

    finding := (important | minor) (addressed | deferred) <text>
    text    := one or more characters, none of them "," or ";"
    label   := human | none | <harness> | <harness>/<model>    any label may carry a session
    session := <harness>:<native id>   harness is [a-z][a-z0-9-]*, the id is non-empty and has no whitespace

A bare `<harness>` label means the reviewer's model could not be verified; the
label records the harness alone rather than a guessed model. Labels are checked
for shape only: any lowercase word passes as a harness, and no list of harnesses
is consulted.

Whitespace separates a finding's three parts: `important addressedness …` has
no disposition and is malformed, and `important addressed` alone has empty
text.

A deferred finding names the open task that takes it up as the first token of
its text (whitespace ends the token), so a deferral never outlives its record
unowned:

    minor deferred <task-id> <text>      task-id := <prefix>-<6 lowercase hex>

The derivation reads the owner as part of the text and accepts a deferred
finding without one, so old notes stay well-formed. `flow-state check` is
stricter: it refuses a deferred finding whose first token is not a full task id
(`deferred finding without owner`), or that has no text after the id (`empty
finding text`), before reading any task; then it reads each named owner once,
in order, through `FLOW_STATE_TASKS`, and refuses the first that is not open.
Each owner is read with `tasks show` in the current checkout and again in the
registered checkout `tasks root <id>` names, since an in-tree project's task
worktree holds its own copy of the records: that copy lacks a task filed on the
main checkout after the branch was cut, and can keep an open copy of one closed
there since. An owner is open when every copy found has status idea, todo,
blocked, doing or shelved; otherwise the refusal names the first other status
(`deferred finding owner not open: <id> <status>`). An owner neither read finds,
by `task_not_found` or `unresolvable_id`, reads `<id> not found (<tasks'
detail>)`, which also covers a project absent on this host; when the registered
checkout was read too, the detail adds `, and no task in its registered checkout
<root>`. Any other failure to read an owner, `tasks root` included, is an
operational error: exit 1 with the reason on stderr, never a pass.
The corpus's `check` for a note with an owner assumes that owner is open: its
tests serve every corpus owner as `todo`.

### A deferred review

`review: deferred to <task-id>` is written by a planned step child that takes the
planned-child route (`flow-gate verdict note <id> --checks <text> --defer-review`, in
the [flow machine](../docs/flow-machine.md#state-derivation)): the child closes on its
own checks and covered tree, and its planned parent's whole-branch review covers it.
No review exists when the note is written, and none is claimed: the value is never a
review round, and it is distinct from `none`, which is a review with no findings. A
`review:` value that begins with `deferred` and `to` is a deferral: after the field's
surrounding whitespace is stripped it is exactly `deferred to <task-id>`, single spaces,
one full task id (`deferred review target not a task id` otherwise), and its reviewer
field is exactly `none`, without a session (`deferred review names a reviewer`
otherwise). obs's m7 reads a deferral by the same rules and counts any other form as
unparsed:

    gate: verified tree:<f> — checks: <text>; review: deferred to <parent-id>; reviewer: none

`parse_note` returns the target as the verdict's `deferred_to`. The one-argument
`flow-state check "<note>"` validates the deferral's syntax. With a task ID,
`flow-state check <id> "<note>"` also derives the proposed gate and requires the
target to be the task's own parent.

A `verified` detail without `review:` is free text and carries no verdict.

## The plan base record

When the parent creates its plan worktree it records the fork commit and the
local branch that will receive the plan:

    plan base: <40 lowercase hex> refs/heads/<branch>

`flow-state check` validates the commit and full branch-ref syntax. The
historical commit-only record still parses. Deferral requires the latest
record to include a base branch distinct from the plan branch. The writer
checks the fork against both tips and compares changes from their unique merge
base. A missing ref, ambiguous base or unrelated history requires the child's
ordinary review.

## The designed and planned binding

A `designed` or `planned` detail that contains `revision:` anywhere is typed, as a
`verified` detail that contains `review:` is a verdict. Its first whitespace-delimited
token is the artifact reference; a first token that is a run of dashes or contains `:`
(a field, with or without a space after the colon) is `missing artifact reference`. The
rest, after an optional leading dash, is a list of fields separated by `;`, each
`name: value`, every name exactly once, no other names:

    revision: <40 lowercase hex>          the artifact's git blob hash
    message: <lowercase UUID>             the relay question that decided the gate
    surface: phone | desktop | cli | terminal
    round: <spec|plan> <n>                the review round the note reserved; spec for designed, plan for planned

A detail without `revision:` is free text, as before. The typed form carries no
decision field: a gate note is written only for an accepted gate. `parse_note` returns
it as `binding`; `flow-state <id>` reports `designed (message:<uuid>, <surface>)`.

## Malformed reasons

| Reason | Example |
| --- | --- |
| `unknown state <word>` | `gate: reviewed by someone`; `gate:` alone is `unknown state <none>` |
| `tree hash not 40 hex` | `gate: verified tree:abc` |
| `missing field <name>` | a verdict without `reviewer:`, or with `checks: ;` |
| `unknown field <name>` | `checks: a; b; review: none; reviewer: human`; a trailing `;` is `unknown field <none>` |
| `duplicate field <name>` | two `review:` fields |
| `finding without severity and disposition: <text>` | `review: minor addressed handle retries, timeouts` |
| `empty finding text` | `review: minor addressed ` |
| `important finding deferred` | `review: important deferred rename` |
| `deferred finding without owner` (check only) | `review: minor deferred rename helper` |
| `deferred finding owner not open: <id> <status>` (check only; `<id> not found (<detail>)` when tasks cannot find it) | `review: minor deferred fl-0a0b0c rename helper` when fl-0a0b0c is done |
| `reviewer field` | `reviewer: codex/gpt-5.6 extra words` |
| `deferred review target not a task id` | `review: deferred to the parent` |
| `deferred review names a reviewer` | `review: deferred to fl-0a0b0c; reviewer: codex/gpt-5.6` |
| `plan base: expected fork commit and optional refs/heads/ branch` (check only) | `plan base: main` |
| `session id` | `session:garbage`, `session:codex:` |
| `missing artifact reference` | `gate: designed — revision: …`; `gate: designed revision:…` |
| `revision not 40 hex` | `revision: abc` |
| `message not a uuid` | `message: nope` |
| `surface unknown` | `surface: fax` |
| `round not <kind> <n>` | `round: three` |
| `round kind does not match the state` | `gate: designed … round: plan 1` |

## Outcome notes

Other note shapes are not gates (`not-a-gate`, corpus cases above): obs's
outcome measures read them. Their text contract is listed here; the
[outcome guide](../docs/outcomes.md) explains downstream evaluation.
The `verified` gate's `review:` field is a disposition record and never a round.

    review: <spec|plan|impl> round <n> — verdict: <revise|accept>; findings: <label> <count>, … | none; reviewer: <stamp | harness | human | none>
    concerns: <task-id> <defect|change|extension> — <one line>
    gate comment (message: <uuid>, surface: <surface>): <reason>
    changes requested (message: <uuid>, surface: <surface>, round: <spec|plan> <n>): <reason>
    declined (message: <uuid>, surface: <surface>)
    stale answer (message: <uuid>, surface: <surface>): answered revision <40 hex>, artifact now <40 hex>

A review round's reviewer label follows relay's stamp grammar,
`<harness>/<model>[@<effort>]`, where the model is printable with no space or `@` and the
effort is lowercase letters, digits and `-`; the older `<harness>/<model>` labels stay valid.
`review record` writes these notes from a typed record. The verified gate's `reviewer:`
label above keeps its own grammar, without effort.

The four shapes with a message id are written by `flow-gate take` under the
[gate exchange](../docs/flow-machine.md#gate-question-record-and-exchange); `OUTCOME_SHAPES` in
`bin/flow-state` is the one definition of all six, and the corpus's `check` key is what
`flow-state check` answers for each line.
