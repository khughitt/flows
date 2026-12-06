If closing step 7 fails, or the commit fails for a reason needing a covered change: if
`tasks done` ran, `tasks edit <id> --status todo` and `tasks start <id>`; record
`gate: implementing — reopened: commit <sha> landed tree:<g>, verified tree:<f>`
or `gate: implementing — reopened: commit failed: <reason>, verified tree:<f>`,
and restart the closing sequence in `nodes/verified.md` at step 1. A failure outside the covered tree (signing, a hook's own
dependency) retries step 6 without reopening, once `fingerprint` still reads
`<f>`. A failed overlay commit after the code commit is retried alone, a
`tasks check` fix to its record included.
