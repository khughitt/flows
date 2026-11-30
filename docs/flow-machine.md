# The task flow

Type: protocol, data model; document types 1. This describes task-state derivation,
the currently unversioned gate exchange, graph schema 2, and gate-question, review-record, review-decisions, step-record and stochastic-receipt schema 1. Gate-note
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
step children is inconsistent. An implementing leaf must be doing. Verification
needs a tree token; old notes lacking a verdict can still derive with `no verdict`,
but the new-write check rejects them. A done record must end with verification
and a `retro:` note later in note order. Never backfill adoption onto closed work.

A planned parent needs a plan link and gated children. It becomes implementing
when any child's effective history has passed scoped. Its own implementing gate
is valid only as an explicit reopen. Parent verification needs every child closed
consistently; dropped children are allowed, shelved/ungated/open children are not.
The parent's own retro and done checks still apply. Historical ungated children
can therefore make a newly gated parent inconsistent.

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

[graph.json](../flow/graph.json) uses [graph.schema.json](../flow/schemas/graph.schema.json),
and per-step provenance sidecars (`flow/steps/<id>.json`) use [step-record.schema.json](../flow/schemas/step-record.schema.json).
Objects reject unknown properties; these fields are required unless marked optional.

| Record / field | Meaning and allowed value |
| --- | --- |
| graph.schema | 2 |
| graph.flow | Nonempty flow name; the shipped graph is task |
| graph.steps | Nonempty ordered step array |
| graph.edges / back_edges | Forward and back-edge arrays |
| step.id / atom_id | Lowercase state id; unique `atom:<32 hex>` identity matching `flow/steps/<id>.json` |
| step.produces / status | Produced artifact description or null; nonempty array of idea, todo, doing, done |
| step.prose_ref | `{file, marker}` pointing to paired `<!-- step:<id> atom:<32 hex> begin/end -->` comments |
| step.outcome_contract | `{intended_outcome, produced_artifact, expected_effect, verification_receipt}` |
| step.footprint | `{touches, needs}` string arrays for conflict scanning and capability checks |
| edge.from / to / paths | Source/destination step ids; nonempty unique subset of direct, planned |
| edge.artifact / check / judge | Evidence description, mechanical check, and model, human, reviewer, or none |
| edge.closes_on | artifact, children, message:<name>, document:<name>; names use lowercase letters/hyphens |
| edge.record / derived | null (when `derived: true`), `{note, example}`, or `{command}` |
| edge.loop / subflow / stochastic | Optional bounded `corrective_review` loop, `per_child` subflow, or `stochastic` policy |
| backEdge.from / to / record / why | Source/destination step ids, record or null (`derived: true`), and nonempty reason |

`bin/flow-graph check` requires the direct/planned chains, note gate order, valid
example notes/back markers, the design/plan human edges and implementation-review
edge, corresponding schema files, the sole derived back edge verified → implementing,
unique `atom_id`s, paired step markers in `prose_ref.file`, and active-revision
`prose_sha256` / `contract_sha256` agreement in `flow/steps/<id>.json`.
`bin/flow-graph refresh-steps` appends new active revision hashes to `flow/steps/*.json`,
`bin/flow-graph run-probe` executes a bounded `sha256_ranking_v1` Python AST guard-mutation
probe and writes a receipt outside the covered tree, and `bin/flow-graph check-receipt <path>`
validates a [stochastic-receipt.schema.json](../flow/schemas/stochastic-receipt.schema.json)
probe receipt (`sha256_ranking_v1` selection, `pool_sha256`, and outcome dispositions).
`bin/flow-graph record-retro --entry <file|-> --helped|--hurt --assessor <label>` records one
`bin/retros --json` entry (one item of its `retros` array) on the sidecar of the step its
`retro: [<step>]` tag names; `--step` attributes an untagged retro. Both cite the retro note
as an excerpt source. `--session <harness>:<id>` (repeatable) with `--observed <text>` adds
the cross-checked transcript as a session source, and `--observed` becomes the case's
observations or the incident's rationale. `--helped` appends an `effectiveness` assessment
with `result.mode: "observation"`, limited as a self-report when no session was given;
`--hurt` appends an incident and requires a session, since incidents carry no limitations.
The subject names no revision: a retro does not record which step revision was in effect.
It refuses, writing nothing, a malformed entry, a session key without its harness, an
untagged retro without `--step`, a step the tag and `--step` disagree on or the graph lacks,
a retro already recorded on any step, a source id already on the sidecar with another
locator, and a sidecar that fails check before or after the append. Unlike `check` and
`refresh-steps`, it resolves sidecars beside `--graph` (`<root>/flow/graph.json`). One
curator records at a time; concurrent runs on one sidecar can lose a record.
Render output is generated; tests compare it with `flow/graph.md`.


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

