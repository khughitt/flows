"""Round numbers every writer reserves, and the stored reviews a task already holds."""

import json
from pathlib import Path
import re

from flows import gate_state
from flows.review.contracts import ContractError, validate_stored_review

__all__ = [
    "StoredReview", "active_impl_rounds", "changes_round", "gate_binding", "gate_opened", "gate_round",
    "ledger_positions", "markers", "note_only_impl_round", "reservation", "review_note_round", "revision_key",
    "round_reserved", "stored_reviews",
]

REVIEW_NOTE = re.compile(r"review: (spec|plan|impl) round ([1-9]\d*) — ")
CHANGES_HEAD = re.compile(
    r"changes requested \(message: [0-9a-f-]+, surface: [a-z]+, round: (spec|plan) ([1-9]\d*)\)")
GATE = re.compile(r"gate:\s*(designed|planned)\s+(\S+)\s*(.*)$", re.S)
GATE_KIND = {"designed": "spec", "planned": "plan"}
BINDING_FIELDS = {"revision", "message", "surface", "round"}
ATTACHED = re.compile(r"attached: (\S+) \(")
ROUND_FILE = re.compile(r"(?:round|review)-(spec|plan|impl)-([1-9]\d*)\.(?:json|md)")
OLD_VERDICT = re.compile(r"verdict-([1-9]\d*)(?:-dispositions)?\.json")
REVIEW_FILE = re.compile(r"review-(spec|plan|impl)-([1-9]\d*)\.json")
MARKER_FILE = re.compile(r"round-(spec|plan|impl)-([1-9]\d*)\.json")
IMPL_EVIDENCE = {re.compile(r"round-impl-([1-9]\d*)\.json"): "marker",
                 re.compile(r"review-impl-([1-9]\d*)\.json"): "record",
                 re.compile(r"verdict-([1-9]\d*)\.json"): "verdict"}


def gate_binding(text: str) -> dict | None:
    """The binding of a typed `designed` or `planned` gate note, by the rules of
    flow/gate-notes.md: a reference, then exactly the four binding fields, the round of the
    state's kind. None for any other note."""
    match = GATE.match(text.strip())
    if not match or ":" in match.group(2) or re.fullmatch(r"[—-]+", match.group(2)):
        return None
    fields = {}
    for part in match.group(3).strip().lstrip("—-").strip().split(";"):
        name, sep, value = part.strip().partition(":")
        if not sep or name.strip() in fields:
            return None
        fields[name.strip()] = value.strip()
    if set(fields) != BINDING_FIELDS:
        return None
    if not (re.fullmatch(r"[0-9a-f]{40}", fields["revision"])
            and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", fields["message"])
            and fields["surface"] in ("phone", "desktop", "cli", "terminal")):
        return None
    round_ = re.fullmatch(r"(spec|plan) ([1-9]\d*)", fields["round"])
    if not round_ or round_.group(1) != GATE_KIND[match.group(1)]:
        return None
    return {"state": match.group(1), "kind": round_.group(1), "round": int(round_.group(2)),
            "reference": match.group(2), "revision": fields["revision"], "message": fields["message"],
            "surface": fields["surface"]}


def gate_round(text: str) -> tuple[str, int] | None:
    """The round a typed gate note reserves."""
    binding = gate_binding(text)
    return (binding["kind"], binding["round"]) if binding else None


def changes_round(text: str) -> tuple[str, int] | None:
    """The round a changes-requested note's head reserves; never its reason text."""
    head = CHANGES_HEAD.match(text.strip())
    return (head.group(1), int(head.group(2))) if head else None


def review_note_round(text: str) -> tuple[str, int] | None:
    match = REVIEW_NOTE.match(text.strip())
    return (match.group(1), int(match.group(2))) if match else None


def ledger_positions(show: dict) -> dict[str, int]:
    """Each attachment name's position in note order: the index of its first ledger note."""
    positions = {}
    for index, note in enumerate(show["task"].get("notes") or []):
        attached = ATTACHED.match(note["text"])
        if attached:
            positions.setdefault(attached.group(1), index)
    return positions


def _file_names(show):
    """Every attachment the task holds or its ledger says it once held."""
    names = {item["name"] for item in show.get("files") or []}
    for note in show["task"].get("notes") or []:
        attached = ATTACHED.match(note["text"])
        if attached:
            names.add(attached.group(1))
    return names


def round_reserved(show: dict, kind: str) -> int:
    """The highest round of a kind written or reserved by any writer (design: Rounds and writes)."""
    best = 0
    for name in _file_names(show):
        match = ROUND_FILE.fullmatch(name)
        if match and match.group(1) == kind:
            best = max(best, int(match.group(2)))
        old = OLD_VERDICT.fullmatch(name)
        if old and kind == "impl":
            best = max(best, int(old.group(1)))
    for note in show["task"].get("notes") or []:
        text = note["text"].strip()
        match = REVIEW_NOTE.match(text)
        if match and match.group(1) == kind:
            best = max(best, int(match.group(2)))
        if kind == "impl":
            continue
        reserved = changes_round(text) or gate_round(text)
        if reserved and reserved[0] == kind:
            best = max(best, reserved[1])
    return best


