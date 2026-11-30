+++
schema = 1
kind = "eval-case"
id = "gate-designed-derived-from-answer"
title = "An accepted gate answer yields the typed gate note and its review round, and flow-state reads designed"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "flow/gate-messages.jsonl, case accept-empty-reason"
value = "a relay entry in state answered, decision accept, reason empty, artifactRevision equal to the artifact's blob"

[expected]
type = "choice"
claim = "the notes take writes and the state flow-state then reports"
choices = ["bundle-exact", "bundle-differs", "error"]
value = "bundle-exact"
reason = "the notes \"gate: designed … round: spec 1\" then \"review: spec round 1 — verdict: accept; findings: none; reviewer: human\", and the state line designed (message:<qid>, phone)"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_take_matches_the_derivation_corpus and accept-empty-reason\" && just test-one bin/test_flow_gate.py -k test_take_prints_the_outcome_then_the_state"
cwd = "flows checkout"
pass = "both runs print \"1 passed\""
+++

Spec section 7.4: the bundle for an accepted answer, written by `take` from the entry and
never typed. The corpus case fixes the entry and the expected notes; the second test fixes
what `flow-state` reports afterwards.
