### Authoring the implementation plan (`designed → planned`)

- **Structure and contracts:** Write the plan at `docs/plans/YYYY-MM-DD-<topic>-plan.md` with `Goal`, `Architecture`, `Tech Stack`, `Spec` (path, commit, sha256), `Global Constraints`, `Review Focus` (top 5 uncovered failure modes pinned to tasks), and `### Task N:` headings. Each `### Task N:` carries `Files`, `Interfaces` (`Consumes`/`Produces`), `Footprint` (`Touches`/`Needs`), `Outcome Contract` (`intended_outcome`, `produced_artifact`, `expected_effect`, `verification_receipt`), and bite-sized TDD steps (`Write failing test -> Verify fail -> Implement -> Verify pass -> Commit`). Never use file-count caps or file-operation atomicity as task boundaries, and avoid full-program code transcripts.
- **Closure Boundary Check and Residual Scope Accounting:** Ensure the delivery task can close on repository/records checks and fresh-context review without holding a worktree open across an unbounded phone/service/trial wait. Split live external qualification or global host/skill activation into separate dependent tasks (`tasks add` + `tasks dep`) and include a **Residual Scope Accounting** table placing every spec slice into `delivered_here`, `transferred_to_open_task`, `deferred_by_ruling`, or `dropped_by_user`.
- **Plan Reviewer and step children:** Run a fresh-context Plan Reviewer subagent on the frozen plan revision. It publishes `review: plan round 1` with `<flows-root>/bin/review record <id> <file>`; read it with `review show <id> --kind plan`, and if it could not record, record its JSON yourself with `--fallback-for <harness>:<session>` before acting on it. Read **Planned parent and children** in `nodes/planned.md` for the required fields and scope brief, then file one scoped child per `### Task N:` (`tasks add ... --parent <id> --plan <plan> --step "Task N: <title>" --process direct` + `gate: scoped — step of <parent> plan`). Pass the full heading text to `--step` with the Markdown heading markers omitted. Run `tasks check` and require it clean once the children are filed. Then link `tasks edit <id> --plan ...` and post `flow-gate ask <id> planned --artifact <plan>` with a 1-line execution-mode recommendation (subagent-driven vs. inline).

### Plan Reviewer Subagent Prompt

Fill `<PLAN_REPO>` with `records` (the default) or the code checkout directory that holds the plan, `<PLAN_REPO_PATH>` its path from that repository's Git root (`<prefix>/docs/plans/...` in a shared records repository), and `<PLAN_COMMIT>` and `<PLAN_SHA256>` the frozen revision's full commit and byte hash. Fill `<SPEC_REPO>`, `<SPEC_REPO_PATH>` and `<SPEC_COMMIT>` the same way for the approved spec.

```text
You are reviewing a frozen implementation plan against its approved design specification, for task <TASK_ID>.
Read the spec at <SPEC_PATH> (<SPEC_REV>) and the plan at <PLAN_PATH> (<PLAN_REV>).

Check:
1. Spec Coverage & Residual Scope Accounting: Every spec requirement is either implemented in a task or accounted for in the Closure Boundary Check / Residual Scope Accounting table.
2. Right-Sized Tasks & TDD Steps: Each `### Task N:` has `Files`, `Interfaces`, `Footprint` (`Touches`/`Needs`), `Outcome Contract`, and `RED -> GREEN` verification steps without placeholder text.
3. Interface & Hash Consistency: Function signatures, schema fields, regexes, and canonical JSON digests agree across tasks and match the spec.
4. Review Focus: The plan's `Review Focus` names concrete failure modes and pins each to a test in an owning task.
5. Beyond the text: Probe each rule against the code it lands in, including neighbouring files the plan does not list, and check that each phase is failure-atomic (a failure partway leaves a state the next run can recover from).

Write your review as JSON outside the reviewed checkout in the submitted shape of <FLOWS_ROOT>/flow/schemas/review-record.schema.json (`artifact` `{"kind": "plan", "ref": {"repo": "<PLAN_REPO>", "commit": "<PLAN_COMMIT>", "path": "<PLAN_REPO_PATH>", "sha256": "<PLAN_SHA256>"}}`; `basis` `[{"label": "approved spec", "repo": "<SPEC_REPO>", "commit": "<SPEC_COMMIT>", "path": "<SPEC_REPO_PATH>"}]`; findings with severity critical|important|minor and kind defect|decision; `verdict`, `summary`, `prior` (empty on a first round, else the earlier rounds' findings rechecked), `consequences`, `limits` naming what you did not read or run; omit `round`, `reviewer`, `recorded`, `input_sha256`, `repository`, `blob`). As your last step run `<FLOWS_ROOT>/bin/review record <TASK_ID> <JSON_PATH>` from <CHECKOUT_ABS_PATH>; end with the handoff it prints. If it cannot run, return the saved JSON's path, your `<harness>:<session>`, and why.
```

Use **Human gates through the inbox** in `nodes/scoped.md` to post the plan
question and take the answer.
