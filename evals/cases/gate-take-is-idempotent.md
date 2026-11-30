+++
schema = 1
kind = "eval-case"
id = "gate-take-is-idempotent"
title = "A second take on a record carrying the question's bundle writes nothing, for every outcome, after an edit of the artifact"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "the four outcomes of test_take_is_idempotent_for_every_outcome"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["nothing-written", "duplicated", "error"]
value = "nothing-written"
reason = "a second take writes no note, even after the artifact was edited"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k test_take_is_idempotent_for_every_outcome"
cwd = "flows checkout"
pass = "prints \"1 passed\""
+++

The record, not the artifact or the entry, says a question was taken.
