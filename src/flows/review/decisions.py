"""Decisions on recorded reviews, and each finding's history from reviewer to human.

The read model joins one task's records, decisions sets and typed gates by task, kind, round
and finding id. No event supersedes another: authority (who authorized an answer) and
outcome (what happened to the finding) are derived separately (design: Decisions).
"""

from hashlib import sha256
import json
from pathlib import Path
import re

from flows.review import identity, rounds
from flows.review.contracts import ContractError, validate_stored_decisions

__all__ = [
    "DecisionSet", "check_decisions", "decision_sets", "decisions_note", "finding_history",
    "next_set", "task_history",
]

DECISIONS_FILE = re.compile(r"review-(spec|plan|impl)-([1-9]\d*)-decisions-([1-9]\d*)\.json")
PRIOR_REF = re.compile(r"([1-9]\d*)/([A-Z][A-Z0-9]*)")
EVENT_TYPES = ("disposition", "decision", "adoption")
GATE_SCOPE = {"designed": "accepted at the designed gate", "planned": "accepted at the planned gate"}


class DecisionSet:
    """One attached decisions document and its place in the task's note order."""

    def __init__(self, kind, round_no, number, raw, document, position):
        self.kind, self.round, self.number = kind, round_no, number
        self.raw, self.document, self.position = raw, document, position

    @property
    def name(self):
        return f"review-{self.kind}-{self.round}-decisions-{self.number}.json"

    @property
    def by(self):
        return identity.label(self.document["recorded"]["recorder"])


def decision_sets(show: dict) -> list[DecisionSet]:
    """Every live decisions set, in note order; an unreadable one is an error."""
    positions = rounds.ledger_positions(show)
    found = []
    for item in show.get("files") or []:
        match = DECISIONS_FILE.fullmatch(item["name"])
        if not match:
            continue
        try:
            raw = Path(item["path"]).read_bytes()
            document = json.loads(raw)
            validate_stored_decisions(document)
        except (OSError, ValueError, ContractError) as error:
            raise ContractError(f"stored {item['name']} is unreadable: {error}") from error
        kind, round_no, number = match.group(1), int(match.group(2)), int(match.group(3))
        review = document["review"]
        if (review["kind"], review["round"]) != (kind, round_no):
            raise ContractError(f"stored {item['name']} names {review['kind']} round {review['round']}")
        found.append(DecisionSet(kind, round_no, number, raw, document, positions.get(item["name"], len(positions))))
    return sorted(found, key=lambda s: (s.position, s.number))


def next_set(show: dict, kind: str, round_no: int) -> int:
    """The next free set number for one review, counting live files and the ledger."""
    names = {item["name"] for item in show.get("files") or []} | set(rounds.ledger_positions(show))
    taken = [int(m.group(3)) for m in map(DECISIONS_FILE.fullmatch, names)
             if m and (m.group(1), int(m.group(2))) == (kind, round_no)]
    return max(taken, default=0) + 1


def check_decisions(document: dict, record: dict) -> None:
    """The rules a schema cannot state: every event names a finding of this review, an owner
    only on a deferral, and a human decision or `decided` only on a decision finding."""
    findings = {f["id"]: f for f in record["findings"]}
    for event in document["events"]:
        if event["type"] == "adoption":
            continue
        finding = findings.get(event["finding"])
        if finding is None:
            raise ContractError(f"finding {event['finding']} is not in {record['task']} "
                                f"{record['artifact']['kind']} round {record['round']}")
        if "owner" in event and event["outcome"] != "deferred":
            raise ContractError(f"{event['finding']}: only a deferred disposition names an owner")
        decided = event["type"] == "decision" or event.get("outcome") == "decided"
        if decided and finding["kind"] != "decision":
            raise ContractError(f"{event['finding']} is a defect; only a decision finding is decided")


def decisions_note(document: dict, number: int, by: str) -> str:
    review = document["review"]
    counts = ", ".join(f"{kind} {n}" for kind in EVENT_TYPES
                       if (n := sum(e["type"] == kind for e in document["events"])))
    return f"review decisions: {review['kind']} round {review['round']} set {number} — {counts}; by: {by}"


# --- the read model -----------------------------------------------------------------------

def _triple(revision):
    return (revision["repository"], revision["path"], revision["blob"])


def _human(source):
    return {key: source[key] for key in ("words", "session", "message", "at") if key in source}


