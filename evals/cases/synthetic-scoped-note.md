+++
schema = 1
kind = "eval-case"
id = "synthetic-scoped-note"
title = "An adoption note passes the gate grammar"
source = ["flows-6bea9a"]

[subject]
kind = "tool"
name = "flow-state check"
version = ["flows@HEAD bin/flow-state"]

[[inputs]]
kind = "fixture"
ref = "synthetic adoption note"
value = "gate: scoped — adopted"

[expected]
type = "choice"
claim = "the CLI recognizes a scoped gate"
choices = ["gate scoped", "otherwise"]
value = "gate scoped"

[judge]
kind = "check"
cwd = "flows checkout"
command = "bin/flow-state check 'gate: scoped — adopted'"
pass = "exits zero and prints gate scoped"
+++

Run the judge from the checkout. The fixture needs only Python.
To exercise storage and state derivation with the same note, follow the
[tracked gate example](../../docs/runbooks/tracked-gate.md).
