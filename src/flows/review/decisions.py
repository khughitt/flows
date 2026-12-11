"""Decisions on recorded reviews, and each finding's history from reviewer to human.

The read model joins one task's records, decisions sets and typed gates by task, kind, round
and finding id. No event supersedes another: authority (who authorized an answer) and
outcome (what happened to the finding) are derived separately (design: Decisions).

A decision or adoption is settled by the user (`human`) or by a reviewer or agent under a
grant (`delegated`); the user's authority, wherever it exists, is the one in force
(delegated review decisions design, sections 2 and 4).
"""

from hashlib import sha256
import json
from pathlib import Path
import re

from flows.review import identity, rounds
from flows.review.contracts import ContractError, validate_stored_decisions

__all__ = [
    "DecisionSet", "check_adoption_rounds", "check_decisions", "decision_sets", "decisions_note",
    "finding_history", "next_set", "recorder_read_warnings", "task_history",
]

DECISIONS_FILE = re.compile(r"review-(spec|plan|impl)-([1-9]\d*)-decisions-([1-9]\d*)\.json")
PRIOR_REF = re.compile(r"([1-9]\d*)/([A-Z][A-Z0-9]*)")
NOTE_LABELS = ("disposition", "decision", "delegated decision", "adoption", "delegated adoption")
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


def _quoted_words(event: dict) -> str | None:
    """The words a decision or adoption quotes: the user's, or the delegate's own if given."""
    return (event.get("human") or event["delegated"]).get("words")


def _choice_source(event: dict) -> str:
    """Where a decision's choice comes from (design section 2): `words` when the quoted words
    are the choice, an option id the decider named or the whole answer; otherwise `recorder`,
    the recorder's reading of the words, as when a delegate gives none."""
    words = _quoted_words(event)
    return "words" if words is not None and words.strip() == event["choice"].strip() else "recorder"


def _one_line(text: str) -> str:
    return re.sub(r"[\r\n]+", " ", text)


def _is_recorder_read(event: dict, user_decided: set[str]) -> bool:
    return (event["type"] == "decision" and "human" in event
            and event["finding"] in user_decided and _choice_source(event) == "recorder")


def recorder_read_warnings(events: list[dict], record: dict) -> list[str]:
    """Warning lines for human decisions on user-decided impl findings whose choice is the
    recorder's reading: allowed by the record contract, refused by flow's verified gate."""
    if record["artifact"]["kind"] != "impl":
        return []
    user_decided = {f["id"] for f in record["findings"]
                    if f["kind"] == "decision" and f["decision"]["decider"] == "user"}
    warnings = []
    for event in events:
        if not _is_recorder_read(event, user_decided):
            continue
        choice = _one_line(event["choice"])
        words = _one_line(event["human"]["words"])
        warnings.append(
            f"warning: {event['finding']}'s choice {choice} is the recorder's reading of the user's "
            f"words \"{words}\"; flow's verified gate will refuse it — record the user's words as "
            "the choice, or an option id the user named"
        )
    return warnings


def _check_adoption(event):
    delegated = event.get("delegated")
    if delegated and delegated["decider"] == "reviewer" and "round" not in delegated:
        raise ContractError(f"adoption of {event['revision']['path']}: a reviewer's adoption cites the round "
                            "whose accept it records (delegated.round)")


def _check_decision(event, finding, ruled):
    fid = event["finding"]
    if "delegated" in event:
        if finding["decision"]["decider"] != "user":
            raise ContractError(f"{fid} is the author's to decide: settle it with a decided disposition, "
                                "not a delegated decision")
        if "round" in event["delegated"]:
            raise ContractError(f"{fid}: only an adoption cites a round; a delegated decision gives its "
                                "session or message")
        if fid in ruled:
            raise ContractError(f"{fid} already has the user's decision; a delegate cannot replace it, and "
                                "changing it is the user's to record")
    else:
        ruled.add(fid)
    words = _quoted_words(event)
    options = {option["id"] for option in finding["decision"].get("options", [])}
    if words is not None and words.strip() in options and event["choice"] != words.strip():
        raise ContractError(f"{fid}: the quoted words name option {words.strip()}; record choice {words.strip()}")


