"""Parse gate notes and derive flow state from Tasks snapshots."""

from __future__ import annotations

from dataclasses import dataclass
import re

__all__ = [
    "Binding",
    "Derivation",
    "Finding",
    "Gate",
    "GATE_STATES",
    "Malformed",
    "OUTCOME_SHAPES",
    "STATES",
    "TASK_ID_RE",
    "UUID",
    "Verdict",
    "apply_worktree",
    "child_closure_problems",
    "child_ids",
    "deferred_owner",
    "derive",
    "derive_leaf",
    "derive_parent",
    "gates",
    "is_back_edge",
    "malformed",
    "outcome_note",
    "parse_note",
    "passed_scoped",
    "project_gate",
    "reduce_history",
    "snapshot_record",
    "verified_tree_of",
]

STATES = ("captured", "scoped", "designed", "planned", "implementing", "verified", "closed", "outside")
GATE_STATES = ("scoped", "designed", "planned", "implementing", "verified")

GATE_RE = re.compile(r"^gate:\s*([A-Za-z]+)\s*(.*)$", re.S)
TREE_RE = re.compile(r"(?<![A-Za-z0-9])tree:([0-9a-f]{40})")
TREE_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])tree:([0-9A-Za-z]*)")
FINDING_RE = re.compile(r"^(important|minor)\s+(addressed|deferred)(?:\s+(.*))?$", re.S)
DEFERRAL_RE = re.compile(r"^deferred\s+to(?:\s|$)")   # a deferral attempt; its exact form is DEFERRED_RE
LABEL_RE = re.compile(r"^(human|none|[a-z][a-z0-9-]*|[A-Za-z0-9._-]+/[A-Za-z0-9._\[\]-]+)$")
SESSION_RE = re.compile(r"^[a-z][a-z0-9-]*:\S+$")
TASK_ID_RE = re.compile(r"^[a-z][a-z0-9]*-[0-9a-f]{6}$")
DEFERRED_RE = re.compile(r"deferred to ([a-z][a-z0-9]*-[0-9a-f]{6})")
VERDICT_FIELDS = ("checks", "review", "reviewer")
TODO_LIKE = ("todo", "blocked")
SURFACES = ("phone", "desktop", "cli", "terminal")
ROUND_KIND = {"designed": "spec", "planned": "plan"}
BINDING_FIELDS = ("revision", "message", "surface", "round")
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
UUID_RE = re.compile(f"^{UUID}$")
ROUND_RE = re.compile(r"^(spec|plan) ([1-9]\d*)$")
SURFACE = r"(phone|desktop|cli|terminal)"
LABEL = r"(human|none|[a-z][a-z0-9-]*|[A-Za-z0-9._-]+/[A-Za-z0-9._\[\]-]+)"   # LABEL_RE's alternatives: one grammar for every gate reviewer label
# A review round's label also takes relay's stamp grammar, observed effort included:
# <harness>/<model>[@<effort>], the model printable without a space or "@" (relay docs/adapters.md).
REVIEW_LABEL = r"(human|none|[a-z][a-z0-9-]*|[A-Za-z0-9._-]+/[A-Za-z0-9._\[\]-]+|[a-z][a-z0-9-]*/[!-?A-~]+(@[a-z0-9-]+)?)"
# (shape, head, pattern): a text beginning with a head is judged by its pattern (flow/gate-notes.md).
OUTCOME_SHAPES = (
    ("review", "review: ", re.compile(
        r"review: (spec|plan|impl) round [1-9]\d* — verdict: (revise|accept); "
        r"findings: (none|\S+ \d+(, \S+ \d+)*); reviewer: " + REVIEW_LABEL)),
    ("concerns", "concerns: ", re.compile(r"concerns: [a-z][a-z0-9]*-[0-9a-f]+ (defect|change|extension) — \S.*", re.S)),
    ("gate comment", "gate comment (", re.compile(rf"gate comment \(message: {UUID}, surface: {SURFACE}\): \S.*", re.S)),
    ("changes requested", "changes requested (", re.compile(
        rf"changes requested \(message: {UUID}, surface: {SURFACE}, round: (spec|plan) [1-9]\d*\): \S.*", re.S)),
    ("declined", "declined (", re.compile(rf"declined \(message: {UUID}, surface: {SURFACE}\)")),
    ("stale answer", "stale answer (", re.compile(
        rf"stale answer \(message: {UUID}, surface: {SURFACE}\): answered revision [0-9a-f]{{40}}, artifact now [0-9a-f]{{40}}")),
)


