# Native flow with a joined reviewer

**Evaluation candidate.** Use this companion for saved-case walkthroughs.
Selection for real work requires a separate activation decision. Read it with
the [native flow](../../skills/flow/SKILL.md) and its
[planned reference](../../skills/flow/planned.md), the
[pair procedure](../../skills/pair/SKILL.md) and the
[review record contract](../../docs/flow-machine.md#review-records-and-decisions).
The substitutions below apply only to the proposed variant.

## Proposed kickoff and scope handoff

On an enabled run, the user would select the variant for one eligible task and
choose a lead and reviewer. The lead would record the task, participants, intended
endpoint and granted authority, then open and confirm the pair using the pair
procedure's command paths. The lead may recover intent and prepare the scope
brief before the reviewer joins. Once `peer show <task>` confirms the join, the
lead sends the frozen brief, the user's words and source, open assumptions and
intended checks before drafting a spec or starting direct implementation. The
lead may proceed after sending while the reviewer reads. Scope advice does not
open a review round.

If the peer has yet to join, give the user the ordinary reviewer kickoff line and
wait. An explicit user choice to proceed solo returns the task to the ordinary
route. Record late peer input as late. If the peer helped author an artifact,
record the change of review route and obtain ordinary independent review of that
artifact. Follow the pair procedure's **Bringing the user in** for escalation,
reserved authority and a lost or absent peer.

## Review assignments

| Base clause or prompt | Substitution for the selected pair |
| --- | --- |
| **Working in `scoped`**, **Spec authoring and Builder Check**, and **Builder Check Subagent Prompt** | The joined reviewer checks the frozen spec for feasibility, internal consistency, the closure boundary and unresolved choices. Their typed spec record supplies the Builder Check receipt. On acceptance, the lead requests the ordinary human `designed` decision on that pin. |
| **Authoring the implementation plan (`designed → planned`)**, **Plan Reviewer and step children**, and **Plan Reviewer Subagent Prompt** | The joined reviewer checks the frozen plan against the approved spec for requirement and consumer coverage, residual scope, executable steps, interface and pin consistency, and evidence for the failure cases. The lead files the ordinary step children and requests the human `planned` decision on the accepted pin. |
| **Rules** (fresh-context check in **Park before you stop**), **States** (`verified`), **Gates** (`implementing → verified`), **The verified gate from review records**, and **Fresh-Context Code Reviewer Prompt** | The joined reviewer performs initial and corrective reviews on a direct task and on each eligible direct step child. They trace the covered diff to the task contract, raw evidence, failure cases and affected consumers. For a direct task the reviewer comes from `peer show <task>`. A step child uses the parent-run membership check below. |
| **Planned parent and children** and the parent's combined check under **The verified gate from review records** | After every child closes, the lead dispatches a fresh independent subagent on the parent for the combined diff at the current merge base. This reviewer covers cross-child effects and any merge resolution. Fresh corrective review stays on the parent. Only the parent records and counts these rounds. |

Keep the evidence and questions from the named prompts. The lead supplies the
affected stages, process, rubric, safeguards and named consumers in the brief,
runs the ordinary checks and supplies safeguard evidence. Direct work uses one
assigned implementation reviewer, who may have followed the work since scope.
On the parent, if the base has moved, integrate it before review and rerun the
required checks. A blocking combined finding keeps the parent open. Fix and
reverify affected children, then send the updated combined diff for fresh
review. Acceptance of the children alone cannot advance the parent.

## Membership for a planned child

This replaces **Both roles**, **A review from outside the run is not a round**,
in the pair procedure only for a direct step child of the paired plan.

1. The lead checks `tasks show <child>` for its actual parent, direct process and
   exact step heading in that parent's approved plan. Check
   `peer show <parent>` for the open run ID and joined reviewer session. Send
   the child ID and its covered fingerprint through that run with the review
   brief.
2. Before submission, the assigned reviewer checks the child and plan-step
   relationship, that the handoff came through the same open parent run and
   that their own session is its joined reviewer. Bind the review to the
   child's diff and fingerprint, and submit with `review record <child> <file>`
   from the task worktree. Each valid verdict, revise or accept, counts once in
   the pair allowance for that child's implementation and once in the native
   sequence on the child.
3. Repeat the membership check for each correction. With a fallback write,
   verify the payload came from the joined peer through the open run and
   check the credited reviewer separately from the recorder.
4. Immediately before `flow-gate verdict note`, use `review show <child>`
   to check the latest active implementation round, since the last parsed
   gate note. Match the latest active round's attachment name and digest to
   the assigned receipt delivered on the current parent run. Require an
   `accept` verdict on the current child fingerprint and confirm the credited
   session is still the run's joined reviewer. The gate takes its reviewer
   from that latest round, so a later outside round blocks verification even
   when the lead holds an earlier valid acceptance. Coordinate review
   submissions on one host and keep them idle through the gate write. Read
   back the gate's tree and credited session before closing the child. If the
   review changed during that step, hold closure and use the native
   invalidation and re-verification procedure.
5. An absent or different reviewer, wrong parent or step, stale run, or
   mismatch with the latest active record keeps the gate open. An outside
   verdict earns no pair round. Preserve any stored record and tell the user
   it could not serve as the pair's verdict. It can still consume a native
   round and require native dispositions. Obtain the assigned review if it
   can be recorded within the remaining allowance. If the credited session
   already reviewed that child and fingerprint, the writer refuses changed
   input for the same session and tree.
   Identical input returns the old pointer, and a fallback with the same
   credit has the same limit. Keep the gate open and bring the blocked case
   to the user for a permitted change of reviewer or review route. Ordinary
   pair work follows the task-local rule.

## Receipt, corrections and gates

The assigned reviewer receives the exact artifact and primary evidence.
For spec and plan, send the records repository, commit, repository-relative
path and SHA-256. Include the approved spec as the plan's basis. For
implementation, send the task, base, head, covered-tree fingerprint, checks and
limits. The reviewer verifies the pin, submits the typed payload with
`review record <task> <file>` from the task worktree, and returns the printed
handoff to the lead. The existing fallback
`review record <task> <file> --fallback-for <harness>:<session>` credits the
reviewer and preserves the recorder's separate identity. Assignment and claimed
model or effort remain separate from runtime observations. Before using a
receipt for a gate, the lead checks the credited reviewer against the
assignment and the artifact reference against the reviewed pin.

For the Builder Check, use the single handoff pointing to
`files:review-spec-<n>.json` with its digest and accompanying generated
`files:review-spec-<n>.md`. These replace `files:builder-check-report.md`. The
writer projects the one `review: spec round <n>` note. A peer spec or plan
verdict counts once in each applicable sequence through that one record. Scope
advice, an outside opinion, retransmission and lead dispositions use no pair
round. Refer disputed evidence back to the assigned reviewer. The assigned
reviewer accepts the frozen revision, and the user alone approves it or grants
authority.

Record the findings before acting. The lead uses `review decide` to disposition
them by round and finding ID. Cite the corrected pin or tree for a fix and an
open owner for a deferred minor. For a user ruling record the user's exact words
and source. Freeze each correction and ask the assigned reviewer to reread the
whole rewritten section and recheck the findings on the new pin. Supersede any
stale human request. A material spec change returns to spec approval before
affected plan work. For implementation, derive `verified` with
`flow-gate verdict note` only when the latest reviewed fingerprint matches the
current tree and all active rounds' findings have valid dispositions.

Stop at the first applicable round limit. The pair allows six reviews per
artifact. The native limit is six, including human rounds for each spec and
plan. Reserve room for the human round. With four prior peer rounds and no
other native rounds on a spec or plan, a fifth peer acceptance leaves a sixth
round for the user. A fifth revise requires another peer round and then a human
round, so take the unresolved issue to the user. Prior human rounds also count.
Implementation allows one initial and up to five corrective reviews, including
the separate sequence on the planned parent. A sixth accept can verify after
the other gate checks. A sixth revise goes to the user. Reopening or changing
reviewers cannot reset the native allowance.

## Eligibility

Use the ordinary applicable procedure for either arm of
[flow-trial-1](../trials/flow-trial-1.md) through its registered readout, or for
work with a binding fresh-review requirement that conflicts with the peer
assignment. Paired terminal verdicts receive no reviewer-effort draw. In this
candidate, only a qualifying fresh subagent dispatch on the planned parent
follows the reviewed task's effort assignment. Activation and live use are a
separate decision.
