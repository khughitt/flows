# The flow graph

Rendered by `bin/flow-graph render` from `skills/flow/flow.json` (flow `flow`). Do not edit; the test suite compares this file with the render.

```mermaid
flowchart LR
  captured["captured"]
  scoped["scoped"]
  designed["designed"]
  planned["planned"]
  implementing["implementing"]
  verified["verified"]
  closed["closed"]
  captured -->|model, artifact| scoped
  scoped -->|human, message:gate-question| designed
  designed -->|human, message:gate-question| planned
  scoped -->|model, artifact| implementing
  planned -.->|none, children| implementing
  implementing -->|reviewer, document:review-record| verified
  implementing -->|planned-step deferred-review: model, artifact| verified
  verified -->|model, artifact| closed
  %% back edges
  implementing -.->|back, invalidated| scoped
  verified -.->|back, derived| implementing
  closed -.->|back, reopened| implementing
```
