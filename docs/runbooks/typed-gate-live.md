# Operate a typed human gate

Type: guide; document types 1. This covers explicit gate-tool use, recovery and
phone qualification. The [machine and payloads](../flow-machine.md) define the
exchange; the [note grammar](../../flow/gate-notes.md) defines its durable record.

## Prerequisites

Use an open planned task at its designed/planned gate, in that task's code
checkout. Follow its actual process and the current flow skill. The shipped typed
tools can be invoked explicitly; their delivery does not activate a typed global
procedure. Do not post a gate onto a closed delivery task or backfill old gates.

Need Python/jsonschema, tasks, and a relay installation with detached `inbox ask
--file`, `show`, `answer` and `take`. Resolve the actual executables before use;
FLOW_GATE_TASKS and FLOW_GATE_RELAY can select explicit paths. Agent identity is
FLOW_GATE_AGENT or the supported harness session variable. No service or host link
is installed by these commands. Starting a service, exposing an endpoint or using
the live desktop requires the applicable separate authorization.

Use the flows checkout's tool by explicit path from the gated checkout; keep
shared launchers pointed at their normal installation. In commands below,
`<flow-bin>` is the absolute bin directory of that accepted flows checkout.

## Isolated CLI check

From the flows checkout, run the opt-in integration fixture before arranging a
human phone window:

```sh
FLOW_GATE_LIVE_RELAY=1 just test-one bin/test_flow_gate.py -k live
```

It starts installed relay on private temporary state, posts/answers/takes a gate,
checks the bundle and consumed entry, and reaps the temporary service. There is
no HTTP listener or phone. Without the variable it is skipped; neither a skip nor
this CLI answer proves phone operation.

## Post and resume

1. Freeze the reviewed artifact, link it as the task's spec or plan, and retain
   its repository and revision. Design follows scoped. Plan follows designed
   and requires filed step children. Pass the linked file's whitespace-free
   path. Use an absolute path for detached records and keep the file accessible
   through take. From the gated task's own checkout:

   ```sh
   <flow-bin>/flow-gate ask <id> <designed|planned> --artifact <path> --dry-run
   <flow-bin>/flow-gate ask <id> <designed|planned> --artifact <path>
   relay inbox show <qid> --json
   ```

   The dry run prints the canonical task ID, gate, blob and predicted state.
   Both invocations preflight the current snapshot, and a policy refusal exits
   3 before contacting Relay. Record qid, blob and the checkout from the post. Require pending.
   Default expiry is seven days. Detached questions do not require away presence.
2. Park the task with the question id and exact resume action, then yield for the
   human review. A phone gate needs the inbox reachable on its already-authorized
   endpoint. The human inspects the artifact/revision and chooses Accept or Request
   changes, optionally giving a reason. A transported artifact decision grants only
   that gate's authority; it is not host/spend/global-activation authorization.
3. Resume in the printed checkout, claim the task and take:

   ```sh
   tasks start <id>
   <flow-bin>/flow-gate take <id> <qid>
   <flow-bin>/flow-state <id> --json
   relay inbox show <qid> --json
   tasks show <id>
   ```

   The first word from take names its outcome. Check the task's actual state and
   relay entry as well as the exit code. State derivation can expose inconsistent
   old history even after a valid typed note; choose a properly scoped/gated task
   for qualification and preserve historical limitations without backfilling.

## Prove an accepted phone gate

Require all of the following observations together:

- Take returns `accepted <qid>` with exit 0.
- The task has the complete typed gate, reviewed artifact blob, qid and surface
  phone. Its explicit flow-state result is the expected gate without inconsistency.
- `git hash-object -- <path>` equals the note revision, the relay question's
  question.body.artifact.revision and answer.body.artifactRevision.
- `flow-state check "<complete-gate-note>"` returns exit 0 and the expected gate.
- Relay shows consumed, and the phone acknowledges that the agent received it.

Retain the actual complete note, state output/exit, revisions, surface and receipt
on the qualification task. A terminal answer has surface terminal and satisfies
no phone claim. A request-changes answer can be validly consumed while leaving
acceptance open; do not count consumption alone as approval.

## Diagnose outcomes and retries

| Result | Meaning and next action |
| --- | --- |
| waiting | Still pending, including a deferred question presented at the desktop; no gate advanced |
| changes-requested | A revise round/reason was recorded, no gate; revise the artifact and obtain a later review |
| declined | Decline recorded; no artifact acceptance |
| stale | Artifact changed since the answered revision; stale note, no gate; post the correct reviewed revision |
| gone | Entry missing/expired/withdrawn/released without a recoverable recorded bundle; inspect the task before posting another |
| wrong task/checkout | Refused without notes or consumption; resume the recorded canonical checkout |
| consume failed | Notes may already be committed although receipt is not consumed; retry take for the same id, then inspect relay |
| comment recovery unavailable | Retry when relay can supply the missing reason; a pruned entry is explicitly reported as comment lost |

Take reserves an accepted or changes-requested round with `round-<kind>-<n>.json`
and publishes it with the bundle's notes in one `tasks attach`, so a reviewer's
`review record` and a gate never share a round. Repeating take with the same qid
finishes a recorded bundle instead of duplicating the gate, even after a later
artifact edit, and completes a pre-cutover bundle written note by note. A prose
mention of qid is not a recorded bundle.
Do not manually invent machine notes to make retry look complete.

`flow-gate wait <qid> --minutes M` is a bounded answer wait, not gate approval;
`flow-gate withdraw <qid>` voids a pending question. For an answer supplied in the
terminal, `flow-gate answer <qid> accept|request-changes --reason <text>` relays it
with terminal surface. For implementation verification, reviewers record their rounds
with `bin/review record`, the controller records dispositions with `bin/review decide`,
and `flow-gate verdict note <id> --checks <text>` derives `gate: verified` from every
active typed `impl` round, with no files. Read the
[review records](../flow-machine.md#review-records-and-decisions) and the
[machine failure contract](../flow-machine.md#failures-and-limits) for the exchange and
exit distinctions.

## Activate a global procedure separately

Qualification evidence, main-checkout tool links, the supported relay service and
the exact prospective skill must be reconciled before a global procedure switch.
Review material changes against current authority, obtain concrete live-global
authorization, and verify one host/profile end to end. Keep an open task owning
that activation and its retained evidence. Clean up pilot resources before closing
it. This public guide supplies operation, not a claim that activation has occurred.
