# The task flow

Type: protocol, data model; document types 1. This describes task-state derivation,
the currently unversioned gate exchange, flow format 3, and gate-question, review-record, review-decisions and step-record schema 1, and stochastic-receipt schema 2 (schema-1 receipts still validate). Gate-note
text is currently unversioned; its [grammar](../flow/gate-notes.md) is separate.

See [gate operation](runbooks/typed-gate-live.md), [outcomes](outcomes.md) and
[trials](trials.md) for operating and evaluating the flow.

## Participants and paths

The agent produces an artifact and runs its check; a human judges design/plan
gates and an independent reviewer judges implementation. Tasks stores append-only
notes. Relay transports typed human questions and answers. `bin/flow-state`
derives state from the task, its children, notes and optionally the covered tree.

The installed flow skill defines the manual procedure. The shipped graph and
typed gate tools also support explicit use; their availability does not activate
a typed global procedure or establish phone qualification.

| State | Meaning | Allowed tracker status |
| --- | --- | --- |
| captured | Unscoped idea | idea |
| scoped | Outcome, approach, verification and process chosen | todo, blocked, doing |
| designed | Human-reviewed design, spec link present | todo, blocked, doing |
| planned | Human-reviewed plan and scoped step children | todo, blocked, doing |
| implementing | Direct work started, or a planned child left scoped | leaf doing; parent todo, blocked, doing |
| verified | Review/checks name the still-current covered tree | leaf doing; parent todo, blocked, doing |
| closed | Done after verification and a later retro note | done |

`outside` is a result for an untouched non-idea record, or a dropped/shelved
record, not a gate. Doing before implementation denotes a claim. Parking changes
ownership/wait state, not the flow state. Blocked counts as todo in derivation.

Direct: captured → scoped → implementing → verified → closed.
Planned: captured → scoped → designed → planned → implementing → verified → closed.
The [generated graph](../flow/graph.md) shows judges, evidence and back edges.

## State derivation

Read notes in record order, never timestamp order. A valid gate appends to the
effective history and supersedes earlier malformed attempts. A malformed gate
naming a known state cancels trailing gates for that state until a recorded back
edge; an unknown state cancels nothing. Unsuperseded malformed attempts remain
diagnostics. An all-malformed history is inconsistent, not an untouched record.

A scoped leaf needs process; designed needs a spec link. A planned leaf without
step children is inconsistent: when an approved plan settles that leaf's outcome,
approach and verification, it is direct (`tasks edit <id> --process direct`, with a
note citing the plan revision); when the user chose `planned` for that task, a
flow-off override is the user's call. An implementing leaf must be doing. Verification
needs a tree token; old notes lacking a verdict can still derive with `no verdict`,
but the new-write check rejects them. A done record must end with verification
and a `retro:` note later in note order. Never backfill adoption onto closed work.

A planned parent needs a plan link and gated non-dropped children. It becomes
implementing when a non-dropped child's effective history has passed scoped; `bin/flow-state <id> --json`
reports that for the task itself as `passed_scoped`. Its own implementing gate
is valid only as an explicit reopen. Parent verification needs every child closed
consistently; dropped children are allowed, shelved/ungated/open children are not.
The parent's own retro and done checks still apply. While the effective state
is planned, the typed message and surface accompany missing-link and ungated-child
diagnostics. All-dropped steps leave the parent planned and ready for its own
integration verification.

### Checking a proposed gate

Run `flow-state check <id> "<note>"` before appending a manual gate. It reads the
task and its immediate children, checks the proposed transition against the last
effective gate, and derives the result with the proposal added in memory. It
prints the predicted state on success, or the task and reason on a policy
refusal (exit 3). A failed task or child read is an error. The one-argument
form checks the note and any required deferred owners without predicting a
transition.

Scope with a process and no prior effective gate, or invalidate with a reason
after design, plan, implementation or verification. Design follows scope and
requires a spec link. Plan follows design and requires a plan link and filed
steps. A done child without effective gate history blocks a planned parent's
scope, design and plan writes. Finish that parent outside flow. A planned gate
can predict implementing when a non-dropped child has started.

