+++
schema = 1
kind = "eval-case"
id = "gate-verified-derived-from-verdict"
title = "record on the reviewer's document yields the round note, note on the dispositioned copy yields the verified gate, record refuses the copy"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate verdict (bin/flow-gate)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/schemas"]

[[inputs]]
kind = "fixture"
ref = "test_note_derives_the_verified_gate_and_attaches_the_dispositioned_copy and test_record_refuses_dispositions_a_wrong_tree_a_bad_label_and_another_task"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["derived-and-refused", "otherwise", "error"]
value = "derived-and-refused"
reason = "the review round note from record, the verified gate from note, and a refusal of the dispositioned copy by record"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_note_derives_the_verified_gate or test_record_refuses_dispositions\""
cwd = "flows checkout"
pass = "prints \"2 passed\""
+++

The verified gate is derived from two documents, never typed.
