# Trial identity: the contract between the census and obs's report

Type: standard; document types 1. This is version 1 of the identity rules for
trial census producers and obs outcome-report producers. It holds for every
trial and task's whole life, including renames. The [trial protocol](../docs/trials.md)
defines assignment and verdicts; the [outcome guide](../docs/outcomes.md) explains
the historical comparison.

1. **Join key.** A census member and an obs outcome row for the same task carry the same
   `task` string: the canonical id, as `tasks resolve` gives it on the host and day the
   input is produced. The two inputs to one verdict are produced together; a stored census
   or report is never joined against one produced across a rename.
2. **Project value.** Where either carries a project (the census stratum, obs's project
   column and stratum), it is the live prefix of that canonical id. A project is never split
   into its old and new prefix in one input.
3. **One row per task.** obs's report holds at most one row per task, under its canonical
   id, however many prefixes the task's history used. trial-verdict refuses a duplicate key
   but cannot see one task under two spellings; obs's own test over a renamed copy proves it.
4. **Trial id stays inside flows.** The id spelled with the prefix the trial file lists is
   the arm function's input. It appears in `trial:` and `arm:` notes and in each census
   unit's `unit` field, and nowhere obs reads.

## Versions

- **1 — 2026-11-05:** Codifies the existing four shared identity rules in a current
  public standard. No identity, assignment, output field or wire version changes.
