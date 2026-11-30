+++
schema = 1
kind = "eval-case"
id = "gate-typed-detail-malformed"
title = "Each malformed reason of the typed detail is named by flow-state check"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-state check (bin/flow-state) and the gate-note corpus (flow/gate-notes.jsonl)"
version = ["flows@HEAD bin/flow-state", "flows@HEAD flow/gate-notes.jsonl"]

[[inputs]]
kind = "fixture"
ref = "the typed lines of flow/gate-notes.jsonl"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["all-named", "some-missing", "error"]
value = "all-named"
reason = "every malformed reason of the typed detail named by flow-state check, and every kind in the corpus"

[judge]
kind = "check"
command = "just test-one bin/test_flow_state.py -k \"test_typed_detail_malformed_reasons or test_corpus_covers_every_kind\""
cwd = "flows checkout"
pass = "prints \"11 passed\""
+++

The typed gate grammar is judged by the same check the tools use before writing.