def outcome_note(text: str) -> tuple[str, bool] | None:
    """(shape, well-formed) for a text that begins with an outcome head; None otherwise."""
    t = text.strip()
    for shape, head, pattern in OUTCOME_SHAPES:
        if t.startswith(head):
            return shape, bool(pattern.fullmatch(t))
    return None


@dataclass(frozen=True)
class Finding:
    severity: str
    disposition: str
    text: str


@dataclass(frozen=True)
class Verdict:
    """A verified gate's fields. `deferred_to` names the planned parent whose whole-branch
    review covers a child that took the planned-child route; such a verdict has no findings
    and no reviewer, and is never a review (flow/gate-notes.md)."""
    checks: str
    findings: tuple
    reviewer: str
    session: str | None
    deferred_to: str | None = None


@dataclass(frozen=True)
class Binding:
    """The typed detail of a designed or planned gate (flow/gate-notes.md): what was decided on,
    which message decided it, from where, and the review round the note reserved."""
    reference: str
    revision: str
    message: str
    surface: str
    round_kind: str
    round: int


@dataclass(frozen=True)
class ParsedNote:
    kind: str
    state: str | None = None
    detail: str = ""
    tree: str | None = None
    verdict: Verdict | None = None
    why: str | None = None
    binding: Binding | None = None


@dataclass(frozen=True)
class Gate:
    state: str
    detail: str
    at: str
    index: int = -1
    verdict: Verdict | None = None
    binding: Binding | None = None


@dataclass(frozen=True)
class Derivation:
    state: str
    inconsistent: str | None = None
    note: str | None = None
    verified_tree: str | None = None
    verdict: str | None = None
    malformed: tuple = ()


class Malformed(Exception):
    pass


def _parse_findings(value: str) -> tuple:
    value = value.strip()
    if value == "none":
        return ()
    out = []
    for part in value.split(","):
        part = part.strip()
        m = FINDING_RE.match(part)
        if not m:
            raise Malformed(f"finding without severity and disposition: {part or '<none>'}")
        severity, disposition, text = m.group(1), m.group(2), (m.group(3) or "").strip()
        if not text:
            raise Malformed("empty finding text")
        if severity == "important" and disposition == "deferred":
            raise Malformed("important finding deferred")
        out.append(Finding(severity, disposition, text))
    return tuple(out)


def _parse_fields(body: str, names: tuple) -> dict[str, str]:
    """`name: value` fields separated by `;`, every name in `names` exactly once."""
    fields: dict[str, str] = {}
    for part in body.split(";"):
        name, sep, value = part.strip().partition(":")
        name = name.strip()
        if not sep or name not in names:
            raise Malformed(f"unknown field {name or part.strip() or '<none>'}")
        if name in fields:
            raise Malformed(f"duplicate field {name}")
        fields[name] = value.strip()
    for name in names:
        if not fields.get(name):
            raise Malformed(f"missing field {name}")
    return fields


