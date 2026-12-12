"""`review record`: publish a reviewer's own round exactly once, through races and retries."""

from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import re
import tempfile

from flows import flow_state, task_records
from flows.commands.refusal import Refusal, Usage
from flows.review import dispatch, identity, render, rounds
from flows.review.artifacts import (
    BindingError, SecondaryError, StaleTree, bind_relayed, bind_revision, refuse_input_in_tree,
)
from flows.review.contracts import ContractError, encode, parse_review, validate_stored_review

__all__ = ["ATTEMPTS", "RejectedReview", "record"]

class RejectedReview(Refusal):
    """The exact submitted bytes or their bound revision cannot be accepted."""


ATTEMPTS = 3
ROUTES = {
    "file": "pin the reviewed revision by commit, or review the current revision",
    "pinned": "correct the pinned commit and path so they name the reviewed bytes, or review the current revision",
    "impl": "rerun from a checkout whose flow-state fingerprint matches the reviewed tree, "
            "if that tree can be reproduced, or review the current tree",
    "secondary": "name a commit that is present in that project's registered code repository",
}
OVERRIDE = re.compile(r"arm: \S+ (?:—|–|--|-) override: .+$")
SIBLINGS = ("sibling Claude subagents share their parent's session, so a second review of one revision "
            "from that session collides; the controller records each reviewer subagent's round with "
            "`review record --fallback-for claude-code:<agentId>`, the agent id from its Agent result, "
            "until relay binds each subagent (relay-d519ef)")


def _snapshot(task_id, kind, show=None):
    try:
        if show is None:
            show = task_records.show(task_id)
        return show, rounds.stored_reviews(show, kind)
    except (task_records.TasksError, ContractError) as error:
        raise Refusal(f"cannot read {task_id}: {error}; review not recorded") from error


def _retry(stored, input_sha256, session):
    """Ordinary replay matches the same input and reviewer session."""
    return next((s for s in stored if s.document["recorded"]["mode"] != "relayed"
                 and s.document["input_sha256"] == input_sha256 and s.session == session), None)


def _relayed_retry(stored, input_sha256, relay):
    for review in stored:
        recorded = review.document["recorded"]
        if recorded["mode"] != "relayed":
            continue
        prior = recorded["relay"]
        same_input = review.document["input_sha256"] == input_sha256 and prior["commit"] == relay["commit"]
        if prior["source"] == relay["source"]:
            if same_input:
                return review
            raise RejectedReview(f"{render.address(review.document)} already uses source {prior['source']!r} "
                                 "with different input; use a versioned locator for a distinct review")
        if same_input:
            raise RejectedReview(f"{render.address(review.document)} already records this input from "
                                 f"{prior['source']!r}; replay with that source")
    return None


def _relay_input(submitted, source, fallback_for, dispatch_key):
    artifact = submitted["artifact"]
    commit = artifact["ref"].get("commit") if artifact["kind"] == "impl" else None
    if source is None:
        if commit is not None:
            raise RejectedReview("an implementation commit reference requires --relayed-from")
        return None
    if fallback_for is not None or dispatch_key is not None:
        raise Usage("--relayed-from cannot be combined with --fallback-for or --dispatch-key")
    if not source.strip() or source.splitlines() != [source]:
        raise Usage("--relayed-from source must be a nonblank single line")
    if artifact["kind"] != "impl":
        raise RejectedReview("--relayed-from applies to implementation reviews")
    if commit is None:
        raise RejectedReview("--relayed-from requires an implementation commit reference")
    if "regime" in submitted:
        raise RejectedReview("relayed reviews cannot claim a review regime")
    return {"source": source, "commit": commit}


def _bind(task_id, kind, ref, checkout, relay):
    try:
        if relay is not None:
            return bind_relayed(task_id, relay["commit"], checkout)
        return bind_revision(task_id, kind, ref, checkout)
    except BindingError as error:
        refusal = RejectedReview if isinstance(error, StaleTree) else Refusal
        if relay is not None:
            route = "use the locally available reviewed commit in the active task checkout"
        elif isinstance(error, SecondaryError):
            route = ROUTES["secondary"]
        else:
            route = ROUTES["impl" if kind == "impl" else "pinned" if "commit" in ref else "file"]
        raise refusal(f"{error}. This review was never recorded: {route}") from error


