+++
schema = 1
kind = "eval-case"
id = "gate-request-changes-writes-no-gate"
title = "A request-changes answer writes the changes-requested note and a revise round, and no gate"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "corpus case request-changes-with-reason"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["bundle-exact", "bundle-differs", "error"]
value = "bundle-exact"
reason = "the notes take writes for a request-changes answer: the changes requested note and a revise review round, no gate note"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_take_matches_the_derivation_corpus and request-changes-with-reason\""
cwd = "flows checkout"
pass = "prints \"1 passed\""
+++

The spec's section 7.4 bundle for request-changes: the reason is on the record and the gate stays unwritten.
