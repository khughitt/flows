# Randomized flow trials

Type: protocol, data model; document types 1. The trial protocol, frontmatter, notes and
census JSON are currently unversioned. This covers flow on/off assignment and
the trial verdict exchange. The [identity standard](../evals/trial-identity.md)
defines joins across renames; [outcomes](outcomes.md) covers historical cohorts
and evidence limits, and the [machine](flow-machine.md) defines flow gates.

## Participants and exchange

The trial author declares projects and dates. Sessions starting tasks look up
their assigned arm; tasks stores the frozen decision/membership notes. The census
producer reads those records; obs supplies outcomes; `bin/trial-verdict` joins
paired inputs and judges every enrolled unit by assigned arm.

```sh
tasks start <id>
bin/trial-arm <id>
bin/trial-arm status <trial-id>
bin/trial-arm census <trial-id> > census.json
obs --json outcomes report --since <enroll-start> --until <close-by> --cohort --units \
  | bin/trial-verdict <trial-file> --census census.json
```

Follow the arm printed after start; a lookup failure is not permission to choose
an arm. Status reads through today or close_by, whichever comes first; census is
always at close_by. `--validate` on trial-verdict checks paired inputs without an
outcome. `--as-of YYYY-MM-DD` sets the verdict date explicitly, useful for fixtures.
Before read_on, normal verdict mode reads no census/report and computes nothing.

## Trial file

Files live in `evals/trials/*.md`. The parser reads flat `key: value` frontmatter,
with comma-separated bracket lists and optional quoted strings, not general YAML.
Dates are inclusive UTC days. Unknown metadata such as source is not used for
assignment. Every following field is required:

| Field | Meaning and accepted contract |
| --- | --- |
| id | Trial identifier, used unchanged in the arm hash and notes |
| factor / arms | flow / list [on, off]; no other factor or arm order is supported |
| projects | Prefix list opting work into this trial; aliases must resolve on the host |
| enroll | Start..end ISO date range; start≤end<close_by |
| close_by | Last day the root's first done counts as delivered |
| follow_up_to | Exactly close_by+30 days |
| read_on | Date strictly after follow_up_to; the shipped trial leaves seven extra days |

Recorded future direction: flow is the first factor. Trials of harness, model or
effort require separate design for treatment evidence and assignment reaching the
session before it starts; the trial-arm/trial-verdict tools support only flow on/off. Reviewer effort uses
the separate policy below.

Opening enrollment freezes the file, including the body. A later change is a new
trial/id except for the narrowly defined halt adjustment below. The shipped
`flow-trial-1.md` is active registration data with frozen original project names,
not a planning document. Its historical design citation remains literal data;
this reference provides the current rules, and the internal migration receipt
maps the original design to its exact private history. Do not edit that citation.

## Units, eligibility and assignment

A work item is a task's highest same-project ancestor reached while each parent
has process set. Recorded membership freezes its analysis unit even if the task
is later moved. A unit enrolls when its earliest member first start lies inside
enroll; no start means not enrolled yet. Its recorded decision wins over later
tree changes. Lookup remains active through close_by for existing units/children.

The arm is deterministic: hash UTF-8 `trial-id:unit-id` with SHA-256; low bit 1
of its first byte means on, 0 means off. Hash ids use the trial's listed prefix,
while exported task ids are canonical. Prefix aliases must not collapse two listed
projects into one, and trials may not overlap on a resolved project/date range.
Parent cycles, contradictory arms/decisions and unresolved required aliases fail.

When a task moves to another physical root, retain its original analysis unit.
Execution follows the destination unit's arm when enrolled, otherwise the root's
actual gated workflow. Record the move and its execution arm; a mismatch affects
compliance, never rewrites original random assignment. Only the user authorizes
an override; record it so it remains visible in compliance.

## Trial notes

`bin/trial-arm <id>` writes missing decisions/memberships once through tasks.
Dates/provenance are task note metadata, not part of these text shapes:

```text
trial: <trial> — enrolled — flow <on|off>
trial: <trial> — not enrolled: <reason>
arm: <trial> — unit <unit-id> — flow <on|off>
arm: <trial> — unit <unit-id> — not enrolled
arm: <trial> — moved to unit <unit-id> — flow <on|off>
arm: <trial> — override: <why>
```

