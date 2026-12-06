# Front door for tests. Copy to the project root and fill in the three commands below.
# Inner loop: `just test-one <runner args>` on the test at hand, `just test-fast`
# (affected-only) before committing. Full suite: `just test`.
# Gates: `just check` at pre-commit; `just gate` is check and the suite together.
# The git hooks call `hook-pre-commit` and `hook-pre-push` instead. Each times its hygiene
# under its own target, and the push hook then calls `test` (or `test-fast`), which records
# its own run. The shared test execution policy (ops docs/test-execution-policy.md) decides
# whether those broad targets run; `just test-full` always runs the suite.
# Adoption: copy templates/githooks/ to .githooks/ and run
# `git config core.hooksPath .githooks`; append templates/gitignore to .gitignore so the
# fallback log directory `.tt/` is never committed; vendor ops bin/tt as tools/tt and ops
# bin/ops-check as tools/ops-check; vendor ops bin/ops-docs as tools/ops-docs and copy templates/identity.toml, templates/README.md, and templates/AGENTS.md (contract: ops docs/project-guides.md). The check command runs ops-check first: the shared
# hygiene checks (doc references exist, no Dropbox conflicted copies) in milliseconds.
# Every recipe runs through the vendored timing wrapper so the run is recorded. The
# wrapper counts tests from stdout; if the runner reports on stderr (python unittest
# does), end that command with `2>&1`.
# Contract: ops docs/test-execution-policy.md and docs/tooling.md.
# Recipe lines are not echoed: the wrapper records every command it runs, `tasks check`
# is silent when clean, and a clean commit should print nothing. `just --verbose` shows them.
set quiet
set positional-arguments

tt := "python3 tools/tt"

# The three commands, each written once. Recipes and hooks all run these, so a hook can
# never drift from the gate it is supposed to be. Avoid single quotes inside them.
# With no affected-only mechanism, set fast_cmd to the same command as test_cmd and say
# so here; the target must always exist and the report shows the gap as equal durations.
# Both test directories run: fast and full are the same run, and the push
# gate selects nothing. `-rs` names the reason for every skipped test, so a hosted run's
# coverage can be read from its log; it prints nothing when no test is skipped. The check compiles the nine tools, which have no .py extension,
# and runs flow-graph check on the task graph and on the flow directory flow/discuss.
fast_cmd := "PYTHONPATH=src python3 -m pytest bin tests -q -rs"
test_cmd := "PYTHONPATH=src python3 -m pytest bin tests -q -rs"
check_cmd := "python3 tools/ops-check && python3 tools/ops-docs check && tasks check && python3 -m py_compile bin/flow-state bin/flow-outcome-verdict bin/retros bin/trial-arm bin/trial-verdict bin/flow-graph bin/flow-gate bin/review-effort bin/review && python3 bin/flow-graph check --flow skills/flow && python3 bin/flow-graph check --flow flow/discuss"

# Staged paths that cannot change the code checks' verdict: a commit staging only these
# runs docs_check_cmd instead of check_cmd. fnmatch globs, `*` crossing `/`. Narrow it
# when docs/ holds executable examples, fixtures, or anything a test reads; set it to
# "" to always run the full check.
# evals/ is classified as documentation, though test_trial_arm reads evals/trials/; the docs path is safe
# only because check_cmd runs no tests and CI runs the full suite on every pushed branch
# (a push the CI does not cover warns that no suite runs for it). flow/ is not here:
# flow/gate-notes.jsonl is the corpus the tests read, so a change to it takes the full check.
# `*.md` does match the fragments and rendered skill under flow/discuss/, so the docs check
# also checks both flow directories: prose edited without refresh-steps and skill fails here.
docs_paths := "*.md docs/* tasks/* evals/*"
docs_check_cmd := "python3 tools/ops-check && python3 tools/ops-docs check && tasks check && python3 bin/flow-graph check --flow skills/flow && python3 bin/flow-graph check --flow flow/discuss"

# Remote refs whose push makes CI run the full suite (test_cmd or its equivalent), as
# space-separated fnmatch globs: "refs/heads/main", or "refs/heads/*" when CI runs it on
# every branch push. fnmatch's * crosses /, so "refs/heads/*" matches what Actions
# writes as branches: ['**'] (or no branch filter); Actions' ['*'] skips feature/x.
# Leave "" when CI runs no full suite on push: a workflow that runs a subset, or only on
# a schedule or on pull requests, covers no ref. A push takes the shortened gate only
# when CI covers every ref in it.
ci_suite_refs := "refs/heads/*"

# The fresh root flows was published from; the history before it is private (branch
# private-main, remote legacy). Every pushed commit must descend from it alone
# (scripts/lineage_guard.py).
public_root := "5abebac7f973ee5865cce4a0613f106bd5bd0bc3"

