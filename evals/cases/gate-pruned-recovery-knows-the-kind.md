+++
schema = 1
kind = "eval-case"
id = "gate-pruned-recovery-knows-the-kind"
title = "A bundle interrupted before its round note, the entry pruned, recovers the round as spec or plan from the reserved field"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "test_pruned_recovery_knows_the_kind"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["kind-recovered", "kind-lost", "error"]
value = "kind-recovered"
reason = "the round note with its kind (spec or plan) read from the reserved field"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_pruned_recovery_knows_the_kind\""
cwd = "flows checkout"
pass = "prints \"2 passed\""
+++

With the entry gone, the gate note's reserved round still names the kind.
