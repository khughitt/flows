+++
schema = 1
kind = "eval-case"
id = "flow-trial-1-implementation-audit"
title = "Consequential implementation gaps detected at delivery, by assigned flow arm"
source = ["flows-73b54f", "obs-ff0748", "obs-121693"]
[subject]
kind = "flow"
name = "flow-trial-1"
version = ["enroll 2026-10-05..2026-11-19"]
[[inputs]]
kind = "query"
ref = "bin/trial-arm census flow-trial-1"
[[inputs]]
kind = "fixture"
ref = "Frozen masked packets, first-reader reports and checked evidence for the selected units, indexed by the private audit report"
[expected]
type = "score"
value = 0
claim = "Reference difference of zero percentage points in the proportion of delivered implementation units with a confirmed consequential first-reader finding"
rubric = "100 times the on proportion minus the off proportion, using the scoring and missingness rules below"
[judge]
kind = "question"
question = "What is the observed difference under the registered first-reader procedure?"
+++

# Reading implementation quality at delivery

Does a PR-style review of the landed work find that an implementation missed what was asked? The second outcome measures how often that review finds at least one consequential gap. One for the whole unit means a parent with many children gets the same weight as a direct task. Positive differences mean the reader found gaps more often under flow. Zero is a reference value. The analysis is descriptive, with no hypothesis test, alpha, success threshold or early claim about the trial verdict.

## When the records open

Freeze this case in flows before examining any trial implementation or selecting units. Obtain human approval of the design and execution plan. The data custodian may check delivery metadata alone. Start once every enrolled root has first closed done, or at the end of 2026-12-31 UTC, whichever comes first. Dropped and shelved roots without a first done wait for the calendar cutoff. The snapshot cutoff is the latest first close for early completion, otherwise the end of that UTC day. Save the census, cutoff, snapshot time, code and records revisions, and canonical unit membership and arm using the trial's published id mapping. Evaluate first closes as of the cutoff. Record late decisions, moves, overrides and source gaps without reassigning units. Stop on incomplete census coverage.

The custodian keeps the arm key private until the checked scores are locked. Run neither the primary outcome query nor its judge. The separate delivered-clean case has its own one-time read on or after 2027-02-06. Hold audit discoveries in a private report through 2027-01-30 UTC. No concerns, reopens, fixes or other audit-triggered signals on the original records during that window. Afterward check for independently surfaced work, link or file authorized follow-ups, label sweep-discovered and identify the audit as source.

## Who gets a packet

Count all enrolled roots and roots first delivered by the cutoff in each assigned arm. Report undelivered separately, with zero implementation-quality observations for them. Within delivered roots, eligibility requires that the approved scope called for adding or changing executable code, configuration, scripts or automated tests in at least one repository. Mixed units qualify. Pure reports, prose, routine runs or decisions fall outside this code review. Judge eligibility from intent, including descendants, before examining the delivery diff. Missing code for a promised feature can be a finding. A missing source of intent is recorded as unknown eligibility, with its count and reason.

Within each arm sort delivered roots by ascending SHA-256 hex of the UTF-8 string `flows-73b54f/draw/1/<canonical-root>`, ties by canonical id. Screen in order until the first 12 eligible roots, or exhaust the arm. Keep a dated screening log with every rejection and unknown. Freeze both selections before releasing any packet. Resume interrupted screening from its dated log at the next unscreened rank. If either arm has fewer than 12 eligible roots and unscreened candidates remain at final stop, report screening coverage and an insufficient result. In this rule an exhausted frame with fewer than 12 is complete. No replacement for missing or inconclusive packets after admission. Record project, direct/planned, size and member count for selected units so imbalances are visible. Report any available recorded implementation harness, model and effort as descriptive balance and missingness, after scoring. Coverage of all delivered code work depends on the eligibility evidence.

Use two independent reader configurations from the unmetered interactive harnesses (Claude Code Opus and Codex GPT, exact available model versions, comparable effort and isolation frozen in the execution plan). Within each arm alternate the primary reader by selected draw rank, starting with Claude. For overlap take ranks 1, 6 and 9 when present. The other reader independently reviews the same packet. Collect at most 24 primary and six overlap reports. Keep packets and submission order arm-neutral, mix the two arms by a separate hash of the same canonical id with domain `flows-73b54f/order/1/`, and omit draw ranks. Readers get fresh isolated contexts, no prior involvement, task-store access, network, history or other reader's results. Verify isolation with an outside-packet canary using the pilot procedure. Record possible arm disclosures and the reader's post-read guess with reason. Report compromised reads separately.

## What the reader sees