def _parse_verdict(detail: str) -> Verdict:
    body = TREE_TOKEN_RE.sub("", detail, count=1).strip().lstrip("—-").strip()
    fields = _parse_fields(body, VERDICT_FIELDS)
    words = fields["reviewer"].split()
    session = None
    if len(words) == 2 and words[1].startswith("session:"):
        session = words[1][len("session:"):]
        if not SESSION_RE.match(session):
            raise Malformed("session id")
    elif len(words) != 1:
        raise Malformed("reviewer field")
    if not LABEL_RE.match(words[0]):
        raise Malformed("reviewer field")
    if DEFERRAL_RE.match(fields["review"]):
        target = DEFERRED_RE.fullmatch(fields["review"])
        if target is None:
            raise Malformed("deferred review target not a task id")
        if fields["reviewer"] != "none":
            raise Malformed("deferred review names a reviewer")
        return Verdict(fields["checks"], (), "none", None, target.group(1))
    return Verdict(fields["checks"], _parse_findings(fields["review"]), words[0], session)


def _parse_binding(state: str, detail: str) -> Binding:
    """The first whitespace-delimited token is the artifact reference; the rest, after an
    optional dash, is the field list (flow/gate-notes.md). A first token that is dashes or a field
    is no reference."""
    parts = detail.split(None, 1)
    reference = parts[0] if parts else ""
    if not reference or re.fullmatch(r"[—-]+", reference) or ":" in reference:
        raise Malformed("missing artifact reference")
    body = (parts[1] if len(parts) > 1 else "").strip().lstrip("—-").strip()
    f = _parse_fields(body, BINDING_FIELDS)
    if not re.fullmatch(r"[0-9a-f]{40}", f["revision"]):
        raise Malformed("revision not 40 hex")
    if not UUID_RE.match(f["message"]):
        raise Malformed("message not a uuid")
    if f["surface"] not in SURFACES:
        raise Malformed("surface unknown")
    m = ROUND_RE.match(f["round"])
    if not m:
        raise Malformed("round not <kind> <n>")
    if m.group(1) != ROUND_KIND[state]:
        raise Malformed("round kind does not match the state")
    return Binding(reference, f["revision"], f["message"], f["surface"], m.group(1), int(m.group(2)))


def parse_note(text: str) -> ParsedNote:
    t = text.strip()
    if not t.startswith("gate:"):
        return ParsedNote("not-a-gate")
    m = GATE_RE.match(t)
    state = m.group(1) if m else ""
    if state not in GATE_STATES:
        return ParsedNote("malformed", None, why=f"unknown state {state or '<none>'}")
    detail = m.group(2).strip()
    tree = None
    token = TREE_TOKEN_RE.search(detail)
    if token:
        if not re.fullmatch(r"[0-9a-f]{40}", token.group(1)):
            return ParsedNote("malformed", state, detail, why="tree hash not 40 hex")
        tree = token.group(1)
    verdict = None
    if state == "verified" and "review:" in detail:
        try:
            verdict = _parse_verdict(detail)
        except Malformed as e:
            return ParsedNote("malformed", state, detail, tree, why=str(e))
    binding = None
    if state in ROUND_KIND and "revision:" in detail:
        try:
            binding = _parse_binding(state, detail)
        except Malformed as e:
            return ParsedNote("malformed", state, detail, tree, why=str(e))
    return ParsedNote("gate", state, detail, tree, verdict, binding=binding)


def deferred_owner(f: Finding) -> tuple[str | None, str]:
    """(owner id, remaining text) of a deferred finding: the owner is its first token when that
    token is a full task id (flow/gate-notes.md); otherwise (None, the whole text)."""
    parts = f.text.split(None, 1)
    if parts and TASK_ID_RE.fullmatch(parts[0]):
        return parts[0], parts[1].strip() if len(parts) > 1 else ""
    return None, f.text


# --- gate parsing -----------------------------------------------------------

def gates(record: dict) -> list[Gate]:
    out = []
    for i, n in enumerate(record.get("notes") or []):
        p = parse_note(n["text"])
        if p.kind == "gate":
            out.append(Gate(p.state, p.detail, n["at"], i, p.verdict, p.binding))
    return out