class _Task:
    """One `tasks show` snapshot, read once for every round of the history."""

    def __init__(self, show):
        self.show = show
        self.notes = [note["text"].strip() for note in show["task"].get("notes") or []]
        self.records = {(kind, r.round): r for kind in ("spec", "plan", "impl")
                        for r in rounds.stored_reviews(show, kind)}
        self.sets = decision_sets(show)
        self.markers = {(kind, n): doc for kind in ("spec", "plan", "impl") for n, doc in rounds.markers(show, kind)}
        self.gates = self._gates()

    def _gates(self):
        gates = []
        for index, text in enumerate(self.notes):
            binding = rounds.gate_binding(text)
            if binding is None:
                continue
            marker = next((doc for (kind, _), doc in self.markers.items()
                           if kind == binding["kind"] and doc["writer"].get("question") == binding["message"]), None)
            gate = {"kind": binding["kind"], "round": binding["round"], "state": binding["state"],
                    "message": binding["message"], "surface": binding["surface"], "position": index}
            if marker and "repository" in marker["artifact"]:
                gate.update(linked=True, **marker["artifact"])
            else:
                gate.update(linked=False, reason="approval not linked: repository unknown")
            gates.append(gate)
        return gates

    def adoptions(self, kind):
        """Human adoptions of an exact file revision, with their note positions."""
        found = []
        for decision_set in self.sets:
            if decision_set.kind != kind:
                continue
            for index, event in enumerate(decision_set.document["events"]):
                if event["type"] == "adoption":
                    found.append(((decision_set.position, index), {
                        "kind": "adopted", "via": "decide", "set": decision_set.number,
                        "revision": event["revision"], "scope": event["scope"], "human": _human(event["human"])}))
        for gate in self.gates:
            if gate["kind"] == kind and gate["linked"]:
                found.append(((gate["position"], 0), {
                    "kind": "adopted", "via": "gate", "revision": {k: gate[k] for k in ("repository", "path", "blob")},
                    "scope": GATE_SCOPE[gate["state"]], "message": gate["message"], "surface": gate["surface"]}))
        return found


def _events(task, kind, round_no, finding_id):
    events = []
    for decision_set in task.sets:
        if (decision_set.kind, decision_set.round) != (kind, round_no):
            continue
        for index, event in enumerate(decision_set.document["events"]):
            if event.get("finding") != finding_id:
                continue
            by = "human" if event["type"] == "decision" else decision_set.by
            events.append(((decision_set.position, index), {"set": decision_set.number, "by": by, **event}))
    return events


def _authority(task, kind, finding, events):
    decisions = [event for _, event in events if event["type"] == "decision"]
    if decisions:
        human = decisions[-1]
        return {"kind": "human", "choice": human["choice"], **_human(human["human"])}
    dispositions = [(position, event) for position, event in events if event["type"] == "disposition"]
    adoptions = task.adoptions(kind)
    for position, event in reversed(dispositions):
        revision = event.get("revision")
        if not revision or "tree" in revision:
            continue
        for at, adoption in adoptions:
            if at > position and _triple(adoption["revision"]) == _triple(revision):
                return adoption
    if not dispositions:
        return {"kind": "none"}
    decider = finding["decision"]["decider"] if finding["kind"] == "decision" else "author"
    return {"kind": "proposed" if decider == "user" else "author", "by": dispositions[-1][1]["by"]}


def _outcome(events):
    dispositions = [event for _, event in events if event["type"] == "disposition"]
    if not dispositions:
        return None
    latest = dispositions[-1]
    return {key: latest[key] for key in ("outcome", "choice", "owner", "revision") if key in latest}


def _conflicts(events):
    conflicts, human = [], None
    for _, event in events:
        if event["type"] == "decision":
            human = event["choice"]
        elif human is not None and "choice" in event and event["choice"] != human:
            conflicts.append({"set": event["set"], "choice": event["choice"], "human_choice": human})
    return conflicts


def _rechecks(task, kind, round_no, finding_id):
    found = []
    for (other_kind, later), review in sorted(task.records.items()):
        if other_kind != kind or later <= round_no:
            continue
        for prior in review.document["prior"]:
            if prior["ref"] == f"{round_no}/{finding_id}":
                found.append({"round": later, **{k: prior[k] for k in ("status", "method", "note") if k in prior}})
    return found


