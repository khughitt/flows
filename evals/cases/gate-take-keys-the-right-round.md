+++
schema = 1
kind = "eval-case"
id = "gate-take-keys-the-right-round"
title = "Two questions on one task, the first interrupted, the second taken whole, the first retried twice: one round note each, numbers differ"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "test_take_keys_the_right_round_across_two_questions"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["one-round-each", "duplicated", "error"]
value = "one-round-each"
reason = "one review round note per question, with different round numbers"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_take_keys_the_right_round_across_two_questions\""
cwd = "flows checkout"
pass = "prints \"1 passed\""
+++

A round note is associated with its question by the reserved number, wherever it sits in the record.
