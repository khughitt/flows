# Evaluate workflow outcomes

Type: guide, data model; document types 1. The consumed report subset is currently
unversioned. This covers `bin/flow-outcome-verdict` inputs, checks and interpretation.
[Trials](trials.md) provide the randomized comparison; the [flow machine](flow-machine.md)
and [gate notes](../flow/gate-notes.md) define the workflow being evaluated.

## Run a historical comparison

The aim is to judge a workflow by delivered work and later defects. This reader
compares a historical cohort selected by obs; it does not select that cohort or
prove which skill bytes a session executed. Supply a report with task rows:

```sh
obs --json outcomes report --since <from> --until <to> --cohort --units \
  | bin/flow-outcome-verdict
```

The intended case window contains whole UTC days inside one committed skill
blob's interval, with both first start and first eligible close in that window.
The producer owns inclusion and the 30-day follow-up; this reader filters none.
The window alone cannot prove execution identity: pre-start loads count, sessions
retain earlier content, and main-checkout skills can include uncommitted edits.
Flow was chosen historically, so either verdict remains an association.

## Report model

The JSON root requires `units`, `comparisons`, `limitations`, `unvalidated`.
This is the consumed subset, not a complete schema for obs reports. Extra upstream
fields are not interpreted and this reader does not validate every nested value.

| Field | Meaning and consumed values |
| --- | --- |
| units | List with one row per canonical task |
| comparisons | Comparison rows; only factor skill:flow and measure m4_defective enter this case |
| limitations | Object; its values are printed beside local limitations |
| unvalidated.measures | Object: absent m4 clears the evidence gate; m4: E2 holds it; other m4 values are rejected |
| unit.task | String task key; duplicates rejected |
| unit.stratum | Object with project, size, complexity, process, artifact; the five values form the stratum key |
| unit.factors | Factor-credit object, including optional skill:flow, harness, model credits |
| credit.state / values | String state and value list; attributed flow requires exactly one boolean. Known unattributed states include incomplete, mixed, several, unknown; a missing flow credit is unknown/[] |
| unit.defects / changes / extensions / reopens | Nonnegative integer counts, not booleans |
| unit.output_tokens | Nonnegative integer or null |
| unit.links | List of evidence links; positive defects require a link whose kind is defect; defect evidence values are printed as recorded/inferred coverage |
| comparison.factor / measure | String identifiers |
| comparison.stratum | Same five-key stratum object |
| comparison.units / unassigned | Counts which must equal the recount from unit rows |
| comparison.cells | Value cells with value, n, sum: flow boolean, attributed population, defective tasks; n>0 cells must equal the recount |
| comparison.suppressed | Boolean; true exactly when a nonempty suppressed_reason is present |
| comparison.suppressed_reason | null or nonempty string; unvalidated:E2 requires the measure-level gate |

Every present flow value must be boolean or null. A nonempty all-null list is
rejected; an unknown credit can carry a known value beside null, such as
`[true, null]`. Attributed still requires exactly one boolean.
Unknown/several flow credits remain unassigned even with a known value, and empty
values are unassigned. Only attributed
boolean values contribute to scored n and sum; a defective task contributes one
to sum regardless of its defect count. Comparison/task stratum sets, totals,
unassigned counts and positive cells must agree exactly. Duplicate comparison
strata, duplicate tasks and contradictory suppression are errors.

## Decision rule

1. Validate and recount first. While E2 holds, return `insufficient: unvalidated`.
   Eligible tables suppressed only for E2 are shown as provisional; neither an
   empty cohort nor another coverage suppression can bypass this evidence gate.
2. Omit other suppressed strata and strata missing either attributed arm. Name
   each exclusion reason. Require at least 10 tasks in each arm across entering
   strata; otherwise return `insufficient: too few`.
3. Within each stratum condition on margins and use the hypergeometric distribution
   of flow-arm defective tasks. Convolve these distributions and sum probabilities
   at or above the observed total: a one-sided exact conditional test of odds ratio 1.
4. With p<0.1, return `regression`; otherwise `no-regression-detected`. Report
   Mantel–Haenszel common odds ratio beside the counts. No detected regression is
   not equivalence or evidence of a benefit.

E2 is the producer's defect-evidence validation gate, not permission for this
consumer to declare the evidence validated. The recorded validation criterion
requires defect precision with Wilson lower bound ≥0.7 and recall assessment of
recorded concerns; the reader trusts the supplied gate state and cannot establish
that work from counts alone.

## Read the output

The first line is the verdict. The second contains defective/population counts
for flow and no flow, entering/total strata, p and odds ratio. Further lines show
strata and exclusion reasons, flow × harness × model, change/extension/reopen
counts, defective task ids, evidence/authorship coverage, and token median/total/
missing counts. Those conditions and costs are shown, not scored.

Retain limitations alongside the verdict: cohort attribution is not execution
attribution; historical assignment is not randomized; exposure and follow-up
quality come from the producer. A run with insufficient evidence checks the
pipeline, not the effectiveness of flow.

Token cost summaries show the observed median and total. A total based on only
some units is labelled partial, and a group with no readings shows unavailable
values.

## Cases and evidence

`evals/cases/` contains case definitions in obs's `eval-case` 1 TOML frontmatter
format (defined in obs's docs/evals.md), checked with `obs eval check`. Each case
declares its subject versions, inputs, expected value and judge; recorded results
live as verdicts in obs's private eval ledger (`obs eval record`, `obs eval list`)
rather than inside case files. Graph/note cases can use shipped public fixtures.
Historical session cases require their original session/task/index inputs and
refer to the subject's historical checkout, not necessarily today's paths. A case
definition is not proof that those private inputs ship here. Use the case's named
version and input access limits when interpreting it.

The cohort and trial cases retain their fixed hypotheses and conditions;
individual past run logs and `eval-run` captures live in private records. With an
internal tracker, `tasks where` locates that records home. No private history is
required to run this reader on a supplied synthetic or independently produced
report.

## Diagnose failures

Exit 0 includes every well-formed verdict, including insufficient. Exit 2 means
malformed JSON/input or disagreement between rows; inspect stderr, restore the
missing task rows (`--units`) or regenerate a consistent report. Do not repair
counts by dropping inconvenient units. Empty valid reports can be insufficient.
The E2 status, suppression and sample-size checks explain insufficient results;
they are not tool errors and should not be silently removed.