A doing direct leaf starts from scoped. Reopening requires prior verification
and a reason, plus consistent child closure for a planned parent. Verify a
direct leaf from implementing or verified. Verify a planned parent from planned,
implementing or verified, with a plan gate in the current approval sequence and
consistent closure of its non-dropped children. Verification after a covered-tree
change can therefore follow a prior verified note directly.

The prediction covers the snapshot read by the command. Worktree fingerprints,
typed approval evidence and write-time guards belong to their existing writers.

A verified gate whose verdict is `review: deferred to <id>` (the planned-child route
below) is consistent only when `<id>` is the task's own parent; it is never a review,
and `flow-state` reports it as `review deferred to <id>`, not as findings. A planned
parent's own verified gate cannot defer: it closes on its typed whole-branch review,
whose tree the writer requires to equal the current fingerprint.

The planned-child route serves experimental and pre-release work. A step child closes
`implementing -> verified` on its own checks and covered tree with
`flow-gate verdict note <id> --checks <text> --defer-review`, and its parent's
whole-branch review of the final tree covers it. The writer refuses unless all of these
hold:

1. the task is `doing`, has `--step`, and its parent's last effective gate is `planned`;
2. the task has no review of its own: no impl round anywhere in its history and no
   verified gate other than a deferral (a reviewed child keeps the normal route, also
   after a reopen);
3. the parent keeps exactly one same-project worktree on this host (`tasks retained
   state`), the child's latest implementing gate names it, and the writer runs there;
4. the parent's latest [plan base record](../flow/gate-notes.md#the-plan-base-record)
   names the fork commit and a distinct local integration branch, with the fork
   reachable from both tips and one merge base;
5. changes between that merge base and the working tree, including untracked
   files, resolve to registered experimental or pre-release projects. Changed
   gitlinks and removed project boundaries refuse the route;
6. `trial-arm protect` does not protect the task.

Publication compares the parent revision used for the eligibility checks under
the same mutation lock as the child append. A changed parent requires fresh
evaluation.

The note is
`gate: verified tree:<f> — checks: <text>; review: deferred to <parent-id>; reviewer: none`.
A retry whose note is identical to the last gate writes nothing and exits 0; another
note at the same tree is refused; after more work a new deferral binds the new tree.
Every verified gate, ordinary or deferred, is appended guarded by the task and
direct-child revisions `flow-state --write-inputs` evaluated, and a parent whose direct
child is not closed consistently is refused before anything is written.

Back edges are scoped/invalidated and implementing/reopened notes as defined in
the grammar. A changed covered tree derives verified work back to implementing
without writing a note. This does not repair inconsistent historical records.

## Covered tree and closure

`bin/flow-state fingerprint` hashes a temporary Git index containing tracked and
untracked nonignored working files. `--index` hashes staged content; `--head` hashes
HEAD. The printed value is a full 40-character lowercase Git tree id, not a commit.
Dirty submodules stop worktree/index fingerprinting. The real index is not staged.

`tasks where <checkout>` determines exclusions: in-tree or unregistered checkouts
exclude `tasks/`, `docs/specs/`, `docs/plans/`; detached/linked code excludes nothing.
A failed/malformed location query stops fingerprinting. Thus public references in
a detached code checkout are covered content, even under those directory names.

After checks and review, write a checked verified gate against fingerprint f,
then a retro. Require working/index fingerprints to equal f before closing; commit
and verify HEAD equals f. In detached records, commit code before `tasks done`,
whose record commit lives separately. A landing tree that differs from f requires reopening and renewed verification.
A signing/environment failure can be retried while covered content still matches. The skill supplies the operational sequence.

## Graph record

