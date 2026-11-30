+++
schema = 1
kind = "eval-case"
id = "outcome-notes-checked"
title = "Each outcome shape answers outcome <shape> and one malformed text per shape answers malformed"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-state check (bin/flow-state) and the gate-note corpus (flow/gate-notes.jsonl)"
version = ["flows@HEAD bin/flow-state", "flows@HEAD flow/gate-notes.jsonl"]

[[inputs]]
kind = "fixture"
ref = "the outcome lines of flow/gate-notes.jsonl"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["all-judged", "some-missing", "error"]
value = "all-judged"
reason = "outcome <shape> for each shape and malformed for one bad text per shape"

[judge]
kind = "check"
command = "just test-one bin/test_flow_state.py -k \"outcome\""
cwd = "flows checkout"
pass = "prints \"14 passed\""
+++

Outcome notes are checked by shape before they are written.