def malformed(record: dict) -> list[tuple[int, str | None, str]]:
    out = []
    for i, n in enumerate(record.get("notes") or []):
        p = parse_note(n["text"])
        if p.kind == "malformed":
            out.append((i, p.state, p.why))
    return out


def retro_after(record: dict, gate: Gate) -> bool:
    """A retro: note positioned after the gate's note (by index, never by clock or text)."""
    notes = record.get("notes") or []
    return any(n["text"].strip().startswith("retro:") for n in notes[gate.index + 1:])


def verified_tree_of(gate: Gate) -> str | None:
    m = TREE_RE.search(gate.detail)
    return m.group(1) if m else None


BACK_EDGE_RE = re.compile(r"^[—-]+\s*(invalidated|reopened):")


def is_back_edge(gate: Gate) -> bool:
    """A recorded back edge: the marker leads the detail and matches the state (docs/flow-machine.md state derivation)."""
    m = BACK_EDGE_RE.match(gate.detail)
    return bool(m) and (gate.state, m.group(1)) in (("scoped", "invalidated"), ("implementing", "reopened"))


def reduce_history(record: dict) -> tuple[list[Gate], list[dict]]:
    """Fold the notes in order (docs/flow-machine.md state derivation): a well-formed gate appends and supersedes every
    earlier malformed note; a malformed note naming a known state cancels the tail gates
    naming that state, stopping at a back edge; an unknown state cancels nothing."""
    eff: list[Gate] = []
    bad: list[dict] = []
    for i, n in enumerate(record.get("notes") or []):
        p = parse_note(n["text"])
        if p.kind == "gate":
            eff.append(Gate(p.state, p.detail, n["at"], i, p.verdict, p.binding))
            for b in bad:
                b["superseded"] = True
        elif p.kind == "malformed":
            if p.state is not None:
                while eff and eff[-1].state == p.state and not is_back_edge(eff[-1]):
                    eff.pop()
            bad.append({"note": i, "state": p.state, "why": p.why, "superseded": False})
    return eff, bad


def _with_malformed(d: Derivation, bad: list[dict]) -> Derivation:
    if not bad:
        return d
    problems = [f"malformed gate at note {b['note']}: {b['why']}" for b in bad if not b["superseded"]]
    joined = "; ".join(([d.inconsistent] if d.inconsistent else []) + problems) or None
    return Derivation(d.state, joined, d.note, d.verified_tree, d.verdict, tuple(bad))


def _no_effective_gate(record: dict, d: Derivation) -> Derivation:
    """Only malformed gate notes: not `outside` (the flow touched it); captured, or closed when done."""
    if d.state != "outside" or d.note is not None:
        return d
    return Derivation("closed" if record["status"] == "done" else "captured", "no well-formed gate")


def _verdict_summary(gate: Gate) -> str:
    v = gate.verdict
    if v is None:
        return "no verdict"
    if v.deferred_to is not None:
        return f"review deferred to {v.deferred_to}"
    ia = sum(1 for f in v.findings if f.severity == "important" and f.disposition == "addressed")
    ma = sum(1 for f in v.findings if f.severity == "minor" and f.disposition == "addressed")
    md = sum(1 for f in v.findings if f.severity == "minor" and f.disposition == "deferred")
    return f"findings: {ia}/{ma}/{md}, {v.reviewer}"


def _binding_note(gate: Gate) -> str | None:
    b = gate.binding
    return f"message:{b.message}, {b.surface}" if b else None


def _with_verdict(d: Derivation, last: Gate) -> Derivation:
    if d.state != "verified" or last.state != "verified":
        return d
    return Derivation(d.state, d.inconsistent, d.note, d.verified_tree, _verdict_summary(last), d.malformed)


# --- leaf derivation --------------------------------------------------------