def _contradictions(events):
    """Each disposition of one finding whose choice differs from the decision in force when it
    was recorded, with that decision: the latest human decision, otherwise the latest delegated
    one. A disposition without a choice, or before any decision, contradicts nothing."""
    human = delegated = None
    for event in events:
        if event["type"] == "decision":
            if "human" in event:
                human = event
            else:
                delegated = event
            continue
        in_force = human or delegated
        if in_force is not None and "choice" in event and event["choice"] != in_force["choice"]:
            yield event, in_force


def _check_contradictions(added, stored):
    """A set adds no disposition that contradicts the decision in force, counting the review's
    stored sets and the document's earlier events; conflicts already stored stay as they are
    (gate approvals design, section 2)."""
    for fid in dict.fromkeys(event["finding"] for event in added if event["type"] == "disposition"):
        history = [event for event in (*stored, *added) if event.get("finding") == fid]
        for event, in_force in _contradictions(history):
            position = next((index for index, new in enumerate(added) if new is event), None)
            if position is None:
                continue
            who = "user" if "human" in in_force else in_force["delegated"]["decider"]
            chosen = in_force["choice"]
            refused = f"{fid}: this disposition names choice {event['choice']}, but the {who} chose {chosen}"
            if any(later["type"] == "decision" and later["finding"] == fid for later in added[position + 1:]):
                # The choice in force is about to change: copying it would contradict that decision.
                raise ContractError(f"{refused}, and this document's own decision on {fid} comes after it; "
                                    "put the decision before the disposition")
            raise ContractError(f"{refused}; record choice {json.dumps(chosen, ensure_ascii=False)}")


def check_decisions(document: dict, record: dict, sets: list[DecisionSet]) -> None:
    """The rules a schema cannot state: every event names a finding of this review, an owner
    only on a deferral, a decision or `decided` only on a decision finding, the rules of
    delegation (design section 2, rules 1, 2, 4 and 6), and no disposition that contradicts
    the decision in force. `sets` are the task's stored sets; this review's are read."""
    findings = {f["id"]: f for f in record["findings"]}
    review = document["review"]
    stored = [event for decision_set in sets
              if (decision_set.kind, decision_set.round) == (review["kind"], review["round"])
              for event in decision_set.document["events"]]
    ruled = {event["finding"] for event in stored if event["type"] == "decision" and "human" in event}
    for event in document["events"]:
        if event["type"] == "adoption":
            _check_adoption(event)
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
        if event["type"] == "decision":
            _check_decision(event, finding, ruled)
    _check_contradictions(document["events"], stored)


def check_adoption_rounds(events: list[dict], kind: str, reviews: list[rounds.StoredReview]) -> None:
    """Rule 3 on bound events: a delegated adoption's `round` names a recorded review of this
    task and kind that accepted the adopted revision (same repository, path and blob)."""
    by_round = {review.round: review for review in reviews}
    for event in events:
        n = event.get("delegated", {}).get("round") if event["type"] == "adoption" else None
        if n is None:
            continue
        label = f"adoption of {event['revision']['path']}"
        review = by_round.get(n)
        if review is None:
            raise ContractError(f"{label}: {kind} round {n} is not a recorded review of this task")
        verdict = review.document["verdict"]
        if verdict != "accept":
            raise ContractError(f"{label}: {kind} round {n} is a {verdict} round; a delegated adoption cites "
                                "an accepting round")
        if review.revision != _triple(event["revision"]):
            raise ContractError(f"{label}: {kind} round {n} accepted {' '.join(review.revision)}, not the "
                                f"adopted revision {' '.join(_triple(event['revision']))}")


def _note_label(event: dict) -> str:
    """How the `review decisions:` note counts an event: delegated events apart."""
    return f"delegated {event['type']}" if "delegated" in event else event["type"]


