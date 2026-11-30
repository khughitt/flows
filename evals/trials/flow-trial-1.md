---
id: flow-trial-1
factor: flow
arms: ["on", "off"]
projects: [tack, obs]
enroll: 2026-10-05..2026-11-19
close_by: 2026-12-31
follow_up_to: 2027-01-30
read_on: 2027-02-06
source: [tack-7d9375]
---

Flow on or off, assigned at random to work items in tack and obs. The design is
docs/specs/2026-10-02-flow-trial-design.md; this file is frozen from 2026-10-05.

- Unit: a task's work item, found by climbing its parents while the parent has
  `process` set (§4). One arm per unit, `sha256("flow-trial-1:<root>")[0] & 1`.
- Sessions run `~/.agents/bin/trial-arm <id>` after `tasks start` and follow it (the
  global rule in AGENTS.md, "Trials").
- Watch compliance with `trial-arm status flow-trial-1`. Halt when compliance falls below
  0.8 in either arm once each arm has 15 assessable units (§7).
- Material changes to flow that halt the trial: a gate added, removed or renamed, or a
  change to who judges a gate. Wording edits do not.

## Stop events

- 2026-11-19: user halt (authorized 2026-11-08 as "Halt at 105/arm"; applied today by the
  user's choice, after both arms had passed 105). Reason: tooling and prompts outside flow
  keep evolving and may not reach both arms uniformly, and the trial gates other work.
  Enrolled at the halt check: on 168, off 151. No outcome was read. Offset -10 days.