The decision is on the root; membership is on each looked-up member. An override
or a move to another arm makes completed work noncompliant. Treatment means any
member has gate-state text past scoped; the trial reader does not independently
validate the complete gate-note history. Roots without a first done by the snapshot
are unassessable; reopening after first done does not undo assessability. Assessable
roots are compliant when treatment matches assigned on/off and no override/arm conflict exists.

## Census records

The census emits the following fields; extra fields are not a new version.
The paired [identity rules](../evals/trial-identity.md) are normative for both producers.

| Record / field | Meaning and values |
| --- | --- |
| census.trial / as_of / close_by | Trial id; snapshot date equal to close_by; closing cutoff date |
| census.units | All enrolled units, including open/dropped/shelved units |
| census.decided_late | Object with on/off nonnegative counts of inferred, unrecorded decisions |
| census.conflicts | List of {task, recorded, computed} membership disagreements, with canonical ids |
| unit.root / unit.unit | Canonical root id / frozen trial-prefix id used for assignment |
| unit.arm / decision | on or off / recorded or decided late |
| unit.enrolled_at / first_done | Earliest member first-start / root first-done ISO timestamp or null |
| unit.state / reopened | open, done, dropped or shelved at cutoff / boolean reopened after first done by cutoff |
| unit.stratum | project, size, complexity, process; canonical project and root task values, possibly unset/null |
| unit.treated / compliant | Boolean any gate past scoped / boolean or null unassessable |
| unit.members | Nonempty list of member records |
| member.task / first_start / first_done | Canonical id / first-start and first-done ISO timestamps or null |
| member.gates | Names of gates past scoped by cutoff |
| member.override | Boolean override recorded by cutoff |
| member.moves | List of {unit, arm} with canonical destination id and on/off arm |

## Outcome inputs and verdict

The obs report supplies units and unvalidated.measures. Each outcome unit has a
unique task string; nonnegative integer first_start_ms and first_close_ms,
defects/changes/extensions/reopens counts; output_tokens is a nonnegative integer
or null. These timestamps cannot be null. Census membership can contain null
timestamps when no corresponding outcome row exists. Both inputs are produced
together on one side of a rename; the reader rejects duplicate rows/membership,
wrong trial/assignment or disagreement in first start/close UTC dates.

Delivery means the root first closed done by close_by. The denominator is every
enrolled unit, including stopped/open/dropped work. A delivered unit is defective
if any available member row has a defect. Otherwise a missing row for a member
closed by cutoff makes it unknown; known defects win over missing data. Primary
clean includes unknown; a printed sensitivity counts unknown as defective.

Verdict checks run in order after input validation:

1. E2 in unvalidated.measures.m4 → insufficient: unvalidated. An absent m4 clears
   that gate; other values are malformed, not a bypass.
2. Unknown defect state >5% of delivered units → insufficient: missing defect data.
3. Fewer than 100 enrolled units in either arm → insufficient: too few.
4. Fewer than 30 assessable or compliance<0.8 in either arm → insufficient: compliance.
5. Use two-sided Fisher exact on delivered-clean/enrolled. At p<0.1 choose
   flow-better or flow-worse by clean share; otherwise no-difference-detected.

Output includes the primary and sensitivity counts/tests, 90% Newcombe risk
difference intervals, compliance and dispositions, conditional delivery/defect/
change/reopen/token tables, strata, late decisions and moves/conflicts. Conditional
tables are not causal. Gates intentionally stopping work count against delivery;
only first-close defect episodes are observed even after reopening.

## Halt

No early efficacy stop or outcome peeking is part of the protocol. The user can
halt; status signals halt when either arm falls below 0.8 compliance once both
have at least 15 assessable units; material flow changes named by the trial body
also halt. Wording edits do not. Status reports the signal but edits nothing.

For an authorized halt, set enroll's end to the halt date, move close_by,
follow_up_to and read_on by the same offset, and append a dated stop reason in
the body. This is the only allowed enrolled-file adjustment. Preserve all other
registration bytes and the material-change rule.

## Failures

`trial-arm` exits 0 for an answer,1 for a missing task,2 for usage, unavailable
tasks/aliases, malformed dates/frontmatter, overlaps, cycles or contradictory
records. A missing project is not an empty trial. Census/status read registered
project records and intentionally require tasks; `TRIAL_ARM_TASKS` selects its executable.
`trial-verdict` reads supplied files/stdin without a registry:0 includes every
insufficient result;2 means invalid/mismatched inputs. Use --validate to diagnose
the join without computing an early outcome. Never erase an evidence gate or
missing unit to manufacture a verdict.