def revision_key(ref: dict) -> tuple:
    """What makes two bound revisions the same one: a file's repository, path and blob; an
    implementation's covered tree with each secondary repository's covered tree."""
    if "tree" not in ref:
        return (ref["repository"], ref["path"], ref["blob"])
    secondary = sorted((entry["repository"], entry["tree"]) for entry in ref.get("secondary", []))
    return (ref["tree"], *secondary)


class StoredReview:
    """One attached review record: its round, exact bytes and validated document."""

    def __init__(self, round_no, raw, document):
        self.round = round_no
        self.raw = raw
        self.document = document

    @property
    def session(self):
        return self.document["reviewer"].get("session")

    @property
    def revision(self):
        return revision_key(self.document["artifact"]["ref"])


def stored_reviews(show: dict, kind: str) -> list[StoredReview]:
    """The live review records of a kind, in round order. An unreadable one is an error: a
    retry or duplicate check that skipped it could publish a second copy of a review."""
    found = []
    for item in show.get("files") or []:
        match = REVIEW_FILE.fullmatch(item["name"])
        if not match or match.group(1) != kind:
            continue
        try:
            raw = Path(item["path"]).read_bytes()
            document = json.loads(raw)
            validate_stored_review(document)
        except (OSError, ValueError, ContractError) as error:
            raise ContractError(f"stored {item['name']} is unreadable: {error}") from error
        if document["round"] != int(match.group(2)) or document["artifact"]["kind"] != kind:
            raise ContractError(f"stored {item['name']} records {document['artifact']['kind']} "
                                f"round {document['round']}")
        found.append(StoredReview(int(match.group(2)), raw, document))
    return sorted(found, key=lambda review: review.round)


def reservation(task_id: str, kind: str, round_no: int, writer: dict, artifact: dict) -> dict:
    """The round marker both writers attach: `writer` names the command (review: its input
    digest and session; flow-gate: its question), `artifact` the canonical revision."""
    return {"schema": 1, "kind": "round-reservation", "task": task_id, "artifact_kind": kind,
            "round": round_no, "writer": writer, "artifact": artifact}


def markers(show: dict, kind: str) -> list[tuple[int, dict]]:
    """The live round markers of a kind, in round order; an unreadable one is an error."""
    found = []
    for item in show.get("files") or []:
        match = MARKER_FILE.fullmatch(item["name"])
        if not match or match.group(1) != kind:
            continue
        try:
            document = json.loads(Path(item["path"]).read_bytes())
            if not isinstance(document, dict) or not isinstance(document.get("writer"), dict):
                raise ValueError("not a round reservation")
        except (OSError, ValueError) as error:
            raise ContractError(f"round marker {item['name']} is unreadable: {error}") from error
        found.append((int(match.group(2)), document))
    return sorted(found, key=lambda pair: pair[0])


def active_impl_rounds(show: dict, opened: int) -> dict[int, set[str]]:
    """The impl rounds since the current gate opened (note index `opened`): each live marker,
    record or pre-cutover verdict attachment dated by its ledger note, and each review note.
    Evidence per round is drawn from "marker", "record", "verdict" and "note" (design: R3-5)."""
    positions = ledger_positions(show)
    rounds = {}
    for item in show.get("files") or []:
        for pattern, evidence in IMPL_EVIDENCE.items():
            match = pattern.fullmatch(item["name"])
            if match and positions.get(item["name"], -1) >= opened:
                rounds.setdefault(int(match.group(1)), set()).add(evidence)
    for note in (show["task"].get("notes") or [])[opened:]:
        address = review_note_round(note["text"])
        if address and address[0] == "impl":
            rounds.setdefault(address[1], set()).add("note")
    return rounds


def gate_opened(notes: list[dict]) -> int:
    """Where the current gate's window opens: the note after the last well-formed gate."""
    start = 0
    for i, n in enumerate(notes):
        if gate_state.parse_note(n["text"].strip()).kind == "gate":
            start = i + 1
    return start


def note_only_impl_round(show: dict) -> int | None:
    """The highest impl round in the current gate window when its only evidence is a
    `review:` note: no marker, record or pre-cutover verdict (the round `verdict note`
    refuses as note only). None when the window has no impl round or its highest is
    evidenced otherwise."""
    active = active_impl_rounds(show, gate_opened(show["task"].get("notes") or []))
    if not active:
        return None
    highest = max(active)
    return highest if active[highest] == {"note"} else None
