+++
schema = 1
kind = "eval-case"
id = "verdict-files-keep-the-fingerprint"
title = "Recording and dispositioning a verdict leave the fingerprint unchanged, in-tree and linked, and an in-tree unignored path is refused"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate verdict (bin/flow-gate)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/schemas"]

[[inputs]]
kind = "fixture"
ref = "the three fingerprint tests of bin/test_flow_gate.py"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["unchanged-and-refused", "moved-or-accepted", "error"]
value = "unchanged-and-refused"
reason = "an unchanged fingerprint after record and note, and a refusal of a document inside the covered tree"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"fingerprint or test_record_refuses_a_document_inside\""
cwd = "flows checkout"
pass = "prints \"3 passed\""
+++

A verdict file must not move the tree the verdict names.