def decisions_note(document: dict, number: int, by: str) -> str:
    review = document["review"]
    labels = [_note_label(event) for event in document["events"]]
    counts = ", ".join(f"{label} {n}" for label in NOTE_LABELS if (n := labels.count(label)))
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

    def adoption(self, decision_set, event):
        """One adoption event as an authority: the user's (`adopted`) or a delegate's
        (`delegated-adoption`, with the accepting round's verdict and reviewer when it cites one)."""
        common = {"via": "decide", "set": decision_set.number, "revision": event["revision"], "scope": event["scope"]}
        if "task_decision" in event:
            common["task_decision"] = event["task_decision"]
        if "human" in event:
            return {"kind": "adopted", **common, "human": _human(event["human"])}
        delegated = event["delegated"]
        adoption = {"kind": "delegated-adoption", **common, "delegated": dict(delegated)}
        review = self.records.get((decision_set.kind, delegated.get("round")))
        if review is not None:
            adoption["review"] = {"kind": decision_set.kind, "round": review.round,
                                  "verdict": review.document["verdict"], "reviewer": review.document["reviewer"]["label"]}
        return adoption

    def adoptions(self, kind):
        """Adoptions of an exact file revision, by `decide` or a typed gate, with their note positions."""
        found = []
        for decision_set in self.sets:
            if decision_set.kind != kind:
                continue
            for index, event in enumerate(decision_set.document["events"]):
                if event["type"] == "adoption":
                    found.append(((decision_set.position, index), self.adoption(decision_set, event)))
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
            if event["type"] == "decision":
                by = "human" if "human" in event else event["delegated"]["decider"]
                event = {**event, "choice_source": _choice_source(event)}
            else:
                by = decision_set.by
            events.append(((decision_set.position, index), {"set": decision_set.number, "by": by, **event}))
    return events


def _settled(event):
    """A decision event as the authority it gives: the user's ruling or a delegate's."""
    authority = {"choice": event["choice"], "choice_source": event["choice_source"]}
    if "task_decision" in event:
        authority["task_decision"] = event["task_decision"]
    if "human" in event:
        return {"kind": "human", **authority, **_human(event["human"])}
    return {"kind": "delegated", **authority, **event["delegated"]}


def _adopting(dispositions, adoptions, kind):
    """The adoption of this kind, after a disposition, of that disposition's exact file revision."""
    for position, event in reversed(dispositions):
        revision = event.get("revision")
        if not revision or "tree" in revision:
            continue
        for at, adoption in adoptions:
            if adoption["kind"] == kind and at > position and _triple(adoption["revision"]) == _triple(revision):
                return adoption
    return None


def _authority(task, kind, finding, events):
    """The first that applies: the user's decision, the user's adoption, a delegate's decision,
    a delegate's adoption, then a proposal or the author's own (design section 4)."""
    decisions = [event for _, event in events if event["type"] == "decision"]
    dispositions = [(position, event) for position, event in events if event["type"] == "disposition"]
    human = [event for event in decisions if "human" in event]
    if human:
        return _settled(human[-1])
    adoptions = task.adoptions(kind)
    adopted = _adopting(dispositions, adoptions, "adopted")
    if adopted:
        return adopted
    delegated = [event for event in decisions if "delegated" in event]
    if delegated:
        return _settled(delegated[-1])
    adopted = _adopting(dispositions, adoptions, "delegated-adoption")
    if adopted:
        return adopted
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
    """One finding's stored dispositions that contradict the decision in force when they were
    recorded, as `show` lists them."""
    conflicts = []
    for event, in_force in _contradictions(event for _, event in events):
        by_user = "human" in in_force
        conflict = {"set": event["set"], "choice": event["choice"], "kind": "human" if by_user else "delegated",
                    "decided": in_force["choice"]}
        if not by_user:
            conflict.update(decider=in_force["delegated"]["decider"], grant=in_force["delegated"]["grant"])
        conflicts.append(conflict)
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


def _round_adoptions(task, kind, round_no):
    """The adoptions recorded against one round, in note order, findings or not (design section 4)."""
    return [task.adoption(decision_set, event) for decision_set in task.sets
            if (decision_set.kind, decision_set.round) == (kind, round_no)
            for event in decision_set.document["events"] if event["type"] == "adoption"]


def _round(task, kind, round_no):
    result = {"kind": kind, "round": round_no, "status": _status(task, kind, round_no),
              "adoptions": _round_adoptions(task, kind, round_no)}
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