## Reviewer effort policy

`bin/review-effort <task-id> --harness H --model M` assigns medium/high at reviewer
dispatch. Choose a supported harness/model first and apply the result through its
native child setting before start. This helper never dispatches a model. Human,
builder and human-relayed reviews are not randomized. The approved
**reviewer-effort-1** policy starts at **2026-11-30T00:00:00Z**. Until then it
returns inactive. `POLICY` in `bin/review-effort` is the sole executable source,
with a frozen 256-bit salt and the exact participating project list. Its configured
routes are `codex/gpt-6.1-sol` and supporting non-fork Claude Code Agent calls on
`claude-code/claude-opus-5-5`. The same rule applies to both flow arms.
No environment variable or CLI option replaces or activates it. Private registration
references the exact code commit/path/file digest; it does not duplicate the salt.
`tasks where` locates private records for internal operators.

The read-only `bin/review-effort protect <task-id>` command checks whether Band must
preserve the ordinary review route. It uses activation, original project membership
and pre-activation review history, independent of a proposed harness or model. It
makes no draw. `bin/trial-arm protect <task-id>` checks original flow-trial membership
through the registered readout, including units that moved. An unavailable history
prevents Band from opening a slot.

The pure `bin/review-effort compute <original-task-id>` command calculates an arm
without task reads/writes or an eligibility claim. Hash UTF-8 compact JSON
`["review-effort-v1", policy_id, salt_hex, original_task_id]` with SHA-256; first-byte
low bit zero means medium, one high. One assignment per task survives retries,
reopening and moves/renames through its original unit. Children have their own draws.
Resolve project aliases through tasks; follow task `moved_to` tombstones to the
current record, rejecting cycles or missing links. A moved task without an original assignment
is an explicit error. A project rename before assignment uses the frozen policy's
project spelling. Ambiguous project aliases fail. Concurrent calls compute the same
arm; normal task claims govern writes, with no new locking mechanism.

The first assignment writes exactly one ordinary task note:

```text
effort: <policy-id> — unit <original-task-id> — assigned <medium|high>
```

Later lookups verify the note against the hash without writing. Matching duplicates
count once; conflicts, hash mismatches and unresolved identity fail. A task with any
note beginning `review:` timestamped **before** activation is excluded, including
builder/human notes. Equal timestamps do not exclude; embedded prose does not count.
Offsets compare as instants; malformed relevant timestamps fail. A late synchronized
historical note can exclude a previously assigned task while its assignment note
stays historical evidence. This conservative cutoff loses builder-only tasks and
can include a pre-activation dispatch noted afterward; it is not a dispatch-time
reconstruction. Missing effort notes never define the analysis population: obs
identifies eligible supported reviews independently and recomputes missing arms.

JSON contains `status`, `policy`, `unit`, `assigned`, `recorded`, `reason`. Status
is `assigned`, `excluded`, `unsupported` or `inactive`; only assigned carries an
arm. `recorded` means an assignment note is present after the operation, not verified
treatment. Compute returns recorded false and explicitly labels calculation only.
Exit 0 covers these explicit outcomes; 1 means missing task; 2 means invalid input,
unavailable history, contradictory identity/assignment or a tasks failure/warning.
Errors never authorize choosing an arm; explicit unassigned outcomes retain the
existing review policy. Normal help exits 0.

Native delivery and the stable `~/.agents/bin/review-effort` entry were qualified
before the approved rollout. The entry resolves to the registered flows checkout.
Claude observed-sent effort comes from the child transcript's
`api-request` `params.output_config.effort` and metadata, never its self-report;
this is not proof of model-internal compliance. The private registration binds
the exact approved code revision/digest, UTC time and project/route scope.
Freeze policy before enrollment; subsequent policy changes require a new id.
Keep flow-trial-1 and its
flow-only reader unchanged. Dispatch wording must reach both flow arms equally.
Band reuses this helper/algorithm; its metered paths separately require aggregate
charge controls and spending authority. No extra qualification calls are granted.

Reviewers report their own observed model/effort where available; never copy a
requested effort into observed identity. Missing actual effort stays unknown and
is a coverage limit, not an automatic exclusion when delivery is supported. obs
owns joins, population checks (including missing notes), verified findings, time
and token measurements. Quantitative quality claims wait for those definitions
and adequate coverage; assignment/coverage reporting can precede them.
