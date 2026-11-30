+++
schema = 1
kind = "eval-case"
id = "gate-stale-at-take-rejected"
title = "An answer whose revision is not the artifact's current blob writes the stale note and exits 3"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "corpus case stale-at-take"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["stale-note-only", "gate-written", "error"]
value = "stale-note-only"
reason = "a stale answer note alone, exit 3, and the entry consumed"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_take_matches_the_derivation_corpus and stale-at-take\""
cwd = "flows checkout"
pass = "prints \"1 passed\""
+++

Spec section 7.1 step 3: an answer to an older revision never becomes a gate.
