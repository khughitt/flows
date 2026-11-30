+++
schema = 1
kind = "eval-case"
id = "gate-bundle-checked-before-written"
title = "A bundle with one note that fails flow-state check writes nothing and exits 1"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "test_bundle_is_checked_before_anything_is_written"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["nothing-written", "partial-write", "error"]
value = "nothing-written"
reason = "no note written and exit 1"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_bundle_is_checked_before_anything_is_written\""
cwd = "flows checkout"
pass = "prints \"1 passed\""
+++

Every note of a bundle passes flow-state check before the first is written.
