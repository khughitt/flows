"""`review decide`: publish one decisions set against one recorded review."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import sys
import tempfile

from flows import task_records
from flows.commands.refusal import Refusal
from flows.review import decisions, identity, rounds
from flows.review.artifacts import BindingError, SecondaryError, bind_revision, blob_at, refuse_input_in_tree
from flows.review.citations import check_citations
from flows.review.contracts import ContractError, encode, parse_decisions, validate_stored_decisions

__all__ = ["decide"]

ATTEMPTS = 3
ROUTES = {
    "file": "pin the revision by commit, or decide on the revision as it is now",
    "pinned": "correct the pinned commit and path so they name the decided bytes, or decide on the revision as it is now",
    "tree": ("record the decisions from a checkout whose flow-state fingerprint matches that tree, or omit "
             "`revision` when the event names no correction in the tree"),
    "secondary": "name a commit that is present in that project's registered code repository",
}


def _snapshot(task_id):
    try:
        show = task_records.show(task_id)
        return show, decisions.decision_sets(show)
    except (task_records.TasksError, ContractError) as error:
        raise Refusal(f"cannot read {task_id}: {error}; decisions not recorded") from error


def _review(show, kind, round_no, document):
    """The attached review these decisions answer, checked against the submitted digest."""
    try:
        review = next((r for r in rounds.stored_reviews(show, kind) if r.round == round_no), None)
    except ContractError as error:
        raise Refusal(f"{error}; decisions not recorded") from error
    if review is None:
        raise Refusal(f"{show['task']['id']} has no recorded {kind} round {round_no}; decisions not recorded")
    actual = sha256(review.raw).hexdigest()
    if document["review"]["record_sha256"] != actual:
        raise Refusal(f"record_sha256 {document['review']['record_sha256']} is not the attached "
                      f"review-{kind}-{round_no}.json ({actual}); decisions not recorded")
    return review


def _bind_events(task_id, kind, events, checkout):
    bound = []
    for event in events:
        if "revision" not in event:
            bound.append(event)
            continue
        revision = event["revision"]
        form = "tree" if "tree" in revision else "file"
        try:
            target = bind_revision(task_id, "impl" if form == "tree" else kind, revision, checkout)
        except BindingError as error:
            route = "secondary" if isinstance(error, SecondaryError) else "pinned" if "commit" in revision else form
            raise Refusal(f"{error}. This decisions set was never recorded: {ROUTES[route]}") from error
        if form == "file":
            target = {**revision, "path": target["path"], "repository": target["repository"], "blob": target["blob"]}
        bound.append({**event, "revision": target})
    return bound


def _check_bound(kind, events, show, checkout):
    """The rules that read bound revisions or other records: an adoption's accepting round and
    each `task_decision` (design sections 2 and 3)."""
    try:
        decisions.check_adoption_rounds(events, kind, rounds.stored_reviews(show, kind))
        check_citations(events, show.get("decisions") or [],
                        lambda repository, commit, path: blob_at(repository, commit, path, checkout))
    except ContractError as error:
        raise Refusal(f"{error}; decisions not recorded") from error


def _print(status, decision_set_name, address, number, data, warnings=()):
    print(f"{status} {address} set {number}")
    print(f"files:{decision_set_name} sha256:{sha256(data).hexdigest()}")
    for line in warnings:
        print(line, file=sys.stderr)


def _retry_warnings(show, kind, round_no, events):
    try:
        stored = rounds.stored_reviews(show, kind)
    except ContractError:
        return ()
    review = next((r for r in stored if r.round == round_no), None)
    return decisions.recorder_read_warnings(events, review.document) if review else ()


def decide(task_id: str, kind: str, round_no: int, file: Path, checkout: Path) -> int:
    try:
        raw = file.read_bytes()
    except OSError as error:
        raise Refusal(f"cannot read {file}: {error.strerror}") from error
    try:
        document = parse_decisions(raw, (task_id, kind, round_no))
    except ContractError as error:
        raise Refusal(f"{file}: {error}; decisions not recorded") from error
    if any("tree" in event.get("revision", {}) for event in document["events"]):
        try:
            refuse_input_in_tree(file, checkout)
        except BindingError as error:
            raise Refusal(f"{error}; decisions not recorded") from error
    input_sha256 = sha256(raw).hexdigest()
    address = f"{task_id} {kind} {round_no}"
    recorder = identity.observe_identity()
    events = None
    for _ in range(ATTEMPTS):
        show, sets = _snapshot(task_id)
        retry = next((s for s in sets if (s.kind, s.round) == (kind, round_no)
                      and s.document["input_sha256"] == input_sha256), None)
        if retry is not None:
            warnings = _retry_warnings(show, kind, round_no, retry.document["events"])
            _print("already recorded", retry.name, address, retry.number, retry.raw, warnings)
            return 0
        review = _review(show, kind, round_no, document)
        try:
            decisions.check_decisions(document, review.document, sets)
        except ContractError as error:
            raise Refusal(f"{error}; decisions not recorded") from error
        if events is None:
            events = _bind_events(task_id, kind, document["events"], checkout)
        _check_bound(kind, events, show, checkout)
        number = decisions.next_set(show, kind, round_no)
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        stored = {**document, "events": events, "recorded": {"at": now, "recorder": recorder},
                  "input_sha256": input_sha256}
        try:
            validate_stored_decisions(stored)
        except ContractError as error:
            raise Refusal(f"the enriched decisions break their contract: {error}; decisions not recorded") from error
        data = encode(stored)
        name = f"review-{kind}-{round_no}-decisions-{number}.json"
        note = decisions.decisions_note(stored, number, identity.label(recorder))
        try:
            with tempfile.TemporaryDirectory(prefix="review-decide-") as directory:
                path = Path(directory) / name
                path.write_bytes(data)
                task_records.attach_round(task_id, [path], [note])
        except task_records.TasksError as error:
            if error.kind == "attachment_exists":
                continue
            raise Refusal(f"publishing {address} set {number} failed ({error}); rerun the same command: "
                          "it finds the set if tasks recorded it, or records it afresh") from error
        _print("recorded", name, address, number, data,
               decisions.recorder_read_warnings(events, review.document))
        return 0
    raise Refusal(f"set {number} of {address} was taken by another writer {ATTEMPTS} times; "
                  "decisions not recorded; rerun the same command")
