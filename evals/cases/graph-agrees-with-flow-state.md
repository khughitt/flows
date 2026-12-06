+++
schema = 1
kind = "eval-case"
id = "graph-agrees-with-flow-state"
title = "flow-graph check passes on the committed file and fails on each of five mutations"
source = ["flows-912ac5"]

[subject]
kind = "tool"
name = "flow-graph check (bin/flow-graph) and the graph (skills/flow/flow.json)"
version = ["flows@HEAD bin/flow-graph", "flows@HEAD skills/flow/flow.json"]

[[inputs]]
kind = "fixture"
ref = "skills/flow/flow.json and the mutations of bin/test_flow_graph.py"

[expected]
type = "choice"
claim = "the observable result of the named case, as the expected reason states it"
choices = ["clean-and-rejects-all", "otherwise", "error"]
value = "clean-and-rejects-all"
reason = "a clean check of the committed graph and a failure for each of five mutations"

[judge]
kind = "check"
command = "just test-one bin/test_flow_graph.py -k \"test_committed_graph_checks_clean or test_check_rejects_each_mutation\""
cwd = "flows checkout"
pass = "prints \"6 passed\""
+++

The graph and flow-state cannot drift apart unnoticed.