def _prior(task, kind, prior):
    entry = dict(prior)
    match = PRIOR_REF.fullmatch(prior["ref"])
    if match is None:
        entry["link"] = "legacy label"
    else:
        earlier, finding_id = int(match.group(1)), match.group(2)
        review = task.records.get((kind, earlier))
        finding = review and next((f for f in review.document["findings"] if f["id"] == finding_id), None)
        if review is None:
            entry["link"] = f"pre-cutover round {earlier}"
        elif finding is None:
            entry["link"] = f"round {earlier} has no finding {finding_id}"
        else:
            entry["target"] = {"round": earlier, "finding": finding_id, "title": finding["title"]}
            entry["link"] = f"round {earlier} {finding_id}: {finding['title']}"
            return entry
    entry["label"] = f"{prior['ref']} ({entry['link']})"
    return entry


def _status(task, kind, round_no):
    has_note = any(rounds.review_note_round(text) == (kind, round_no) for text in task.notes)
    gate_note = any((rounds.gate_round(text) or rounds.changes_round(text)) == (kind, round_no) for text in task.notes)
    if (kind, round_no) in task.records:
        return "recorded" if has_note else "damaged: record without a note"
    marker = task.markers.get((kind, round_no))
    if marker is not None:
        if marker["writer"].get("command") == "flow-gate" and gate_note:
            return "human gate"
        return "damaged: marker without a record or gate note"
    if gate_note:
        return "pre-cutover gate"
    if kind == "impl" and f"verdict-{round_no}.json" in rounds.ledger_positions(task.show):
        return "pre-cutover verdict"
    return "note only"


def _round(task, kind, round_no):
    result = {"kind": kind, "round": round_no, "status": _status(task, kind, round_no)}
    review = task.records.get((kind, round_no))
    if review is None:
        result["notes"] = [text for text in task.notes
                           if kind_round_of(text) == (kind, round_no)]
        return result
    record = review.document
    result.update(
        verdict=record["verdict"], reviewer=record["reviewer"], recorded=record["recorded"],
        record_sha256=sha256(review.raw).hexdigest(), revision=record["artifact"]["ref"],
        summary=record["summary"], consequences=record["consequences"], limits=record["limits"],
        prior=[_prior(task, kind, prior) for prior in record["prior"]], findings=[])
    if "prior_scope" in record:
        result["prior_scope"] = record["prior_scope"]
    for finding in record["findings"]:
        events = _events(task, kind, round_no, finding["id"])
        result["findings"].append({
            **finding,
            "events": [event for _, event in events],
            "authority": _authority(task, kind, finding, events),
            "outcome": _outcome(events),
            "conflicts": _conflicts(events),
            "rechecks": _rechecks(task, kind, round_no, finding["id"]),
        })
    return result


def kind_round_of(text: str) -> tuple[str, int] | None:
    """The round a review, gate or changes-requested note belongs to, if any."""
    return rounds.review_note_round(text) or rounds.gate_round(text) or rounds.changes_round(text)


def _round_numbers(task, kind):
    numbers = {n for (k, n) in task.records if k == kind} | {n for (k, n) in task.markers if k == kind}
    numbers |= {address[1] for address in map(kind_round_of, task.notes) if address and address[0] == kind}
    if kind == "impl":
        numbers |= {int(m.group(1)) for m in map(re.compile(r"verdict-([1-9]\d*)\.json").fullmatch,
                                                 rounds.ledger_positions(task.show)) if m}
    return sorted(numbers)


def task_history(show: dict, kind: str | None = None, round_no: int | None = None) -> dict:
    """Every round of a task with each finding's events, authority, outcome and rechecks."""
    task = _Task(show)
    kinds = [kind] if kind else ["spec", "plan", "impl"]
    selected = [_round(task, k, n) for k in kinds for n in _round_numbers(task, k)
                if round_no is None or n == round_no]
    gates = [{key: value for key, value in gate.items() if key != "position"} for gate in task.gates
             if gate["kind"] in kinds and (round_no is None or gate["round"] == round_no)]
    return {"task": show["task"]["id"], "rounds": selected, "gates": gates}


def finding_history(show: dict, kind: str, round_no: int) -> dict:
    """One round's record and each finding's derived history: the gate's read model."""
    return _round(_Task(show), kind, round_no)
