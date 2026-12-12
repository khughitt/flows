Watch each new test fail (RED) for the expected reason before the code
(GREEN). Break the behaviour on the branch, never through a stash (that runs
against the base), and keep the RED output; note each targeted break (what
you broke, the command, the failure) when it runs, since a reviewer judges
only what the record shows. Code that reads a live store sweeps the real
store; record the count. When the change leaves the store's parsing unchanged
and a full sweep would be long, a sample serves: recent records plus every
record shape the change reads; record its size and why it suffices. For
planned parents and their children, read `nodes/planned.md`.

Use the native reviewer by default. Band serves only an operator-designated
attended occurrence, under `review dispatch` in `docs/flow-machine.md`; resolve
its receipt and drain before the gate. Protected trials dispatch directly.

### The verified gate from review records

Run the registered flows root's `bin/review` by path from the worktree;
`docs/flow-machine.md` there (**Review records and decisions**) has the JSON
and failure contract. First read `review show <id> --kind impl` and the notes:
active rounds follow the last gate note. Resolve an incomplete record before a
new round; finish an earlier-procedure window under that procedure.

1. **Prepare.** Before dispatching the reviewer, run
   `git merge-base --is-ancestor <base> HEAD` against the base branch tip.
   If it has moved ahead, merge it into the task branch without rebasing.
   Make the final wording and formatting pass, settle every case a test
   names, and sweep both the change and its neighbours for any pattern you
   fixed in one place: each left for the reviewer buys a round. For direct
   work, record 3–5 task-specific failure modes or boundary inputs in Review
   Focus before verification and pin a test to each. When the stochastic
   probe applies (below), run it next, on the tree the review will read, and
   kill its survivors there: their tests then land in the reviewed tree,
   while a probe run after an accepted review turns each kill into covered
   change that needs another round. Then rerun the checks on the tree you
   will gate.
2. **Review.** Give the reviewer (prompt below) the `fingerprint` tree. It
   publishes its round with `<flows-root>/bin/review record <id> <file>`
   before you act (else record its JSON with `--fallback-for
   <harness>:<session>`). Under Claude Code a reviewer subagent shares your
   session: its brief replaces the prompt's last step with returning its JSON
   path, and you record each round with `--fallback-for
   claude-code:<agentId>`, the id its Agent result gives
   (`docs/flow-machine.md`, **Claude Code reviewer subagents**).
3. **Correct.** The gate binds to the tree the latest review read, so any
   covered change after it, a minor fix included, needs a review of the new
   tree. Tests show a fix works; the re-review shows a reviewer read the
   gated tree. A fix in another project's repository is named by its commit
   under `secondary` in the disposition's `revision` and in the re-review's
   `artifact.ref` (`docs/flow-machine.md`, **Secondary repository revisions**).
   - *Early:* settle every finding before touching code. Important ones go into one
     RED → GREEN fix pass; a minor joins it or is deferred to an open owner.
     A disposition in task records alone needs no re-review. If covered
     content changed, one scoped re-review of the fix (prompt below) is the
     next round (a generated-output round below is separate and may follow it).
     A minor defect that re-review raises is deferred to an open
     owner (a follow-up task, recorded with `review decide`), even when its
     fix is one line: fixing it in place is covered change after the last
     allowed review. A minor decision it raises is settled under Decide. If the re-review leaves an important finding, or other
     covered change cannot wait for a follow-up, park `--waiting-on user
     --reason decision` with a recommendation.
   - *Supported, trial units:* up to 6 reviews (`review: impl round 1..6`); each round is
     one fix pass for its important findings and one scoped re-review; minors
     are `minor (deferred)` ledger lines with an owner. Round 6 still open:
     park `--waiting-on user --reason decision`.
   - *Generated output after review:* a tool whose run needs no accepted review
     first and can be redone (a generator, a formatter, a lockfile refresh)
     runs in Prepare, so the first review reads its output. A live tool that
     runs only after acceptance and approval, and commits its output into the
     covered tree, is followed by one generated-output re-review of that
     commit. Before the run, two things must be on record:
     - *Output paths:* every repository-relative path the tool writes in the
       covered tree. A new approval's pinned artifact names them. For an
       approval already given whose artifact lacks them, establish the paths
       without writing (the tool's dry run, its documentation, or the paths of
       its last output commit) and check that the source applies to this run;
       map each path to an output the approval's own words cover, and record
       the paths, their source and that mapping in a task note before the run.
       The note locates outputs the approval already grants; it grants nothing.
       If any path maps to no approved output, or the mapping is ambiguous, do
       not run: revise the artifact to name the paths and ask for approval on
       the new pin. If the paths cannot be established before the run, do not
       run: park `--waiting-on user --reason decision`.
     - *A review round for the output:* early stage, the generated-output
       round is separate from the one scoped re-review the stage allows, and
       may follow it. Supported and trial units, it counts within the six
       (`review: impl round 1..6`), so the round that accepted the tree to run
       on must be round 5 or earlier; when acceptance came in round 6, do not
       run and park `--waiting-on user --reason decision`, recommending one
       further round limited to the generated output over moving the live
       write to a follow-up task.

     The re-review is a corrective re-review using the existing reviewer
     prompt below with three additions to its brief: the tree the previous
     round read; the approval decision, its pinned artifact and the recorded
     paths with where they are recorded; and the instruction to check that the
     change since the previous tree touches only those paths, that the record
     of them precedes the commit, and that the content is what was approved
     (identifiers, counts, predecessor). A minor defect it raises is deferred
     to an open owner (a follow-up task, recorded with `review decide`), as
     for any scoped re-review; a minor decision is settled under Decide. An
     important finding cannot be fixed in place when the write is live: park
     `--waiting-on user --reason decision` with a recommendation.
