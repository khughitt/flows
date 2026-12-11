"""A review event's `task_decision`: the tasks named decision behind it, checked when written.

The cited decision must belong to the same task and be answered, by a kind of answer the event
may cite; its answer is the event's quote; an adoption's approval pins the adopted revision;
and who answered agrees with who the event says decided. Readers never re-check: a resolved
decision does not change (delegated review decisions design, section 3).
"""

from collections.abc import Callable
from datetime import datetime

from flows.review.artifacts import BindingError
from flows.review.contracts import ContractError

__all__ = ["check_citations"]

# The answers each event type may cite: (decision kind, resolution outcome).
CITABLE = {
    "decision": {("question", "reply"), ("suggestion", "accept"), ("suggestion", "decline")},
    "adoption": {("approval", "accept")},
}
EVENT_NAMES = {"decision": "a decision event", "adoption": "an adoption"}
MAY_CITE = {
    "decision": "a decision event cites a question's reply or a suggestion's accept or decline",
    "adoption": "an adoption cites an accepted approval",
}
QUESTION_ROUTE = (
    "an approval adopts a revision and does not rule a finding; ask the finding as a question decision "
    '(`tasks decision open <task> --kind question --origin workflow --text "<question>"`) and cite its reply'
)


def _instant(value):
    return datetime.fromisoformat(value.upper())


def _not_citable(event_type, kind, answer, label, cited):
    """The refusal for a decision the event may not cite, naming what it may: an approval never
    rules a finding, whatever its state (gate approvals design, section 1). `answer` is the
    outcome of an answered decision, None for one still open or withdrawn."""
    refused = f"{label}: {EVENT_NAMES[event_type]} cannot cite {kind} decision {cited}"
    if event_type == "decision" and kind == "approval":
        return f"{refused}: {QUESTION_ROUTE}"
    how = f" resolved by {answer}" if answer else ""
    return f"{refused}{how}; {MAY_CITE[event_type]}"


def _quote(event, resolution, label, cited):
    settlement = event.get("human") or event["delegated"]
    words = settlement.get("words")
    if words is None:
        raise ContractError(f"{label}: a delegated event citing tasks decision {cited} gives its words: "
                            "the answer's text")
    text = resolution["data"].get("text")
    if words != text:
        raise ContractError(f'{label}: the quoted words "{words}" are not the answer to tasks decision {cited}, '
                            f'"{text}"; quote the answer exactly')
    if _instant(settlement["at"]) != _instant(resolution["at"]):
        raise ContractError(f"{label}: at {settlement['at']} is not when tasks decision {cited} was answered "
                            f"({resolution['at']}); the event's time is the answer's")


def _decider(event, decision, resolution, label, cited):
    answered = resolution.get("decider", "user")
    if "human" in event:
        if answered != "user":
            raise ContractError(f"{label}: tasks decision {cited} was answered by the {answered} under a grant, "
                                "not by the user; record it as a delegated event")
        return
    delegated = event["delegated"]
    if answered != delegated["decider"]:
        who = "the user" if answered == "user" else f"the {answered}"
        raise ContractError(f"{label}: tasks decision {cited} was answered by {who}, not the {delegated['decider']}")
    if decision.get("grant") != delegated["grant"]:
        raise ContractError(f'{label}: tasks decision {cited} was delegated under grant "{decision.get("grant")}", '
                            f'not "{delegated["grant"]}"')


def _pin(revision, subject, read_blob, label, cited):
    """The approval's pin must name the adopted revision: by sha256 with its repository-relative
    path, or for a records file that path relative to the project's records directory; or by
    commit with the same path, whose blob there is the adopted blob."""
    path = revision["path"]
    if "sha256" in subject:
        prefix, _, kind = revision["repository"].partition(":")
        paths = {path} | ({path.removeprefix(f"{prefix}/")} if kind == "records" else set())
        if subject["sha256"] != revision["sha256"] or subject["path"] not in paths:
            raise ContractError(f"{label}: tasks decision {cited} does not pin the adopted revision: it names "
                                f"{subject['path']} sha256 {subject['sha256']}, the adoption {path} sha256 "
                                f"{revision['sha256']}")
        return
    if "commit" not in subject:
        raise ContractError(f"{label}: tasks decision {cited} does not pin a file revision")
    if subject["path"] != path:
        raise ContractError(f"{label}: tasks decision {cited} does not pin the adopted revision: it names "
                            f"{subject['path']}, the adoption {path}")
    try:
        blob = read_blob(revision["repository"], subject["commit"], path)
    except BindingError as error:
        raise ContractError(f"{label}: cannot read tasks decision {cited}'s pin: {error}") from error
    if blob != revision["blob"]:
        raise ContractError(f"{label}: tasks decision {cited} pins {path} at {subject['commit']}, which holds "
                            f"blob {blob}, not the adopted blob {revision['blob']}")


def check_citations(events: list[dict], decisions: list[dict],
                    read_blob: Callable[[str, str, str], str] | None) -> None:
    """Check every bound event's `task_decision` against the task's `tasks show` decisions.
    `read_blob(repository, commit, path)` returns a Git blob or raises BindingError; it is
    needed only when an adoption cites an approval pinned by commit."""
    by_id = {decision["id"]: decision for decision in decisions}
    for event in events:
        cited = event.get("task_decision")
        if cited is None:
            continue
        label = event["finding"] if event["type"] == "decision" else f"adoption of {event['revision']['path']}"
        decision = by_id.get(cited)
        if decision is None:
            raise ContractError(f"{label}: tasks decision {cited} is not a decision of this task")
        kind, resolution = decision["data"]["kind"], decision.get("resolution")
        answered = decision["state"] == "resolved" and resolution is not None
        answer = resolution["data"]["outcome"] if answered else None
        if kind not in {citable for citable, _ in CITABLE[event["type"]]}:
            # No answer makes this kind citable: say so before asking for one.
            raise ContractError(_not_citable(event["type"], kind, None if answer == "withdraw" else answer,
                                             label, cited))
        if not answered:
            raise ContractError(f"{label}: tasks decision {cited} is still open; cite it once it is answered")
        if answer == "withdraw":
            raise ContractError(f"{label}: tasks decision {cited} was withdrawn, not answered")
        if (kind, answer) not in CITABLE[event["type"]]:
            raise ContractError(_not_citable(event["type"], kind, answer, label, cited))
        _quote(event, resolution, label, cited)
        _decider(event, decision, resolution, label, cited)
        if event["type"] == "adoption":
            _pin(event["revision"], decision["subject"], read_blob, label, cited)