def _deferral_problem(record: dict, gate: Gate) -> str | None:
    """A verified gate may defer its review only to the task's own parent (planned-child route)."""
    target = gate.verdict.deferred_to if gate.verdict else None
    if target is None:
        return None
    parent = record.get("parent")
    if parent is None:
        return f"verified gate defers its review to {target}, but the task has no parent"
    if target != parent:
        return f"verified gate defers its review to {target}, not its parent {parent}"
    return None


def _joined(*problems: str | None) -> str | None:
    return "; ".join(p for p in problems if p) or None


def _closed(record: dict, last: Gate) -> Derivation:
    if last.state != "verified":
        return Derivation("closed", f"done with last gate {last.state}")
    tree = verified_tree_of(last)
    if tree is None:
        return Derivation("closed", "verified gate without tree:<hash>")
    retro = None if retro_after(record, last) else "done without a retro: note after the verified gate"
    return Derivation("closed", _joined(_deferral_problem(record, last), retro), verified_tree=tree)


def _derive_leaf(record: dict, gs: list[Gate]) -> Derivation:
    status = record["status"]
    if status in ("dropped", "shelved"):
        return Derivation("outside", note=status)
    if not gs:
        return Derivation("captured" if status == "idea" else "outside")
    last = gs[-1]
    if status == "idea":
        return Derivation(last.state, "status idea with gate notes")
    if status == "done":
        return _closed(record, last)
    claimed = status in TODO_LIKE or status == "doing"
    if last.state == "scoped":
        if not record.get("process"):
            return Derivation("scoped", "process unset")
        return Derivation("scoped") if claimed else Derivation("scoped", f"status {status}")
    if last.state == "designed":
        if not record.get("spec"):
            return Derivation("designed", "no spec link")
        note = _binding_note(last)
        return Derivation("designed", note=note) if claimed else Derivation("designed", f"status {status}", note)
    if last.state == "planned":
        return Derivation("planned", "planned gate without step children")
    if last.state == "implementing":
        return Derivation("implementing") if status == "doing" else Derivation("implementing", f"status {status}")
    tree = verified_tree_of(last)
    if tree is None:
        return Derivation("verified", "verified gate without tree:<hash>")
    claim = None if status == "doing" else f"status {status}"
    return Derivation("verified", _joined(_deferral_problem(record, last), claim), verified_tree=tree)


# --- parent derivation ------------------------------------------------------

def passed_scoped(record: dict) -> bool:
    """Whether the record's effective history (docs/flow-machine.md state derivation) has a gate
    past scoped, so a cancelled gate does not count."""
    return any(g.state != "scoped" for g in reduce_history(record)[0])


def child_closure_problems(children: list[dict]) -> list[str]:
    problems = []
    for c in children:
        cd = derive_leaf(c)
        if cd.state == "outside" and cd.note == "dropped":
            continue
        if cd.state == "outside" and cd.note == "shelved":
            problems.append(f"child {c['id']} is shelved")
        elif cd.state != "closed":
            problems.append(f"child {c['id']} is {cd.state}")
        elif cd.inconsistent:
            problems.append(f"child {c['id']} closed (inconsistent: {cd.inconsistent})")
    return problems