A custodian traces each root and its trial members to the person's request, amendments, task bodies, accepted requirements and contemporaneous rules. Distinguish quoted intent, agent interpretation and unavailable intent. A direct task is judged against its actual request and obligations. Include a masked requirement list and neutral copies of binding spec or plan sections when present. Strip gate names, arm labels, author and model names, task ids, review results, disposition notes, later fixes and identifiable commit headers from reader copies. Preserve operative requirements, even if the text might let a reader infer process. Document redactions and residual clues in the private manifest.

Pin base and landed revision per component as of root first delivery. Exclude unrelated commits and later repairs. Include a sanitized diff and files at landing, child bodies, dependency landings, relevant cross-repository call sites and attributable external deliverables or redacted contemporaneous observations. Record provenance, revisions, missing material, inaccessible outputs and any diff attribution uncertainty. A fresh reader checks each leaf against its obligations, then checks the assembled path across boundaries against the root request. Keep a cross-reference from each finding to the leaf and root. Deduplicate a shared cause across children. The custodian marks a packet ready only after checking scope coverage, masking and revision provenance. An unavailable component stays explicitly unknown.

## Findings and confirmation

For each issue give the requirement, file/location, evidence, affected user or operation, consequence and class (gap, intent drift, unnecessary work or contradicted claim). “None found” is valid. Calibration uses synthetic examples before any trial read. High severity blocks a promised ordinary operation or risks substantial harm, such as losing a saved edit or omitting the sole requested output. Medium has a concrete limited consequence, such as dropping a supported optional field or documenting an invocation that fails for a supported input. Low has little demonstrated effect, such as a spelling error or redundant assertion. Speculative risk alone does not reach medium.

A separate checker masked to arm verifies every item against the pinned landed evidence and contemporaneous contract. Record confirmed, contradicted or unresolved with a reason, original and checked severity, and whether the issue predates the work. A pre-existing issue counts only when repairing it was an obligation or the change introduced the affected path. Reconcile duplicate reports by shared cause and affected behavior. Lock primary-only adjudications before opening the overlap reports. Later repairs and prior reviews may establish persistence or prior discovery only after scores are locked. Checking omissions against external or missing materials requires positive evidence of what the task owed and what landed. Record unknown when the attribution cannot be settled.

## Scoring and what the number means

For each selected unit score 1 if its primary read has a confirmed, attributable high or medium finding. Score 0 if the primary read covers the obligations and there is no qualifying finding or unresolved item that could qualify. Otherwise score unknown, including a missing read or materially incomplete packet. Treat a demonstrated disclosure of arm or prior verdict to the primary reader as an unknown score. Keep the reason. Combine the leaf and root at this point only. One finding or ten gives the same score. This measures detected gaps in delivered implementation work, conditional on delivery and eligibility.

Report by arm the selected count n, positives y, negatives, unknowns u and reason, plus y/(n−u) among assessed units. Report the score difference on assessed units and a descriptive 95% Newcombe interval from the two Wilson score intervals (method 10, independent proportions, z = 1.96, without continuity or finite-population correction). When an arm has no assessed unit, return insufficient. For missing scores show the possible full-sample rate range [y/n,(y+u)/n] in each arm and subtract opposite endpoints for the difference. With 12 per arm even one unit moves a complete arm rate by 8.3 percentage points. Include overlap counts, matched findings, extra confirmed consequential findings and units whose flag changed with either reader, separately from the registered score. Discuss reader sensitivity, residual masking, post-assignment selection, imprecision and coverage. No claim about the causal effect among all assigned units.

## Effort and outputs

The six-unit manual pilot used 2.3–8.0 reader-minutes per read, about 20 agent-minutes to assemble six packets and 25 to check 62 distinct items. Thirty reads at the observed range give 69–240 reader-minutes. At the pilot's per-unit rates another 80 minutes assemble and 100 check 24 units. Allow roughly 4–7 total person/agent-hours across these activities before frame screening, masking checks and reporting. Nested units can take longer. Record actual times by phase and unfinished coverage. One read per unit minimizes effort but gives no estimate of incremental findings. Double-reading all units costs 18 extra reads over the proposed overlap. A census at the stop event's 319 enrolled roots would greatly enlarge the work.

Use the existing manual packet and checking procedure. Only routes with zero incremental charge qualify. Spend authorization is unset. No API batch, paid fallback, new runner or unattended service is part of this design. Before execution the plan fixes reader identities, isolation, custody, resumption, and bounded phase times from a non-trial rehearsal. If a phase expires, retain completed evidence and report coverage. The screening stop above governs until both selections are fixed. Thereafter apply the scoring rule to incomplete reads and checks. Keep the key, packet manifests, raw reads, checker decisions and immutable score table private. The result goes to the private audit report referenced by the task. Public case validation uses `obs eval check` without executing the judge.
