+++
schema = 1
kind = "eval-case"
id = "flow-trial-1-delivery"
title = "Effect of flow on clean delivery of work items, by randomized arm"
source = ["tack-7d9375", "obs-00809f"]

[subject]
kind = "flow"
name = "flow skill (skills/flow/SKILL.md), trial flow-trial-1"
version = ["trial flow-trial-1", "enroll 2026-10-05..2026-11-19"]

[[inputs]]
kind = "query"
ref = "bin/trial-arm census flow-trial-1"

[[inputs]]
kind = "query"
ref = "obs --json outcomes report --since 2026-10-05 --until 2026-12-31 --cohort --units"

[expected]
type = "choice"
claim = "the intention-to-treat comparison of delivered clean, flow on against flow off, over every enrolled unit, read by the rule in docs/trials.md#outcome-inputs-and-verdict"
choices = ["flow-better", "no-difference-detected", "flow-worse"]
value = "no-difference-detected"

[judge]
kind = "check"
command = "bin/trial-arm census flow-trial-1 > <tmp> && obs --json outcomes report --since 2026-10-05 --until 2026-12-31 --cohort --units | bin/trial-verdict evals/trials/flow-trial-1.md --census <tmp>"
cwd = "flows checkout"
pass = "prints no-difference-detected"
+++

The randomized counterpart of flow-defects-after-close. Work items in tack and obs
whose earliest start falls between 2026-10-05 and 2026-11-19 were assigned flow on or
off by a hash of their root id. The case compares, over every enrolled unit, the share
delivered clean: the root first closed `done` by 2026-12-31, and no member drew a
defect in the 30 days after its own first close. `expected` is the null hypothesis,
stated before any data. Either direction is a finding. `obs` here is
`<obs-checkout>/bin/obs`: the judge runs in the flows checkout, where a bare `bin/obs`
does not resolve.

The rule is read once, on or after 2027-02-06. Earlier runs print
`insufficient: before read date` and compute nothing. Two limits travel with every
verdict: a unit that flow's gates stop on purpose counts against flow, and defects are
watched only after first closes.