def _refuse_duplicate(stored, bound, reviewer, mode):
    """One reviewer session cannot replace its own review of a revision. Only a Claude Code
    self record can be a sibling subagent under the parent's session; a fallback already
    names its reviewer, so the agent-id route is no way past this refusal."""
    session = reviewer.get("session")
    if session is None:
        return
    for review in stored:
        if review.session == session and review.revision == rounds.revision_key(bound):
            why = f"; {SIBLINGS}" if reviewer["harness"] == "claude-code" and mode == "self" else ""
            raise RejectedReview(f"{session} already recorded {render.address(review.document)} for this revision "
                          f"with different input; review not recorded{why}")


def _refuse_note_only(task_id, show):
    """A hand-written `review: impl round <n>` note as the gate window's latest round. The note
    names no tree or session, so a record now may be the same review: it would take <n+1>,
    count twice and leave <n> unresolved (flows-dcf203). The user's recorded override after
    that note is the documented recovery, and later reviews then record from <n+1>."""
    n = rounds.note_only_impl_round(show)
    if n is None:
        return
    notes = show["task"].get("notes") or []
    last = max(i for i, note in enumerate(notes) if rounds.review_note_round(note["text"]) == ("impl", n))
    if any(OVERRIDE.match(note["text"].strip()) for note in notes[last + 1:]):
        return
    raise Refusal(f"impl round {n} on {task_id} is note only: a review note with no typed record, and the "
                  f"writer cannot tell whether this is the same review. Recording it would reserve round {n + 1}, "
                  f"counting that review twice and leaving round {n} unresolved. Nothing was reserved or written. "
                  "Recover as \"Note-only review rounds\" in `docs/flow-machine.md` says; after the user's "
                  f"override is on the task, later reviews record from round {n + 1}.")


def _stored_ref(submitted, bound):
    if "tree" in bound:
        return bound
    return {**submitted, "path": bound["path"], "repository": bound["repository"], "blob": bound["blob"]}


def _build(submitted, bound, round_no, input_sha256, mode, recorder, reviewer, relay):
    document = dict(submitted)
    kind = submitted["artifact"]["kind"]
    document["artifact"] = {"kind": kind, "ref": _stored_ref(submitted["artifact"]["ref"], bound)}
    document["round"] = round_no
    document["input_sha256"] = input_sha256
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    document["recorded"] = {"at": now, "mode": mode, "recorder": recorder}
    if relay is not None:
        document["recorded"]["relay"] = relay
    document["reviewer"] = reviewer
    try:
        validate_stored_review(document)
    except ContractError as error:
        raise Refusal(f"the enriched record breaks its contract: {error}; review not recorded") from error
    return document


def _marker(document, bound):
    writer = {"command": "review", "input_sha256": document["input_sha256"]}
    if "session" in document["reviewer"]:
        writer["session"] = document["reviewer"]["session"]
    artifact = bound if "tree" in bound else {key: bound[key] for key in ("repository", "path", "blob")}
    return rounds.reservation(document["task"], document["artifact"]["kind"], document["round"], writer, artifact)


def _notes(document):
    note = render.review_note(document)
    try:
        status, line = flow_state.check_note(note)
    except flow_state.FlowStateError as error:
        raise Refusal(f"{error}; review not recorded") from error
    if (status, line) != (0, "outcome review"):
        raise Refusal(f"the projected note fails flow-state check ({line}): {note}; review not recorded")
    notes = [note]
    regime = render.regime_note(document)
    if regime is not None:
        if not render.valid_regime_note(regime):
            raise Refusal(f"the regime companion breaks obs's grammar: {regime}; review not recorded")
        notes.append(regime)
    return notes


def _publish(task_id, document, bound, notes, slot, evidence, revisions):
    """Attach marker, record and report with the notes in one call; the record's bytes."""
    kind, n = document["artifact"]["kind"], document["round"]
    data = encode(document)
    with tempfile.TemporaryDirectory(prefix="review-record-") as directory:
        files = [Path(directory) / f"round-{kind}-{n}.json", Path(directory) / f"review-{kind}-{n}.json",
                 Path(directory) / f"review-{kind}-{n}.md"]
        files[0].write_bytes(encode(_marker(document, bound)))
        files[1].write_bytes(data)
        files[2].write_bytes(render.render_report(document).encode("utf-8"))
        if slot is not None:
            name, receipt = dispatch.record_receipt(slot, document, data, evidence)
            path = Path(directory) / name
            path.write_bytes(encode(receipt))
            files.append(path)
        task_records.attach_round(task_id, files, notes, revisions=revisions)
    return data


