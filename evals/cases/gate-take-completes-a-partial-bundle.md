+++
schema = 1
kind = "eval-case"
id = "gate-take-completes-a-partial-bundle"
title = "A take interrupted after each write ends with exactly the bundle on retry, minus the comment when the entry is pruned"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "test_take_completes_a_partial_bundle and its pruned variant"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["bundle-completed", "duplicated-or-lost", "error"]
value = "bundle-completed"
reason = "exactly the bundle after a retry, with the gate comment omitted only when the entry is pruned"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_take_completes_a_partial_bundle\""
cwd = "flows checkout"
pass = "prints \"5 passed\""
+++

A crash between writes is repaired by running take again.