The [task manifest](../skills/flow/flow.json) describes the states and transitions
under the [task profile](flow-format.md#the-task-profile). Each node has its own
fragment and [step record](../flow/schemas/step-record.schema.json). Forward and back
edges share one ordered collection. The rendered [flow skill](../skills/flow/SKILL.md)
starts with the shared rules and shows the exits at each state, including the
direct and planned paths and the planned child's deferred-review route. Follow its
fragment references when preparing the corresponding gate.

`bin/flow-graph check` checks the task directory, its rendered entry and step
records. It compares the manifest with flow-state's states, gate order and
note grammar. The direct and planned chains, human gates, implementation review,
deferred-review obligation and derived transitions are checked together.
`bin/flow-graph render` prints the diagram in [flow/graph.md](../flow/graph.md).

`bin/flow-graph refresh-steps` updates active revisions under `skills/flow/steps/`.
It requires a git work tree: when a record's last revision is not committed at `HEAD`
and nothing in the record cites it, refresh replaces it (or drops it if reverted to the
previous revision) instead of appending an intermediate revision; otherwise it appends.
Each new revision identifies the node fragment, contract and flow inputs.
After editing the manifest or prose, refresh the records and regenerate the entry
with `bin/flow-graph skill --flow skills/flow`.

`bin/flow-graph run-probe` executes a bounded `sha256_ranking_v1` Python AST guard-mutation
probe and writes a receipt outside the covered tree. Its disposable copy is a plain
directory copy of the working tree, not a Git checkout: it omits `.git`, `.worktrees`
and Python caches but keeps untracked files, an in-tree virtualenv included. A test
command or fixture that needs a Git checkout (a project front door that finds its
project from the working directory, `git rev-parse`) fails there; the flow skill's
implementing node gives the route that launches such a command from the worktree
against the copy. run-probe selects Python guards from regular-file
blobs in the covered tree, comparing paths and lines with the covered portion of
the base. Before mutation the disposable copy must match the receipt's tree,
and the target must be a regular file confined to that copy. Git objects that
the comparison creates stay in temporary storage, including objects from
submodule comparisons. Discovery, enumeration, fingerprinting, selection, sandbox preparation and
the baseline, canary and candidate checks share one wall-time budget (60 seconds
by default). After a passing baseline, one canary run per distinct file of the
selected candidates makes that file's copy raise as its first statement (after
any shebang, encoding line and leading comments) and runs the check. A canary
that exits 0 (`not_loaded`) shows the check passed without the copy's failure:
an editable install's `.pth` or a `PYTHONPATH` entry resolves the module outside
it, the check does not cover the file, or it catches the load failure and exits 0.
That file's candidates then do not run and record `infra_error`
naming the file and those causes, never `survived_behavior_change`; a canary
timeout records its candidates as `timeout`. The receipt's `canaries` array
records each run's file, `result` (`loaded`, `not_loaded`, `timeout`,
`infra_error`), exit code and elapsed seconds; `loaded` needs a nonzero exit and
`not_loaded` exit 0. Choose the narrowest command
covering the selected files and time one run. Estimate (k + files + 1) times
that run, files being the distinct files of the selected candidates, plus
headroom for setup and variation.
If the estimate exceeds the default, set `--timeout-s` to cover it.
Record the value in the gate's `--checks`. The receipt stores it
as `budget.max_seconds`. A timeout before a verified selection
records the phase in `preparation_timeout`. The receipt identifies the requested
tree, sets the pool, selection and effective sample size to null, and records
zero executed cases. An empty scan qualifies as `not-applicable` only after
fingerprint verification. After selection, a timeout retains the actual pool
and marks affected and remaining cases as timed out. Both kinds of timeout
require an explicit disposition and independent review before verification. The repository
root is the directory run-probe is invoked from; `--cwd DIR` runs the baseline and every
candidate from that directory of the disposable copy and records it, normalized, as
`environment.cwd`. A `DIR` that is empty or absolute, resolves outside the root, is not a
directory or lies inside a directory the copy omits (`.git`, `.worktrees`, caches) is refused
before anything runs. `bin/flow-graph check-receipt <path>`
validates a [stochastic-receipt.schema.json](../flow/schemas/stochastic-receipt.schema.json)
probe receipt (`sha256_ranking_v1` selection, `pool_sha256`, and outcome dispositions).
In a schema-2 receipt every mutant verdict (killed, passed, survived, equivalent or
invalid) needs a `loaded` canary for its file, and each canary names one distinct
file of a chosen candidate. Schema-1 receipts, written before canaries, carry no
`canaries` field and validate under the earlier rules.
`bin/flow-graph record-retro --entry <file|-> --helped|--hurt --assessor <label>` records one
`bin/retros --json` entry (one item of its `retros` array) on the sidecar of the step its
`retro: [<step>]` tag names; `--step` attributes an untagged retro. Both cite the retro note
as an excerpt source. `--session <harness>:<id>` (repeatable) with `--observed <text>` adds
the cross-checked transcript as a session source, and `--observed` becomes the case's
observations or the incident's rationale. `--helped` appends an `effectiveness` assessment
with `result.mode: "observation"`, limited as a self-report when no session was given;
`--hurt` appends an incident and requires a session, since incidents carry no limitations.
By default it writes to the task flow. Use `--flow <dir>` to select another
flow with step records. Supply the run's observed host revision or both stamp digests
when available. Without that evidence the subject leaves its revision unknown.
See [step records and assessments](flow-format.md#step-records-and-assessments).
It refuses, writing nothing, a malformed entry, a session key without its harness, an
untagged retro without `--step`, a step the tag and `--step` disagree on or the graph lacks,
a retro already recorded on any step, a source id already on the sidecar with another
locator, and a sidecar that fails check before or after the append. One curator records at a time. Concurrent runs on one sidecar can lose a record.

### Prospective discussion flow

[flow/discuss/](../flow/discuss/flow.json) describes science's draft-first discussion as
a second, inactive example. It is a flow directory in core format 3 under the
`discussion` profile: a manifest, one prose fragment for the flow
and one per node, a rendered `SKILL.md` and step records in `flow/discuss/steps/<id>.json`.
The [flow format](flow-format.md) defines the directory, its check and its rendering.
Nodes run `request`, `focus`, `agent`, `participant`, `synthesis`; `refused` and `stopped`
are the other terminals. Nothing installs the directory.

`bin/flow-graph check --flow flow/discuss` checks it, and `just check` runs that. The
commands without `--flow` (`check`, `render`, `refresh-steps`, `record-retro`) default to the task flow in `skills/flow/`. `tests/test_discuss_graph.py` holds the
example to the check, including each rule the `discussion` profile adds, and
`tests/test_discuss_replay.py` replays scripted traces from `tests/fixtures/discuss/`:
each event names the edge it claims to close, facts are projected from the observations
so far (simulated science command replies included), and the edge's `predicates` are
evaluated, rejecting at the first unmet requirement. The fact vocabulary is the
profile's, in `src/flows/flow_format/profiles/discussion.py`. The format's own tests are
in `tests/flow_format/`.


## Gate question record and exchange

[gate-question.schema.json](../flow/schemas/gate-question.schema.json) narrows relay's
question kind. Every listed property is required; nested objects also reject extras.

| Field | Meaning and allowed value |
| --- | --- |
| schema / kind | 1 / question |
| id / correlationId | Lowercase UUIDs; ask emits the same generated id in both |
| from | {kind: agent, agentId: nonempty string} |
| to | {kind: user} |
| createdAt | Nonnegative integer milliseconds |
| context | project: string or null; taskId: full prefix-six-hex id; cwd: string or null |
| body.class / expiresAt | artifact-review / nonnegative integer milliseconds |
| body.native / supersedes | null / null |
| body.artifact | ref: nonempty whitespace-free path token; revision: 40 lowercase hex Git blob id |
| body.items | Exactly decision then reason, with fields below |
| item common fields | id, header, prompt, type, options, recommended, allowOther, maxLength |
| decision item | id decision; header designed or planned; type single; nonempty prompt ≤1000 characters |
| decision.options | Exactly accept then request-changes; each has id, label and description strings |
| decision remaining fields | recommended null; allowOther false; maxLength null |
| reason item | id/header reason; type text; nonempty prompt ≤1000; options []; recommended null; allowOther false; maxLength 500 |

1. Ask from the gated task's checkout. The offered file must match the governing
   spec or plan in the Tasks document inventory. A relative path is resolved
   against the checkout and an absolute path can name an off-tree records file.
   Ask binds the blob and projects an accepted bundle on the current task and
   child snapshot before posting. A policy refusal exits 3. With `--dry-run`,
   success prints the canonical task ID, gate, blob and predicted state without
   contacting Relay or reserving a round. Normal success posts a detached
   question and prints its ID and checkout. Keep the file accessible through
   take. Runtime agent identities support claude-code, codex and opencode.
2. Human chooses accept/request-changes and may supply a reason. Relay's answer
   carries body.surface, outcome, artifactRevision and values. A decision uses
   values.decision.optionIds; values.reason must be a text item even when empty.
   Decline is handled separately. The tool collapses reason whitespace to one line.
3. Take first recovers any already-recorded bundle keyed by this question id.
   Otherwise it requires the same task and canonical checkout recorded in context;
   symlink/subdirectory spellings of that checkout are allowed. It compares current
   artifact bytes with the answer revision before creating the bundle.
4. Validate every derived note before writing any. Accepted bundles record the
   typed gate, human accept review round, and optional comment. Request-changes
   records a revise round and reason, never a gate. Stale and declined record
   their own outcomes. A reason never grants authority by itself.
5. An accepted or changes-requested bundle reserves its round the way a reviewer
   does: one `tasks attach` publishes `round-<kind>-<n>.json` (writer `flow-gate`
   with the question id; artifact the canonical repository, the path from the
   file's own Git root, and its blob) together with the bundle's notes. A
   collision re-reads the question's keyed notes and markers: the winner may be
   this same question, and take finishes with its result; otherwise the round
   goes to the next free number, at most three times. Stale and declined notes are
   written as before.
6. Write notes before consuming the relay entry. A rerun after a publication
   that tasks recorded completes and consumes; after one it did not record, take
   publishes afresh. A pre-cutover bundle written note by note is still completed
   from its keyed notes without repeating the gate. A pruned entry can lose a
   comment and produces an explicit diagnostic. A temporarily unavailable
   required comment stops recovery instead of silently discarding it.

Rounds advance beyond both written reviews and reserved gate/change rounds.
The [bundle corpus](../flow/gate-messages.jsonl) covers complete/partial bundles.
Use the [runbook](runbooks/typed-gate-live.md) to verify both the note and receipt.

## Review records and decisions

A reviewer records its own review with `bin/review record <task> <file>`, a typed
document in the submitted shape of
[review-record.schema.json](../flow/schemas/review-record.schema.json); dispositions,
decisions and adoptions are separate documents published with `bin/review decide <task>
<kind> <n> <file>` in the shape of
[review-decisions.schema.json](../flow/schemas/review-decisions.schema.json). Both
schemas reject unknown properties and fields the tool adds. A review is addressed by
`<task> <kind> <n>`.

| Record part | Meaning |
| --- | --- |
| artifact | spec or plan: path and sha256, with optional `repo` (the project directory: `records`, the default, or a code checkout) and `commit`; `path` is absolute or relative to the selected repository's Git root, not the project directory (`<prefix>/docs/...` in a shared `records` repository); impl: the flow-state fingerprint `tree` |
| basis | what the review rests on besides the artifact, such as a plan's approved spec: label, repo, full commit and optional path, stored as given and not checked |
| verdict / summary | accept or revise; the reviewer's headline paragraph |
| findings | stable ids, severity critical, important or minor, kind defect or decision; a decision names its decider (user or author), question, options and the reviewer's recommendation with its reason |
| prior / prior_scope | earlier-round findings rechecked, as `<round>/<id>`, with status and method (executed, read or not-checked) |
| consequences / limits | what approval adopts; what the reviewer did not run or read |
| reviewer_claim / regime | what the reviewer says of itself (never projected); stages, process and rubric for the companion note |
| tool fields | the bound `repository` (`<prefix>:records` or `<prefix>:code`) and Git `blob`, `round`, `input_sha256`, `recorded` (time, self or fallback, the observed recorder) and `reviewer` (credited harness, session, label, limit) |

A submitted second round of a plan, whose `consequences` and `limits` are lists and
whose path starts at the top of the records repository:

```json
{
  "schema": 1,
  "kind": "review-record",
  "task": "demo-a1b2c3",
  "artifact": {
    "kind": "plan",
    "ref": {
      "repo": "records",
      "commit": "1111111111111111111111111111111111111111",
      "path": "demo/docs/plans/example.md",
      "sha256": "2222222222222222222222222222222222222222222222222222222222222222"
    }
  },
  "basis": [
    {
      "label": "approved spec",
      "repo": "records",
      "commit": "3333333333333333333333333333333333333333",
      "path": "demo/docs/specs/example.md"
    }
  ],
  "verdict": "revise",
  "summary": "One step cannot be executed as written.",
  "findings": [
    {
      "id": "I2",
      "severity": "important",
      "kind": "defect",
      "title": "Task 3 tests a function no task writes",
      "location": ["Task 3, step 2"],
      "body": "The test imports parse, which no earlier step defines."
    }
  ],
  "prior": [
    {
      "ref": "1/I1",
      "status": "resolved",
      "method": "read",
      "note": "Task 1 now names the exact interface."
    }
  ],
  "consequences": ["Acceptance would adopt the five tasks as written."],
  "limits": ["No command in the plan was run."],
  "regime": {
    "stages": { "demo": "pre-release" },
    "process": "planned",
    "rubric": "early-1"
  }
}
```

`record` checks the document, observes the recorder (relay's verified Codex or agy
stamp, effort included; Claude Code by harness alone; `--fallback-for
<harness>:<session>` credits that reviewer's bare harness), and finds a retry before
anything live: a stored record with the same input digest and reviewer session is
this review, and its pointer is printed even after the draft or tree has changed.
An impl document saved inside the checkout's repository on a path Git does not ignore
is refused before the retry check, since saving it there moves the fingerprint it names;
`decide` refuses the same for a document with a tree revision.
A first admission binds the revision (exact bytes at a commit, or the live file in its
own repository; the current fingerprint for impl), refuses a changed submission for
the same revision and session, computes the round from every writer's reservations,
checks the `review:` note with `flow-state check` and the regime companion with obs's
grammar, and publishes `round-<kind>-<n>.json`, `review-<kind>-<n>.json` and
`review-<kind>-<n>.md` with those notes in one atomic `tasks attach`. It prints the
handoff ending in `files:review-<kind>-<n>.json sha256:<record sha256>`. A collision
retries from the retry check, at most three times.

A `decision` (a ruling on a decision finding) or an `adoption` (approval of an exact
file revision, with its scope) is settled by exactly one of `human` or `delegated`, and
may cite the tasks named decision behind it as `task_decision` (a lowercase UUIDv4).

| Settlement | Meaning |
| --- | --- |
| `human` | the user's own ruling: their words verbatim, a session or message, and the time |
| `delegated` | a settlement under a grant: `decider` reviewer or agent, `grant` (one line citing where the delegation was given; stored, never evaluated), the time, at least one of `session`, `message` or `round` (an adoption's accepting review round), and optional `words`, the delegate's own |

A finding's `decider` stays user or author: delegation is a fact about who settled it.
Who decided is never a claimed field; `recorded.recorder` says who wrote the set down.

`decide` finds a retry by input digest, then checks the attached record's SHA-256,
the finding ids, an owner only on a deferral, and a decision or `decided` only on a
decision finding. A delegated decision needs a user-decider finding with no human
decision in an earlier set or earlier in the document, and gives no `round`; a
reviewer's delegated adoption gives the `round` of an accepting review of the same
kind that bound the same repository, path and blob. Words that are exactly one of a
finding's option ids fix the event's choice to that id. A cited `task_decision` must be
a decision of the same task answered by the user, or by the delegate under the same
grant: a question reply or a suggestion accepted or declined for a decision, an
approval accepted for an adoption, whose pin names the adopted revision (by sha256
with the repository-relative path, or for a records file the path without its
`<prefix>/`; or by commit with the same path holding the adopted blob). Its answer is
the quote: the event's words and time are the resolution's text and time. It binds every
file revision as `record` does and every tree revision to the working fingerprint, and
publishes `review-<kind>-<n>-decisions-<k>.json` with `review decisions: <kind> round
<n> set <k> — <type> <count>, …; by: <label>` (delegated events counted apart, as
`delegated decision` and `delegated adoption`), a note obs does not count as a round.

`bin/review show <task> [--kind k] [--round n] [--json]` reads one model, shared with
the gate: each round's status (recorded, human gate, note only, pre-cutover gate or
verdict, or damage), the adoptions recorded against it (`adoptions`, findings or not),
each finding's events in note order, its authority kept apart from its latest outcome,
conflicts with the decision in force (the latest human one, otherwise the latest
delegated one), and later rounds' rechecks. The authority is the first that applies:
`human` (the latest human decision); `adopted` (a later human adoption of the exact
repository, path and blob a disposition names, through `decide` or a typed gate's
marker); `delegated` (the latest delegated decision); `delegated-adoption` (a later
delegated adoption of a disposition's revision, with the accepting round's verdict and
reviewer); else `proposed`, the author's, or none. Each decision event and decided
authority carries `choice_source`: `words` when the quoted words are the choice (an
option id or the whole answer), otherwise `recorder`, the recorder's reading. Quotes
print verbatim; a recorder's reading is marked as such; a delegated settlement names its
grant and "standing in for the user", never the user. A typed gate without a marker
shows "approval not linked: repository unknown". Publication is atomic on one host; publish a task's reviews and decisions
from one coordinating host at a time.

`flow-gate verdict note <id> --checks <text>` takes no files. Its active rounds are
the impl rounds after the last parsed `gate:` note (`FS.parse_note(text).kind ==
"gate"`) with a marker, record or old `verdict-<n>.json` attachment dated by its
`attached:` ledger note, or a `review: impl round <n>` note. Each must be a complete
typed record with its note: an old verdict round is finished with the pre-cutover
flow-gate, and a note-only round, a marker without a record and a record without a
note are refused. Each finding's latest disposition must be `addressed`, `decided` for a
decision finding of any severity (written as `addressed`; the choice stays in the review
record), or for a minor `deferred` to an open owner; a user-decider finding also needs the human's
decision, whose choice is the user's quoted words or the option they name exactly
(`choice_source` `words`), with any disposition choice equal to it. A delegated decision
and a recorder's reading of the user's words are refused, each with its own message. The latest round's tree must be the
current fingerprint. The note lists every active round's findings as
`<severity> <disposition> [<owner>] <n>/<id> <title>` (critical shown as important;
commas and semicolons in titles become spaces) and the latest round's reviewer label
without effort, plus its session; `flow-state check` judges it before it is written.
Old `verdict-<n>.json` attachments stay readable history and keep their round numbers.
With `--defer-review` it writes the planned-child route's gate instead, reading no
round and judged against the parent's `plan base:` record (see State derivation).

### Note-only review rounds

`flow-gate verdict note` requires every active impl round since the last gate note to
have a complete typed record: `round-impl-<n>.json`, `review-impl-<n>.json` and its
`review:` note. A `review: impl round <n>` note written by hand leaves round `<n>`
`note only`, and the gate refuses it. Running `review record` afterwards does not repair
it: the writer reserves round `<n+1>` and writes a second note, so round `<n>` stays
unresolved and the review counts twice.

To recover, keep the review and its findings on the task (the hand-written note, the
review text, and the findings acted on), then ask the user for a task-specific flow
override, recorded visibly on the task as `arm: <trial|flow-default> — override: <why>`.
Neither of these replaces the override:

- `gate: scoped — invalidated: <reason>` opens a new gate window, but on a planned task
  it also voids the design and plan approvals.
- A successful manual `flow-state check` of a hand-written `gate: verified` note checks
  only the transition and the note grammar. It does not establish that every finding's
  disposition was checked or that the review read the gated tree, which is what
  `verdict note` checks. No agent writes that note by hand to get past the refusal.

`review show` already reports a note-only spec, plan or impl round as `note only`, and
`verdict note --defer-review` refuses any child with impl review history, a note-only
round included. To prevent the state, reviewers record with `review record`, never by
writing a `review:` note by hand.

## Attended implementation review dispatch

The attended Band selector is off by default. The normal native reviewer and manual
handoff continue to use `review record`. For a designated impl review, the source
binds a durable occurrence to its gate, direct-child revisions and covered tree
before any participant starts.
`review dispatch open <task> <request.json>` returns the immutable slot and its key.
An identical request resumes that slot. A different input needs a settled predecessor
and a new occurrence. Opening a slot does not reserve a review-round number.

`review dispatch run <task> <request.json>` opens or resumes a Band slot. The request
pins the occurrence, selector, tree, base and diff SHA-256, invocation, required reads,
packet, role and rubric, flow and kind revisions, expected participant routes, and
attended authority. The source slot pins `band_namespace` from the operator's
host designation. If the request names a namespace, it must match the designation. The pinned authority covers the same source, invocation,
selection and zero-charge bounds. Band verifies the namespace and expected
resolved binding before admission. Band owns admission, launch evidence and the publication permit.
The controller checks its local Band journal, then calls the same review recorder with
`--dispatch-key` and the authenticated lead's session as `--fallback-for`. The reviewer
note credits the lead's bare harness. The controller is recorded separately. Only the
lead produces a review record. The optional specialist's evidence is bound by digest.

The recorder publishes a marker, typed record, report, applicable notes and
`dispatch-result-<slot>.json` in one Tasks attach. That receipt names the attempt,
permit, submitted bytes and enriched record pointer. Once the result exists, a
retry checks the pointer and recovers the exact publication even if the tree moved.
`review dispatch inspect <task> [--key <key>]` reads source state. With `--resume`,
it recovers any Band handoff, repeats an admitted publication, or acknowledges the
existing source result and checks drain. `review dispatch cancel <task> <key>` first
records the stop in Band. A stop before admission durably fences the key in the
original journal without creating an attempt. A stop before a permit fences the
output, while a permit already issued can settle only its recorded bytes. Ambiguous
effects keep the slot held. For native or manual work use
`review dispatch cancel <task> <key> --native-abort-proof <file>` with operator
evidence of the bound session never starting or draining. Flows records that
evidence and fences late keyed publication. The verified gate remains a separate evaluation.

All supported impl writers and verified closure read the same host designation before
touching an opted-in task. The operator-owned configuration in
`$XDG_CONFIG_HOME/flows/review-dispatch.json` (or `FLOW_REVIEW_DISPATCH_POLICY`) maps
the canonical task id to `host`, `occurrence`, `admit` and optional `band` (default
false). A Band designation also names the initialized `band_namespace` and retains
it until the slot settles. Before any opt-in, quiesce old writers and verify each participating host
uses the identical designation and guarded commands, even before the slot syncs.
Keep opt-in disabled until this is guaranteed. `admit: false` stops new slots while
retaining the host pin for reconciliation. Release the pin only after settlement
and state agreement. Unselected tasks retain their ordinary single-host writer
assumption. In designated slot opening, review publication and verified closure,
Tasks checks the evaluated task revision and the set and revisions of its direct
children under its mutation lock. The empty child set is checked too. A change to
implementation history or the child inputs holds an open slot for reconciliation,
including after drain. A competing unrelated edit to the target refuses the current
write and permits the same occurrence to be reevaluated. The Band Tasks
shim denies writes through that wrapper only.

Band remains disabled on protected reviewer-effort and flow-trial tasks. The source
checks protection before selection, including moved identities and both arms. An
unknown history prevents admission. The configured Band command (default `band`,
override `FLOW_REVIEW_BAND`) must provide the qualified runtime and the operator's
matching authority. Offline fixtures exercise the real Tasks and Band journal with
scripted participants. Live route qualification, host agreement and recorder
procedure activation are separate steps before opt-in.

## Failures and limits

`flow-state`: 0 consistent/valid, 1 operational error, 2 usage, 3 inconsistency or
malformed note, 4 check input is neither gate nor outcome. `flow-graph`: 0 clean,
1 error/problems, 2 usage. `flow-gate`: 0 success/accepted, 1 contract/error,
2 usage, 3 an ask preflight refusal or a gate that did not pass. Pending/defer,
decline, stale, gone and changes are not acceptance. A prediction can change
between ask and take as records change or another writer reserves a round.

The note bundle and relay consumption are separate operations. A consume failure
is printed but does not retract recorded notes or necessarily change exit 0;
inspect the receipt and retry take. These tools do not install links/services,
prove phone delivery from a CLI answer, or authorize a live global procedure.
