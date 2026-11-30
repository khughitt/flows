+++
schema = 1
kind = "eval-case"
id = "gate-declined-is-not-a-decision"
title = "A declined answer writes the declined note only, exits 3, and skips the revision check"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "corpus case declined"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["declined-note-only", "gate-or-stale-written", "error"]
value = "declined-note-only"
reason = "a declined note alone, exit 3, with no revision check"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_take_matches_the_derivation_corpus and declined\""
cwd = "flows checkout"
pass = "prints \"1 passed\""
+++

A declined entry says nobody decided, so it can be neither a gate nor stale.
