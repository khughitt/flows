# Flow directories: the format

Type: data model, guide; document types 1. This is core format 3 (`"schema": 3`), the
rendered-skill stamp version 1 and the `task` and `discussion` profiles. It covers the directory a
flow lives in, `bin/flow-graph check --flow` and `skill --flow`, and what a host can
verify without flows. The installed task flow is described in the
[flow machine](flow-machine.md#graph-record).

## What is a flow

A flow is a procedure written as a graph first. The graph says what the steps are, what
each must produce and what lets a session move on; the prose explains each part and
belongs to exactly one part of the graph.

A document is a flow when it tells the reader to do things in an order and says when to
move on. Reference material, unordered checklists and knowledge statements are inert
guidance and stay ordinary documents. No tool decides which a document is; it is a
review rule. A skill that walks a workflow is written as a flow, not shipped as prose.

## The directory

A flow is one self-contained directory, named for the flow. Any host can hold it: a
project's skill directory, a pack, or `flow/discuss/` here.

```text
<name>/
  flow.json          the manifest: structure only, no multi-line prose
  flow.md            the flow's own prose: purpose and rules that hold in every node
  nodes/<id>.md      one fragment per node
  edges/<id>.md      a fragment for an edge that needs more than its one-line fields
  SKILL.md           rendered from the above and committed
  steps/<id>.json    step records, only under a profile that requires them
```

The set is closed. Every entry is the manifest, the rendered skill, a fragment the
manifest names or, under a profile that keeps them, one step record per node. Anything
else fails the check, as does a symbolic link, any other entry that is not a regular
file, and a file name that is not UTF-8. Fragment paths are the manifest's to choose; the names above are the convention.
A fragment is plain Markdown with no markers. Scripts belong to the host.

## The manifest

`flow.json` validates against [flow.schema.json](../flow/schemas/flow.schema.json).
Unknown fields are refused. Every text field is one line, with no line break inside it
or at its end.

| Field | Meaning |
| --- | --- |
| `schema` | 3 |
| `flow` | The name: lowercase letters, digits and hyphens. Equals the directory's name |
| `profile` | Optional: `task` or `discussion` |
| `title`, `description` | The rendered heading, and the skill's frontmatter description |
| `entry` | The first node |
| `judges` | The flow's own judge vocabulary; every edge's `judge` is in it |
| `prose` | The flow's fragment |
| `render.entry_max_bytes` | Required: the budget for the rendered entry file |
| `nodes` | The nodes in reading order |
| `edges` | Every transition, forward and back, in one collection |

A node has `id`, `title`, `prose`, `produces` (a description or null), `outcome_contract`
(`intended_outcome`, `produced_artifact`, `expected_effect`, `verification_receipt`) and
`footprint` (`touches` and `needs`, string arrays). `deliver` is `inline` (the default) or
`on-entry`. `atom_id` (`atom:<32 hex>`) is optional and required only by a profile that
keeps step records.

An edge has `id`, `from`, `to`, `artifact` (what the step hands over), `check` (a sentence
or command a reader can act on), `judge` and `record`. It may bind a fragment with
`prose`. A forward edge's target comes later in `nodes` than its source. An edge that
goes back says `"back": true` and a `why`.

### What closes an edge

`record.kind` says what remains after the transition, and so how much machinery the
edge needs:

| `record.kind` | What remains afterwards | Fields |
| --- | --- | --- |
| `log` | a line in a state log kept for the flow | `write` (the note form or command); `example` optional |
| `artifact` | the step's own durable output, read back | `what`, `read_back` |
| `exchange` | only the conversation | `what` |
| `derived` | nothing of its own; other records imply the transition | `from` (what implies it) |

`log` is what resuming in a later session and strict enforcement need. `artifact` leaves
evidence without a separate ledger. `exchange` leaves none outside the transcript, and a
reader of the graph can see which edges are that weak.

### Binding rules

- The flow and every node bind exactly one fragment each, and no two of them bind the
  same file.
- An edge may bind one. Several edges may share a fragment when they share a target.
- Every Markdown file in the directory other than `SKILL.md` is bound.
- A fragment has no heading above level 3; the renderer owns levels 1 and 2. A line of
  `---` or `===` directly under text is such a heading, so a rule takes a blank line
  before it. A heading inside a block quote or a list item counts; one inside a code
  fence or a block HTML comment (`<!--` at the start of a line) does not.
- A fragment closes every code fence and block HTML comment it opens, since an open one
  would swallow everything rendered after it.
- No fragment is `SKILL.md` or lies under `steps/`.

## The check

`bin/flow-graph check --flow <dir>` prints `ok` and exits 0, or prints one problem per
line and exits 1. It runs by path from a flows checkout; nothing is installed on `PATH`.
Checks run in this order:

1. **Schema.** The manifest validates against the core schema plus the fields its
   profile adds. Every schema problem is listed with its location, and the check stops
   there: later checks need the manifest's shape.
2. **Structure.** Node and edge ids are unique, every edge joins declared nodes and
   `entry` is a node. Over forward edges, each target follows its source in `nodes`,
   every node is reachable from `entry` and at least one node has no way out. A back
   edge targets an earlier node and has a `why`.
3. **Judges and records.** Every `judge` is declared; every `record` has a known kind
   with exactly that kind's fields. The profile's added rules follow.
4. **Binding and the closed directory.** The binding rules hold, the flow is named for
   its directory and the directory holds nothing else. Under a profile that keeps step
   records, each node's record is checked here too.
5. **The rendered skill.** `SKILL.md` carries a stamp that verifies, is byte for byte
   what the renderer produces from the directory, and is within
   `render.entry_max_bytes`.

A manifest that fails checks 2 or 3, or a rule its profile adds, stops the check there
too: checks 4 and 5 read the directory through the manifest and are skipped until it
holds. A problem in check 4 does not stop check 5: an unbound file fails the
closed-directory rule and also makes the stamp stale.

## Profiles

A manifest may name a profile that flows ships; its data is read only for a manifest
that names it. A profile is strictly additive: it adds
fields to the flow, its nodes, its edges and its records, and adds rules over them. It
never removes or loosens a core rule, so a flow that breaks a core rule fails under
every profile and without one. The additions are data: a profile's schema file lists
`properties` and `required` names for the core definitions `flow`, `node`, `edge` and
`record-<kind>`, and the check merges them into the core schema. A profile that
restated a core field would be refused when the schema is composed.

A profile also renders what it adds. A field that decides which exit applies, who
judges it or what it leaves is generated into the rendered map at the source node.

A flow outside flows has no profile in this version.

### The `task` profile

The [task manifest](../skills/flow/flow.json) adds a task-status list to each node
and requires an `atom_id` bound to its step record. On each edge, `paths` selects
direct work, planned work, or both. `closes_on` names what the judge examines.
A `log` record gives the gate note to write and an example that flow-state must
parse as the target gate, or the closing command `tasks done`. A `derived` record
names the evidence that implies the transition.

The optional `loop`, `subflow` and `stochastic` fields specify the corrective review
loop, per-child execution and probe policy. Each `variants` entry identifies its
path, evidence, check, judge, record and deferred obligation. The rendered exit map
shows paths and variants at the source node. The profile checks the direct and
planned chains, judges, gate examples and variant against the task machine.
See the [task additions](../flow/schemas/flow-profile-task.schema.json) and
[graph record](flow-machine.md#graph-record).

### The `discussion` profile

For the draft-first discussion example in [flow/discuss/](../flow/discuss/flow.json);
its additions are in
[flow-profile-discussion.schema.json](../flow/schemas/flow-profile-discussion.schema.json)
and its rules in `src/flows/flow_format/profiles/discussion.py`.

| Where | Added | Rule |
| --- | --- | --- |
| flow | `source` (`repository`, `commit`, `paths`) | required |
| node | `atom_id` required | one step record per node |
| edge | `closes_on` (`exchange:<name>` or `readback:<name>`) | required: what the judge looks at |
| edge | `predicates` | required, nonempty: `["present"\|"absent", fact]` and `["before"\|"equal", fact, fact]` over the profile's fact vocabulary; `before` takes facts with a timeline position |
| edge | `cause` | required exactly on edges to `stopped`: prerequisite, focus-change, write, mismatch or handoff. Rendered at the source node as `(cause: <cause>)` |
| `artifact` record | `mint` | required |

No edge leaves `synthesis`, `refused` or `stopped`. The `check` sentence on each edge
says in words what its `predicates` require; the predicates are evaluated only by the
replay in `tests/test_discuss_replay.py`.

## The rendered skill

`bin/flow-graph skill --flow <dir>` writes `SKILL.md`. It refuses, writing nothing, a
flow that fails checks 1 to 4 and a file larger than `render.entry_max_bytes`, so
nothing over budget is ever stamped. Rendering is deterministic: no dates, no host
paths, the same bytes for the same inputs.

```markdown
---
name: <flow>
description: <description>
---
<!-- flow-render 1; inputs sha256:<hex>; body sha256:<hex>. Generated by flow-graph skill; edit the fragments. -->
# <title>

<flow.md>

## 1. <node title>

Outcome: <intended outcome>.

<nodes/<id>.md>

Leaves when:

- to **<target title>**: <artifact>. Check: <check>. Judged by <judge>. Leaves: <record, in words>.
```

- The order is the manifest's. The flow's prose comes first, so shared rules have a
  home that is not a node.
- Each node shows its outcome and one "Leaves when" line per outgoing edge, built from
  the edge's fields. A back edge reads `back to` and ends with its `why`. A node no edge
  leaves reads "Ends the flow".
- An edge's own fragment follows its line. A fragment shared by several edges renders
  once, under their target node, after "Arriving by" and the edge ids; each sharing
  edge's line ends "More under" the target.
- An `on-entry` node's fragment is not in the file. Its section says to read the
  fragment on entering the node, from the directory beside the skill.
- The description is written as a plain YAML scalar when it is several words starting
  with a letter and holds nothing YAML reads as structure, and double-quoted otherwise,
  so it always loads as the same one line of text.

`render.entry_max_bytes` is the author's budget for what a session reads every time.
Exceeding it fails; the fix is to move nodes to `on-entry`.

### The stamp

The stamp is the line directly after the frontmatter; a line of the same shape anywhere
else is content, so a fragment may quote one. It records two SHA-256 digests:

- `inputs` covers every file in the directory other than `SKILL.md` and the files under
  `steps/`. It is the digest of the UTF-8 text made of one line
  `<path>\t<sha256 of the file's bytes>\n` per file, sorted by path, with `/` between
  path parts. An added, removed or changed file changes it, bound or not. Step records
  are left out because they are written about the flow and a session does not read them.
- `body` covers the bytes of `SKILL.md` with the stamp line, newline included, removed.
  A copy whose line endings were converted no longer verifies.

A stamp that verifies says one thing: the directory holds exactly the bytes the skill
was rendered from, and the skill has not been edited since. That is freshness, and
verifying it needs only SHA-256. It is not a verdict that the flow is valid, because two
hashes in a file cannot show which tool wrote them. Wherever a verdict is needed, its
source is a passing `flow-graph check --flow` on that exact tree.

## Step records and assessments

Both shipped profiles keep one [step record](../flow/schemas/step-record.schema.json)
per node in `steps/<id>.json`. A flow using only the core omits them.

A record's active revision is its last. Its `prose_sha256` is the digest of the node's
fragment file and its `contract_sha256` the digest of
`{"node": <the node object>, "edges": [<its outgoing edges, in manifest order>]}` as
canonical JSON (sorted keys, no spaces, UTF-8). Both must match the directory.

`bin/flow-graph refresh-steps --flow <dir>` updates each record whose node's fragment or
contract changed. It requires a git work tree and fails without writing outside one. When
a record's last revision is not in that record as committed at `HEAD` and no event,
incident, assessment or retro in the record cites it, refresh replaces it (or drops it if
the edit reverted to the previous revision) so iterating before a commit leaves no
intermediate revisions; a revision committed at `HEAD` or cited in the record is never
replaced and gets a new revision appended instead. It reads every record and each changed
record's `HEAD` baseline first and writes none while one is missing, unparseable or
outside the schema.
The new revision also records `inputs_sha256`, the flow's inputs digest when the revision
is written. A change to `flow.md` or to another node alone adds nothing, so a revision's
inputs digest is the one it was written with, not the directory's current one. Locator
paths are relative to the flows checkout, or to the directory's parent for a flow
outside it.

An assessment is bound to what the judged session read, when that is known.
`bin/flow-graph record-retro --flow <dir>` records one `retros --json` entry on a node's
record as [the graph record](flow-machine.md#graph-record) describes, and takes the
run's revision from evidence about the run, never from the directory as it stands:

- `--run-inputs <sha256> --run-body <sha256>`: the stamp as the judged session had it.
  Both digests are kept, because a renderer change can alter the generated lines while
  the manifest and fragments stay the same.
- `--run-host-revision <rev>`: the host's revision, a pack's tree id or a project's
  commit.

Either is stored as the subject's `run_revision`. Without one the assessment is still
accepted, with no revision named and the limitation "the retro note does not record
which step revision was in effect". A retrospective recorded after the flow changed
therefore never credits the current text with the earlier run's outcome.

A flow without step records relies on the closed directory and the stamp to notice
change, and on its host's own revision (a pack's tree id, a project's commit) to name
what a session read. It gives up the per-step purpose, incident and revision narrative.

## Working on a flow

```sh
bin/flow-graph refresh-steps --flow flow/discuss   # only under a profile with step records
bin/flow-graph skill --flow flow/discuss
bin/flow-graph check --flow flow/discuss
```

Edit the manifest or a fragment, then run these in order: the skill is refused while a
step record is stale, and the check fails until the skill is rendered again. `just
check` checks both `flow/discuss` and `skills/flow`. Use the latter directory in
the commands above when editing the installed task skill.

## Failures and limits

Exit codes are `flow-graph`'s: 0 clean or written, 1 problems or an error, 2 usage.
`skill --flow` and `refresh-steps --flow` print the check's problems when they refuse.

The check reads one directory and takes no lock: run one writer at a time. It does not
judge whether a document should be a flow, whether a fragment's prose matches its
node's contract, or whether a `check` sentence matches a profile's predicates. No flow
directory is installed for sessions by any of these commands; `flow/discuss` is
inactive. Flow composition, a registry of shared fragments and a profile for flows
outside this repository do not exist.