def _derive_parent(record: dict, children: list[dict], gs: list[Gate]) -> Derivation:
    status = record["status"]
    if status in ("dropped", "shelved"):
        return Derivation("outside", note=status)
    if not gs:
        return Derivation("captured" if status == "idea" else "outside")
    last = gs[-1]
    if last.state in ("scoped", "designed"):
        return _derive_leaf(record, gs)
    claimed = status in TODO_LIKE or status == "doing"
    if last.state == "planned":
        active = [c for c in children if c["status"] != "dropped"]
        ungated = [c["id"] for c in active if not reduce_history(c)[0]]
        state = "implementing" if any(passed_scoped(c) for c in active) else "planned"
        note = _binding_note(last) if state == "planned" else None
        if not record.get("plan"):
            return Derivation(state, "no plan link", note)
        if ungated:
            return Derivation(state, f"child {', '.join(ungated)} has no gate notes", note)
        if status == "done":
            return Derivation("closed", "done with last gate planned")
        return Derivation(state, note=note) if claimed else Derivation(state, f"status {status}", note)
    if last.state == "implementing":
        if not is_back_edge(last):
            return Derivation("implementing", "parent implementing gate is not a reopen")
        if status == "done":
            return Derivation("closed", "done with last gate implementing")
        return Derivation("implementing") if claimed else Derivation("implementing", f"status {status}")
    # verified
    tree = verified_tree_of(last)
    if tree is None:
        return Derivation("verified", "verified gate without tree:<hash>")
    problems = child_closure_problems(children)
    if last.verdict is not None and last.verdict.deferred_to is not None:
        problems.append("a planned parent's verified gate defers its own review")
    if problems:
        state = "closed" if status == "done" else "verified"
        return Derivation(state, "; ".join(problems), verified_tree=tree)
    if status == "done":
        return _closed(record, last)
    return Derivation("verified", verified_tree=tree) if claimed else Derivation("verified", f"status {status}", verified_tree=tree)


def derive_leaf(record: dict) -> Derivation:
    gs, bad = reduce_history(record)
    d = _derive_leaf(record, gs)
    d = _with_verdict(d, gs[-1]) if gs else (_no_effective_gate(record, d) if bad else d)
    return _with_malformed(d, bad)


def derive_parent(record: dict, children: list[dict]) -> Derivation:
    gs, bad = reduce_history(record)
    d = _derive_parent(record, children, gs)
    d = _with_verdict(d, gs[-1]) if gs else (_no_effective_gate(record, d) if bad else d)
    return _with_malformed(d, bad)


def derive(show: dict, child_records: list[dict]) -> Derivation:
    if show.get("children"):
        return derive_parent(show["task"], child_records)
    return derive_leaf(show["task"])


def apply_worktree(d: Derivation, covered: str | None) -> Derivation:
    if d.state != "verified" or covered is None or d.verified_tree == covered:
        return d
    return Derivation("implementing", d.inconsistent,
                      f"verified at tree:{d.verified_tree}, covered content changed", d.verified_tree,
                      None, d.malformed)



# --- pre-write prediction ----------------------------------------------------

PROPOSED_BACK_EDGE_RE = re.compile(r"^[—-]+\s*(invalidated|reopened)(?=[:\s]|$)")
PROPOSED_STATUSES = (*TODO_LIKE, "doing")
PREDECESSORS = {
    "scoped": (None,),
    "invalidated": ("designed", "planned", "implementing", "verified"),
    "designed": ("scoped",),
    "planned": ("designed",),
    "implementing": ("scoped",),
    "reopened": ("verified",),
    "verified": ("implementing", "verified"),
    "parent verified": ("planned", "implementing", "verified"),
}


def snapshot_record(show: dict, selector: str) -> dict:
    """Require the record fields a projection reads, with a diagnostic for the selected task."""
    record = show.get("task") if isinstance(show, dict) else None
    if not isinstance(record, dict) or not isinstance(record.get("id"), str) or not isinstance(record.get("status"), str):
        raise ValueError(f"invalid task record for {selector}: expected id and status")
    notes = record.get("notes")
    if notes is not None and (not isinstance(notes, list) or any(
        not isinstance(note, dict) or not all(isinstance(note.get(key), str) for key in ("at", "text"))
        for note in notes
    )):
        raise ValueError(f"invalid notes for {selector}")
    return record


def child_ids(show: dict) -> list[str]:
    """The listed immediate children, in the Tasks response's order."""
    rows = show.get("children", [])
    if not isinstance(rows, list) or any(
        not isinstance(row, dict) or not isinstance(row.get("id"), str) or not row["id"] for row in rows
    ):
        raise ValueError(f"invalid child list for {show['task']['id']}")
    return [row["id"] for row in rows]