# The remote whose pushes CI runs for: a push to any other remote (a mirror, a fork)
# takes the full gate.
ci_remote := "origin"

# The runner with no selection of its own: `test-one` appends the caller's arguments,
# each one intact, and nothing else; do not end it with `2>&1` (the recipe does). Which
# forms work is the runner's business (pytest: a path, path::name, -k expr; vitest: a
# filename filter, -t "<name>"); name them in AGENTS.md under Gates.
one_cmd := "PYTHONPATH=src python3 -m pytest"

# What a fresh checkout or worktree needs before the suite can run: dependency installs
# (npm ci, uv sync) and any gitignored inputs the tests read, hydrated from the main
# checkout or a store. Idempotent; safe to rerun. The worktree convention runs it right
# after `git worktree add`, so a suite that fails before `just setup` is an unhydrated
# tree, not a bug. Recorded like the gates, because setup that recurs is a cost.
# Start with `just work-link` naming the directories this project generates
# (.venv, target; never node_modules), then install. In a Dropbox checkout,
# finish each install that creates a directory work-link does not cover
# (node_modules, caches) with the native ignore command on it, e.g.
# `npm ci && attr -s com.dropbox.ignored -V 1 node_modules`. Reapply after
# installation: package managers can replace the directory and lose its
# attribute. Build output (dist, build, .svelte-kit) is the same case: a build
# that removes its output directory ends by marking the new one, and one that
# can empty the directory instead keeps the attribute. Dots' dropbox-ignore-flux
# catches both kinds only every two hours. Use explicit, audited paths; never
# ignore source parents. Linux needs attr installed. Attribute failures must
# fail setup, not be swallowed.
# Nothing to install yet; the worktree storage link is all a fresh checkout needs.
setup_cmd := "just work-link .worktrees"

# Affected-only: the inner loop.
test-fast:
    {{tt}} test-fast -- sh -c '{{fast_cmd}}'

# One file, one test, or a filter, while working on it. Needs at least one argument;
# the whole suite is `test`. The sh -c string never holds the arguments, so quotes, $
# and globs in them reach the runner untouched. stderr is folded in because the
# arguments come last, so one_cmd cannot end with `2>&1` itself, and runners such as
# unittest print their summary there.
test-one +args:
    {{tt}} test-one -- sh -c '{{one_cmd}} "$@" 2>&1' test-one "$@"

# The full suite.
test:
    {{tt}} test -- sh -c '{{test_cmd}}'

# The full suite whatever the policy says. Untimed itself: it records one inner `test` row.
test-full:
    TT_FORCE=1 just test

# Seconds, not minutes: shared hygiene, tasks check, and the tools' syntax. flows has no
# lint or typecheck, so there is no broad check-code target.
check-hygiene:
    {{tt}} check-hygiene -- sh -c '{{check_cmd}}'

check: check-hygiene

gate: check test

# Regenerate identity regions in README.md and AGENTS.md, and the README status region,
# from identity.toml and the tracker. The only thing that edits those regions; `check`
# refuses a commit while they are out of date.
docs:
    {{tt}} docs -- python3 tools/ops-docs write

# Ask work-link to put the named generated directories (.venv, target; never
# node_modules) off the synced tree behind in-tree links. Absent command: this machine
# has no dotfiles, entries stay in-tree, exit 0. Present: its own exit status,
# so unavailable storage fails setup instead of rebuilding in-tree.
work-link *names:
    {{tt}} work-link -- sh -c 'if command -v work-link >/dev/null; then work-link --ensure {{names}}; fi'

# Make this checkout runnable. Run once after `git worktree add`; rerun after a
# dependency change.
setup:
    {{tt}} setup -- sh -c '{{setup_cmd}}'

# What the pre-commit hook runs: `check`'s command under its own hook target.
hook-pre-commit:
    {{tt}} hook-pre-commit -- sh -c '{{check_cmd}}'

# What the pre-commit hook runs when every staged path is in docs_paths.
hook-pre-commit-docs:
    {{tt}} hook-pre-commit-docs -- sh -c '{{docs_check_cmd}}'

# What the pre-push hook runs. The hook timer covers hygiene only; `test` records its own
# decision. Before the split this target timed hygiene and the suite together, so its
# earlier timing series is not comparable with the later one.
hook-pre-push:
    python3 scripts/lineage_guard.py {{public_root}}
    {{tt}} hook-pre-push -- sh -c '{{check_cmd}}'
    just test

# What the pre-push hook runs when CI runs the full suite for every pushed ref.
hook-pre-push-fast:
    python3 scripts/lineage_guard.py {{public_root}}
    {{tt}} hook-pre-push-fast -- sh -c '{{check_cmd}}'
    just test-fast