def _print(status, document, data, *, quiet=False):
    if quiet:
        return
    print(f"{status} {render.address(document)}")
    print(render.render_handoff(document, sha256(data).hexdigest()), end="")


def record(task_id: str, file: Path, fallback_for: str | None, checkout: Path,
           dispatch_key: str | None = None, *, relayed_from: str | None = None, quiet: bool = False) -> int:
    try:
        raw = file.read_bytes()
    except OSError as error:
        raise Refusal(f"cannot read {file}: {error.strerror}") from error
    try:
        submitted = parse_review(raw, task_id)
    except ContractError as error:
        raise RejectedReview(f"{file}: {error}; review not recorded") from error
    relay = _relay_input(submitted, relayed_from, fallback_for, dispatch_key)
    recorder = identity.observe_identity()
    if relay is None:
        try:
            mode, reviewer = identity.credit(recorder, fallback_for)
        except identity.IdentityError as error:
            raise Usage(str(error)) from error
    else:
        mode = "relayed"
        reviewer = {"harness": "none", "label": "none", "limit": "Relayed review, author identity unobserved."}
    kind = submitted["artifact"]["kind"]
    if kind != "impl":
        if dispatch_key is not None:
            raise RejectedReview("--dispatch-key applies to implementation reviews")
        return _record(task_id, submitted, raw, checkout, mode, recorder, reviewer, quiet=quiet)
    if relay is None:
        # A relayed review names a historical commit, so its input file cannot move what it binds.
        try:
            refuse_input_in_tree(file, checkout)
        except BindingError as error:
            raise Refusal(f"{error}; review not recorded") from error
    evidence = dispatch.band_evidence(task_id, dispatch_key, checkout) if dispatch_key else None
    with dispatch.source(task_id) as (show, pin):
        if dispatch_key is None:
            dispatch.require_unbound(show)
        return _record(task_id, submitted, raw, checkout, mode, recorder, reviewer, show, dispatch_key, evidence,
                       relay=relay, guarded=pin is not None, quiet=quiet)


def _record(task_id, submitted, raw, checkout, mode, recorder, reviewer, show=None, dispatch_key=None,
            evidence=None, *, relay=None, guarded=False, quiet=False):
    kind = submitted["artifact"]["kind"]
    input_sha256 = sha256(raw).hexdigest()
    bound = None
    for _ in range(ATTEMPTS):
        snapshot, stored = _snapshot(task_id, kind, show)
        show = None
        slot = None
        revisions = None
        if relay is not None:
            retry = _relayed_retry(stored, input_sha256, relay)
        elif dispatch_key is None:
            retry = _retry(stored, input_sha256, reviewer.get("session"))
        else:
            _refuse_note_only(task_id, snapshot)
            slot, receipt, snapshot, revisions = dispatch.binding(snapshot, dispatch_key, reviewer, mode, input_sha256, evidence)
            retry = dispatch.replay(receipt, stored, input_sha256) if receipt else None
            if retry is None and slot["request"]["tree"] != submitted["artifact"]["ref"]["tree"]:
                raise RejectedReview("review tree does not match the dispatch binding")
        if retry is not None:
            _print("already recorded", retry.document, retry.raw, quiet=quiet)
            return 0
        if kind == "impl" and dispatch_key is None:
            _refuse_note_only(task_id, snapshot)
        if bound is None:
            bound = _bind(task_id, kind, submitted["artifact"]["ref"], checkout, relay)
        _refuse_duplicate(stored, bound, reviewer, mode)
        round_no = rounds.round_reserved(snapshot, kind) + 1
        document = _build(submitted, bound, round_no, input_sha256, mode, recorder, reviewer, relay)
        notes = _notes(document)
        try:
            if guarded and slot is None:
                _, revisions = flow_state.evaluated(snapshot)
            data = _publish(task_id, document, bound, notes, slot, evidence, revisions)
        except task_records.TasksError as error:
            dispatch.refuse_revision_conflict(error, task_id, slot)
            if error.kind == "attachment_exists" and slot is None:
                continue
            raise Refusal(f"publishing {render.address(document)} failed ({error}); rerun the same command: "
                          "it finds the round if tasks recorded it, or records it afresh") from error
        _print("recorded", document, data, quiet=quiet)
        return 0
    raise Refusal(f"{kind} round {round_no} on {task_id} was taken by another writer {ATTEMPTS} times; "
                  "review not recorded; rerun the same command")