4. **Decide.** `<flows-root>/bin/review decide <id> impl <round> <file>`
   (`flow/schemas/review-decisions.schema.json`): address critical and
   important findings, or settle a decision finding as `decided` with its
   choice; a deferred minor names its open owner; a user-decided
   finding records the person's own ruling, their words as the choice or the
   option id they name. A delegated decision or your reading of their words
   does not pass the gate.
   - *Ask.* A user-decided finding is its own `question` decision (`tasks
     decision open <id> --kind question --origin workflow --text
     "<question>"`): the finding's question and, when it has options, their
     ids. An approval's accept never rules a finding, and `decide` refuses a
     decision event that cites one. When the task also needs an approval,
     open both and ask them in one message, to be answered in one stop.
   - *Premise.* When the artifact to approve depends on the ruling, prepare
     it on a stated premise and name that premise in the approval's text:
     one of the finding's own options, or for a finding without options an
     answer to its question written out in full. When no premise can be
     stated, get the ruling first and prepare the artifact on it.
   - *Ruling.* A reply is the finding's ruling only when it answers the
     finding's question. An exact quote shows who said the words, not that
     they answer the finding. A reply about another subject leaves the
     question open: ask it again with the finding's question and options.
     Store the ruling before the acceptance, as the reply verbatim with
     nothing appended (the entry records who answered and when); a reply
     that is exactly an option id fixes the choice to that id.
   - *Hold.* The step the approval grants waits while a ruling its artifact
     depends on is missing or differs from the stated premise. A bare
     accept with the finding unanswered is stored, and the step waits for
     the ruling. A differing ruling, given with or after the accept, fails
     the premise. With the approval still open, do not store the accept:
     withdraw the approval with the reason, revise the artifact and open a
     new approval on the new pin. An approval already accepted (stored
     before the ruling, or answered from another surface) stays as recorded
     against its pin, since tasks withdraws only an open decision: note on
     the task that its premise failed and why, revise the artifact and open
     a new approval on the new pin. The step waits for that one.
   - *Record.* A human decision event that cites the question
     (`task_decision`; its `words` and `at` are the reply's text and time),
     then a `decided` disposition whose `choice` repeats the ruling's
     exactly: `decide` refuses a disposition that contradicts the decision
     in force and prints the choice to copy. Omit `revision` unless a
     correction in the tree answers the finding; without one the set
     records for an older round from any checkout.
5. **Derive.** It needs every active round's record and dispositions and a
   latest review on the current fingerprint:

       ~/.agents/bin/flow-gate verdict note <id> --checks "<commands and results, no semicolons or newlines>"

An early-stage planned step child that qualifies (`nodes/planned.md`, **Children's
verified gate**) instead closes on its checks with `--defer-review`; the
gate says `review: deferred to <parent-id>`, which is not a review.

### Stochastic probe (`stochastic-receipt`)

Run the probe in Prepare, before the first review is dispatched, on the tree
that review will read: each survivor's RED → GREEN test is covered change, and
made after a review it needs a further round. A corrective fix pass does not
rerun it: the fix's own RED → GREEN tests cover the guards it changes, and the
Prepare receipt stands.

For Python parser, state reducer, validator, CLI contract or store reader
changes, probe `if`/`elif` guards, single- or multi-line, in regular files in `<f>` (`ast_if_guard_disable_v2`).
Non-Python changes use targeted manual breaks.
`~/.agents/bin/flow-graph run-probe --task <id> --base <base-sha> --head-tree <f> --output <dir>/stochastic-receipt.json [--file <rel-path> ...] [--timeout-s <seconds>] [--uv-cache-dir DIR] -- <test-cmd>`
(defaults: k 3, 60 s, `$0.00`). Choose the narrowest focused command covering
the selected files, using a `-k` filter where it preserves coverage. Time one
run. Estimate (k + files + 1) times that run, files being the distinct files
of the selected candidates (one canary run each), plus headroom for setup and variation.
If the estimate exceeds 60 s, set `--timeout-s` to cover it. Name
the value in `--checks`; the receipt records `budget.max_seconds`.
Triage, then run `check-receipt <receipt>`. An empty pool is
`not-applicable`. Give equivalent or invalid mutants a rationale. Kill
`survived_behavior_change` with a new RED → GREEN test before advancing.
For `timeout` or `infra_error`, set `disposition` to `retried_narrower:` or
`deferred_with_reason:` before advancing. A `not_loaded` canary means the
check passed with a load failure planted. Put the copy's source first on the
import path, cover the file, or make the check fail on a load error.
In `--checks`, use a line such as `stochastic_probe 2/2 complete
(1 killed, 1 equivalent_or_redundant, pool e4c321dc)`.

The copy holds covered source. When the test recipe needs Git, registration
or ignored dependencies, launch it from the hydrated task worktree and pass
absolute test and import paths from the copy. Run the following as an external
script with `-- sh /path/to/wrapper.sh`. Substitute your worktree, project
prefix, import root and test file. The example uses the default probe cwd.
With `--cwd checks`, set `copy=$(cd .. && pwd)` instead. Use the appropriate
number of parents for a deeper `--cwd`.

```sh
set -eu
copy=$PWD
cd "/path/to/task-worktree"
where=$(tasks where --json)
prefix=$(printf '%s\n' "$where" | python3 -c '
import json, sys
project = json.load(sys.stdin)["project"] or {}
print(project.get("prefix", "") if project.get("registered") else "")
')
test "$prefix" = expected-prefix || {
    echo "Missing expected project registration in the probe HOME" >&2
    exit 4
}
export PYTHONPATH="$copy/src:$copy"
exec just test-one "$copy/tests/test_feature.py"
```

For a recipe like lore's that prepends its own `src`, replace the final
`exec` line with the following. This preserves the worktree justfile,
`tt test-one`, the dependency guard, locked interpreter, pytest flags and
JUnit destination. The replacement is scoped to this invocation.

```sh
test -x .venv/bin/python || { echo "Missing hydrated worktree .venv" >&2; exit 4; }
export PROBE_COPY_SRC="$copy/src"
one_cmd=$(just --evaluate one_cmd)
patched=$(printf '%s\n' "$one_cmd" | sed 's/PYTHONPATH="src/PYTHONPATH="$PROBE_COPY_SRC/')
test "$one_cmd" != "$patched" || { echo "Inspect the recipe import prefix" >&2; exit 4; }
exec just --set one_cmd "$patched" test-one "$copy/tests/test_feature.py"
```

Test setup that resolves its checkout through Git, such as a `conftest.py`
running `git rev-parse` from its own `__file__`, cannot load from the Git-less
copy: the baseline fails and every outcome is `infra_error`. Keep the test
paths in the task worktree and put the copy's source root first on the import
path. In the first wrapper, end with these lines, naming your own source root
(`$copy/python/src`, for example):

```sh
export PYTHONPATH="$copy/src"
exec just test-one tests/test_feature.py
```

In the second, keep `PROBE_COPY_SRC`, set the same `export` line and replace
`"$copy/tests/test_feature.py"` with `tests/test_feature.py`. A pytest
`pythonpath` setting puts the worktree's entries ahead of `PYTHONPATH`. When it
names the source root, add `-o pythonpath="$copy/src"` after `test-one`,
listing the copy's path for each source entry.

A `loaded` canary on a sampled source file shows that at least one path in the
check loaded it from the copy; `not_loaded` can mean the worktree's source or
an editable install won. A test that reaches source by its own path, such as a
subprocess running a worktree script, runs the unmutated file and can report a
false `survived_behavior_change`. The copied test files do not run, so mutants
in them go unexercised: their canaries report `not_loaded` and their candidates
`infra_error`. Pass `--file <src-rel-path>` for each source file to keep them
out of the sample. The runner does not re-verify the worktree's tests against
`<f>`, so leave them unedited while the probe runs.

For uv-based recipes, pass `--uv-cache-dir /absolute/warm-cache` before
the command separator. Check the named cache and the worktree's pinned
environment before the sample. For a project recipe like sci's, in its
`python/` directory, use `uv sync --check --frozen --offline --no-python-downloads`
to check the existing environment. For an hq-style `uv run --with` recipe,
require the pinned interpreter and exact dependencies in the named offline
cache. Run its dependency-resolution preflight offline with those same pins
before sampling. If a prerequisite is missing, print which one and fail
the baseline as infrastructure. Provision dependencies outside the probe.

A recipe that runs `host-budget run`, like sci's `test-one`, finds the user
runtime through `XDG_RUNTIME_DIR` and its policy under the configuration home,
and the private `HOME` hides both. Resolve and check them in your own bash or
zsh before the probe. On success this prints the quoted lines to copy into the
wrapper; otherwise it names the missing prerequisite and returns nonzero:

```sh
runtime=${XDG_RUNTIME_DIR:-}
case ${XDG_CONFIG_HOME:-} in /*) config=$XDG_CONFIG_HOME ;; *) config=$HOME/.config ;; esac
named=${HOSTKIT_BUDGET_POLICY:-$config/hostkit/budget.toml}
policy=$(realpath -e -- "$named" 2>/dev/null) || policy=
if [ "${runtime#/}" = "$runtime" ] || ! test -w "$runtime" || ! test -S "$runtime/bus"; then
    echo "Missing prerequisite: user runtime with a session bus, XDG_RUNTIME_DIR=$runtime" >&2; false
elif ! test -f "$policy" || ! test -r "$policy"; then
    echo "Missing prerequisite: readable host-budget policy $named" >&2; false
else
    printf 'export XDG_RUNTIME_DIR=%q\nexport HOSTKIT_BUDGET_POLICY=%q\n' "$runtime" "$policy"
fi
```

Put the two printed `export` lines, with their literal values, after the
wrapper's `set -eu`. Do not export `XDG_CONFIG_HOME`: `tasks where` would read
the host's registry instead of the private one the runner generated.
`HOSTKIT_BUDGET_POLICY` names the single file host-budget needs. The
registration check, copied-source import routing and canary stay as above.

The receipt records the environment the runner supplied and the immediate
wrapper program with its arguments. The operator supplies the wrapper's own
exports, and the receipt does not show them.
Use the canary to establish that the check exercised the selected copy.

### Fresh-Context Code Reviewer Prompt

```text
You are performing a fresh-context independent code review for task <TASK_ID> in <WORKTREE_ABS_PATH> at covered tree `<TREE_F>`.
Read the raw evidence: the spec/plan/brief, `git diff <BASE_SHA> <TREE_F> --` (a corrective re-review: `git diff <PREV_REVIEWED_TREE> <TREE_F> --`; never `<BASE_SHA>..HEAD`; in-tree, ignore the excluded tasks/, docs/specs/, docs/plans/), tests and receipts, not the implementer's summary.
Confirm you have a shell, then execute as well as read: hand-trace the hardest assertions, run hostile and boundary inputs and the downstream consumer, try delete/rename/symlink cases where files or hooks are touched, and check every `Review Focus` item.
Grade by the effect on the user: silence in the spec is not permission, and a defect the plan or spec mandates is still a finding. Name in `limits` any behaviour you declined to judge.
Write your review as JSON outside the covered tree in the submitted shape of <FLOWS_ROOT>/flow/schemas/review-record.schema.json (`artifact` `{"kind": "impl", "ref": {"tree": "<TREE_F>"}}`, the ref adding `"secondary": [{"repository": "<prefix>:code", "commit": "<full commit>"}]` for each commit you also reviewed in another project; findings with severity critical|important|minor and kind defect|decision; `verdict`, `summary`, `prior` rechecks, `consequences`, `limits` naming what you did not run; omit `round`, `reviewer`, `recorded`, `input_sha256`, `repository`, `blob`), and as your last step run `<FLOWS_ROOT>/bin/review record <TASK_ID> <JSON_PATH>` from <WORKTREE_ABS_PATH>; end with the handoff it prints. If it cannot run, return the saved JSON's path, your `<harness>:<session>`, and why.
```
