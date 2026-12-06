### Closing sequence

`<f>` is `flow-state fingerprint` when verification ran: the working tree with
uncommitted edits, minus `tasks/`, `docs/specs/`, `docs/plans/` (linked or
detached: minus nothing); a dirty submodule refuses.

1. Verify; any fix moves `<f>`, so rerun until the checks pass on the tree you will land.
2. Derive the gate. `~/.agents/bin/flow-state <id>` must say `verified (…)`;
   `inconsistent` exits 3, a changed tree says `implementing (… changed)`.
3. Retro: `tasks note <id> "retro: [<step>] <pattern> — <observable effect>"`.
4. Stage what lands; require `fingerprint --index` = `fingerprint` = `<f>`
   (a half-staged file fails here: fix it before closing anything).
5. `tasks done <id> "…"`; stage the `tasks/` change (linked: in the overlay).
6. One commit of code and every `tasks/` change from 2–5 (linked: code, then overlay).
7. `~/.agents/bin/flow-state fingerprint --head` must equal `<f>`.
8. Keep each `Ruling:` (with `Why:`, `Cost:`) and `minor (deferred)` line in
   the record, then release the worktree under the global Git rules and the
   retained-item check. A step child in its parent's worktree releases
   nothing: the parent keeps it until its own close.

Detached: after 4, commit the code, require step 7, then run `tasks done`.

Earlier commits are fine: the review reads the range at `<f>`; nothing covered
may change between steps 1 and 6.

If the commit or head check fails, follow the recovery instructions under the
back edge from **closed** in `SKILL.md`, including when the commit failed
before `tasks done`.