1. Ask from the gated task's checkout. The artifact must be an existing file; its
   disk bytes are hashed. A relative path is resolved there; an absolute path can
   identify an off-tree records document. The reference must remain accessible
   on that host during take. Ask posts a detached question and prints its id and
   checkout. Runtime agent identities support claude-code, codex and opencode.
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
[review-record.schema.json](../flow/schemas/review-record.schema.json); dispositions
and human rulings are separate documents published with `bin/review decide <task>
<kind> <n> <file>` in the shape of
[review-decisions.schema.json](../flow/schemas/review-decisions.schema.json). Both
schemas reject unknown properties and fields the tool adds. A review is addressed by
`<task> <kind> <n>`.

| Record part | Meaning |
| --- | --- |
| artifact | spec or plan: path and sha256, with optional `repo` (the project directory: `records`, the default, or a code checkout) and `commit`; impl: the flow-state fingerprint `tree` |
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
A first admission binds the revision (exact bytes at a commit, or the live file in its
own repository; the current fingerprint for impl), refuses a changed submission for
the same revision and session, computes the round from every writer's reservations,
checks the `review:` note with `flow-state check` and the regime companion with obs's
grammar, and publishes `round-<kind>-<n>.json`, `review-<kind>-<n>.json` and
`review-<kind>-<n>.md` with those notes in one atomic `tasks attach`. It prints the
handoff ending in `files:review-<kind>-<n>.json sha256:<record sha256>`. A collision
retries from the retry check, at most three times.

`decide` finds a retry by input digest, then checks the attached record's SHA-256,
the finding ids, an owner only on a deferral, and a human decision or `decided` only
on a decision finding. It binds every file revision as `record` does and every tree
revision to the working fingerprint, and publishes
`review-<kind>-<n>-decisions-<k>.json` with `review decisions: <kind> round <n> set
<k> — <type> <count>, …; by: <label>`, a note obs does not count as a round.

`bin/review show <task> [--kind k] [--round n] [--json]` reads one model, shared with
the gate: each round's status (recorded, human gate, note only, pre-cutover gate or
verdict, or damage), each finding's events in note order, its authority (the human's
decision; else a later human adoption of the exact repository, path and blob a
disposition names, through `decide` or a typed gate's marker; else proposed or the
author's) kept apart from its latest outcome, conflicts with a human choice, and later
rounds' rechecks. A typed gate without a marker shows "approval not linked: repository
unknown". Publication is atomic on one host; publish a task's reviews and decisions
from one coordinating host at a time.

`flow-gate verdict note <id> --checks <text>` takes no files. Its active rounds are
the impl rounds after the last parsed `gate:` note (`FS.parse_note(text).kind ==
"gate"`) with a marker, record or old `verdict-<n>.json` attachment dated by its
`attached:` ledger note, or a `review: impl round <n>` note. Each must be a complete
typed record with its note: an old verdict round is finished with the pre-cutover
flow-gate, and a note-only round, a marker without a record and a record without a
note are refused. Each finding's latest disposition must be `addressed`, or for a
minor `deferred` to an open owner; a user-decider finding also needs the human's
decision with any disposition choice equal to it. The latest round's tree must be the
current fingerprint. The note lists every active round's findings as
`<severity> <disposition> [<owner>] <n>/<id> <title>` (critical shown as important;
commas and semicolons in titles become spaces) and the latest round's reviewer label
without effort, plus its session; `flow-state check` judges it before it is written.
Old `verdict-<n>.json` attachments stay readable history and keep their round numbers.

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
2 usage, 3 a gate did not pass. Pending/defer, decline, stale, gone and changes
are not acceptance. A valid typed gate alone does not repair old state history.

The note bundle and relay consumption are separate operations. A consume failure
is printed but does not retract recorded notes or necessarily change exit 0;
inspect the receipt and retry take. These tools do not install links/services,
prove phone delivery from a CLI answer, or authorize a live global procedure.
