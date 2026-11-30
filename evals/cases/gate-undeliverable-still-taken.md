+++
schema = 1
kind = "eval-case"
id = "gate-undeliverable-still-taken"
title = "An undeliverable entry holding an accept at the current revision yields the accepted bundle"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-gate take (bin/flow-gate) and the derivation corpus (flow/gate-messages.jsonl)"
version = ["flows@HEAD bin/flow-gate", "flows@HEAD flow/gate-messages.jsonl"]

[[inputs]]
kind = "fixture"
ref = "corpus case undeliverable-still-taken"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["bundle-exact", "bundle-differs", "error"]
value = "bundle-exact"
reason = "the accepted bundle, as for an answered entry"

[judge]
kind = "check"
command = "just test-one bin/test_flow_gate.py -k \"test_take_matches_the_derivation_corpus and undeliverable\""
cwd = "flows checkout"
pass = "prints \"1 passed\""
+++

An answer that could not be handed back is still an answer to take.
