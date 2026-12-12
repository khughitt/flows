For a planned task, read through **The parent's worktree** before creating the
worktree so you can capture the base ref. A step child enters its parent's
existing worktree as described in `nodes/planned.md`.

For a task that owns its worktree, once `flow-state` says `scoped` and before
code or a planned spec, create, lock and hydrate `.worktrees/<id>` (global Git). Move the claim
(`tasks -C .worktrees/<id> start <id>`). Record `retained:` as Retention-1
JSON (`"version":1`) per `~/.agents/skills/references/retained-item-records.md`.
On the direct path, write `gate: implementing <worktree>` as soon as the
worktree exists, before any code or review: a review recorded earlier sits in
the `scoped` window and never counts toward the verified gate.
Run the direct baseline now. The rest of this fragment applies to planned work.

### What follows the stage

The stage and test policy come from **Stage** in `SKILL.md`. Supported
work and each flow-trial unit through `read_on` take the supported column;
experimental and pre-release work the early one.

| Obligation | Supported, and trial units | Experimental and pre-release |
| --- | --- | --- |
| Corrective review rounds | up to 6 reviews per gate (includes any generated-output round) | one review and at most one scoped re-review, plus one generated-output re-review after an approved live write (**The verified gate from review records** in `nodes/implementing.md`) |
| A step child's `verified` gate | its own fresh review | its own checks; the parent's whole-branch review covers it (**Children's verified gate** in `nodes/planned.md`) |
| Plan-workspace ledger | required (**Execution Setup** in `nodes/planned.md`) | optional; without one, rulings (with `Why:` and `Cost:`) and deferred minors go in task notes |
| Builder Check and Plan Reviewer | kept | kept |

At every stage use the invoking checkout's effective test policy and its declared
hygiene route. Run focused tests during implementation. Before committing, run
the project's prescribed pre-commit checks. A policy-on project with only one
documented test command may require the full suite there. Use the global Tests
rule for the baseline and integration checks.

### The parent's worktree

Record the fork commit and the local branch the plan will integrate into when
creating the worktree. Capture the full ref of that base branch in the main
checkout before creating the plan branch (for example, `refs/heads/main`).
Immediately after creation, write the pair on the parent:

    n="plan base: $(git -C .worktrees/<id> rev-parse HEAD) <full-base-ref>"
    ~/.agents/bin/flow-state check "$n" && tasks -C .worktrees/<id> note <id> "$n"

The writer uses the latest record and compares from the unique merge base
of the named branch and the plan's HEAD. A historical commit-only record
leaves the child on its ordinary review route.

### The spec (`scoped → designed`)

- **Intent recovery:** Read the task body, notes, references, `source`, parent
  chain, and `session-logs` before asking questions or drafting; record an
  origin playback note separating the user's words from agent proposals. Ask
  only unresolved user decisions (taste, scope, priority, spend, external
  action); settle bounded technical choices with a stated recommendation and
  a one-clause reason. When the choice among approaches is the person's, ask
  it before drafting rather than at the gate.
- **Probe before designing:** When the design rests on an assumption that is
  cheap to test (how a harness, store or tool behaves), probe it first and
  cite the result in the spec. Keep probe code in scratch outside the task
  worktree; it never lands on the branch or counts as implementation.
- **Spec authoring and Builder Check:** Write a proportional spec at
  `docs/specs/YYYY-MM-DD-<topic>-design.md` (in the profile's destination)
  covering intent/evidence, goals/non-goals/anti-goals, 2–3 approaches with
  trade-offs, decided contracts, an upfront cost estimate if metered calls
  apply, and builder latitude. Freeze the spec revision and dispatch one
  fresh-context read-only Builder Check subagent before posting the `designed`
  gate. It publishes its round with `<flows-root>/bin/review record <id>
  <file>`, which attaches the record and its rendered report and writes the
  `review: spec round 1` note (`flow-gate take` writes the human decision as
  the next spec round, `round: spec 2` after a single Builder Check); read it with `review show <id> --kind spec`.
  If it could not record, record its JSON yourself with `--fallback-for
  <harness>:<session>` before acting on it. Settle its `user` questions with
  the person before posting the gate, then freeze the revised spec; a
  material revision gets a fresh Builder Check round.
- **Residual scope:** When a spec or plan amendment splits or narrows approved
  scope, include a Residual Scope Accounting table (`delivered_here`,
  `transferred_to_open_task`, `deferred_by_ruling`, `dropped_by_user`).

### Builder Check Subagent Prompt

Dispatch a subagent with no session history; it changes nothing but its own
JSON file and the round `review record` writes. Fill `<SPEC_REPO>` with
`records` (the default) or the code checkout directory that holds the spec,
`<SPEC_REPO_PATH>` its path from that repository's Git root
(`<prefix>/docs/specs/...` in a shared records repository), and
`<SPEC_COMMIT>` and `<SPEC_SHA256>` the frozen revision's full commit and byte
hash.

```text
You are reviewing a frozen design specification from a builder's perspective before human review, for task <TASK_ID>.
Read the spec at <SPEC_PATH> (commit/sha256: <SPEC_REV>) and the referenced files/contracts it touches.

Check:
1. Completeness & Feasibility: Can an implementer build this without guessing contracts, schemas, or file boundaries?
2. Internal Consistency: Do schemas, CLI signatures, state transitions, and worked examples agree?
3. Scope & Closure Boundary: Does the design separate local code/records delivery from live external qualification or global host activation?
4. Builder Questions: List any open questions and classify each as:
   - answered (already settled by the text or existing code),
   - minor (bounded technical call the author can settle with a recommendation), or
   - user's (genuinely requires human taste, scope, priority, or spend approval).

Write your review as JSON outside the reviewed checkout in the submitted shape of <FLOWS_ROOT>/flow/schemas/review-record.schema.json (`artifact` `{"kind": "spec", "ref": {"repo": "<SPEC_REPO>", "commit": "<SPEC_COMMIT>", "path": "<SPEC_REPO_PATH>", "sha256": "<SPEC_SHA256>"}}`; findings with severity critical|important|minor and kind defect|decision; a minor or user's builder question is a `decision` finding whose decider is `author` or `user`, an answered one is no finding; `verdict` is `revise` when any finding stands and `accept` when none does; `summary`, `prior` (empty on a first round, else the earlier rounds' findings rechecked), `consequences`, `limits` naming what you did not read or run; omit `round`, `reviewer`, `recorded`, `input_sha256`, `repository`, `blob`). As your last step run `<FLOWS_ROOT>/bin/review record <TASK_ID> <JSON_PATH>` from <CHECKOUT_ABS_PATH>; end with the handoff it prints. If it cannot run, return the saved JSON's path, your `<harness>:<session>`, and why.
```

### Human gates through the inbox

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
   `<claude-code|codex|opencode|agy|pi>:<id>`. Antigravity supplies its session
   ID through `ANTIGRAVITY_CONVERSATION_ID`. If Relay is unavailable, park for
   the environment repair. The gate advances through an accepted answer taken by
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