def _transition_problem(record: dict, children: list[dict], pending: ParsedNote, history: list[Gate]) -> str | None:
    state, status, process = pending.state, record["status"], record.get("process")
    if status not in PROPOSED_STATUSES:
        return f"status {status} cannot receive gate {state}"

    transition = state
    marker = PROPOSED_BACK_EDGE_RE.match(pending.detail)
    if marker:
        transition = marker.group(1)
        if (state, transition) not in (("scoped", "invalidated"), ("implementing", "reopened")):
            return f"{transition} marker does not apply to {state}"
        reason = pending.detail[marker.end():]
        if not reason.startswith(":") or not reason[1:].strip():
            return f"{transition} requires a nonblank reason after the colon"
    if state == "verified" and children:
        transition = "parent verified"
    prior = history[-1].state if history else None
    allowed = PREDECESSORS[transition]
    if prior not in allowed:
        expected = " or ".join(p if p else "no gate" for p in allowed)
        return f"{transition} requires predecessor {expected}; found {prior or 'no gate'}"

    if state == "scoped" and not process:
        return "process unset"
    if state in ("designed", "planned") and process != "planned":
        return f"{state} requires planned process"
    if state in ("scoped", "designed", "planned") and process == "planned":
        done = [c["id"] for c in children if c["status"] == "done" and not reduce_history(c)[0]]
        if done:
            subject = f"child {done[0]} is" if len(done) == 1 else f"children {', '.join(done)} are"
            return f"{subject} done without effective gate notes; finish the parent outside flow"

    if state == "implementing" and transition == "implementing" and children:
        return "ordinary implementing requires a direct leaf; a planned parent advances through its children"
    if state in ("implementing", "verified"):
        if not children:
            if process != "direct" or status != "doing":
                problem = f"{state} requires a direct process and status doing; found process {process or 'unset'}, status {status}"
                if process == "planned":
                    problem += (f"; a planned leaf without step children is inconsistent: when an approved plan settles "
                                f"this leaf's work, run tasks edit {record['id']} --process direct with a note citing "
                                "the plan revision; if the user chose planned for this task, a flow-off override is "
                                "the user's call")
                return problem
        elif process != "planned":
            return f"{state} requires planned process on a parent"
        elif transition == "reopened":
            return _joined(*child_closure_problems(children))
        elif state == "verified":
            last_scope = next((i for i in reversed(range(len(history))) if history[i].state == "scoped"), -1)
            if not any(gate.state == "planned" for gate in history[last_scope + 1:]):
                return "parent verified requires a planned gate in the current approval sequence"
    return None


def project_gate(show: dict, children: list[dict], texts: list[str]) -> Derivation:
    """Predict a grammar-checked gate or accepted bundle without changing the snapshot."""
    record = snapshot_record(show, "target")
    if child_ids(show) != [snapshot_record({"task": child}, "child")["id"] for child in children]:
        raise ValueError(f"incomplete or mismatched child records for {record['id']}")
    pending = parse_note(texts[0])
    if pending.kind != "gate" or any(parse_note(text).kind != "not-a-gate" for text in texts[1:]):
        raise ValueError("projection requires one gate followed by bookkeeping notes")

    problem = _transition_problem(record, children, pending, reduce_history(record)[0])
    if problem:
        return Derivation(pending.state, problem)

    notes = record.get("notes") or []
    # Derivation uses record order. Synthetic metadata never escapes the prediction.
    additions = [{"at": "", "by": "projection", "text": text} for text in texts]
    projected = derive({**show, "task": {**record, "notes": [*notes, *additions]}}, children)
    allowed = ("planned", "implementing") if pending.state == "planned" else (pending.state,)
    if not projected.inconsistent and projected.state not in allowed:
        return Derivation(projected.state, f"expected {pending.state}, derived {projected.state}")
    return projected
