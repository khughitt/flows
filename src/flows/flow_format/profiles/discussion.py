"""The discussion profile: the draft-first discussion flow's edge predicates, stop causes and step records.

Added to the core for `"profile": "discussion"`: `source` on the flow; `closes_on` and
`predicates` on every edge; `cause` exactly on the edges into `stopped`; `mint` on
`artifact` records; `atom_id` on nodes, with one step record per node. `predicates` is
an ordered array of `[name, operand...]` over the named facts below: four predicates
whose language is this profile's own. The replay in tests/test_discuss_replay.py
projects these facts from scripted observations; this module says what each name
means and checks that every edge uses them correctly.
"""

from __future__ import annotations

import json

from ..manifest import SCHEMAS
from ..profile import Profile

__all__ = ["ARITY", "FACTS", "ROLES", "STOP_CAUSES", "TERMINALS", "exit_note", "load", "rules"]

ARITY = {"present": 1, "absent": 1, "before": 2, "equal": 2}
TERMINALS = ("synthesis", "refused", "stopped")
STOP_CAUSES = ("prerequisite", "focus-change", "write", "mismatch", "handoff")

# Note role -> the label inside its science note name, `Discussion (<label>): <focus>`.
ROLES = {"agent": "agent", "participant": "draft", "synthesis": "synthesis"}

# name -> (ordered, meaning). An ordered fact has a timeline position and may be an
# operand of `before`; every fact has a value, compared by `equal`.
FACTS: dict[str, tuple[bool, str]] = {
    "request.independent": (True, "participant exchange asking for independent reasoning"),
    "prereq.commands": (True, "successful check that science commands are reachable"),
    "prereq.project": (True, "successful check that a project is selected"),
    "prereq.failure": (True, "first failed prerequisite check; value is the check's operation label"),
    "focus.assent": (True, "participant assent to one focus; value is the agreed focus text"),
    "focus.change": (True, "participant exchange changing the agreed focus; value is the new focus"),
    "judgment.analysis": (True, "agent judgment text on focus and reasoning before its note is minted"),
    "judgment.draft": (True, "agent judgment text on the draft note's identity, text and revision"),
    "judgment.comparison": (True, "agent judgment text on the comparison the synthesis records"),
    "draft.request": (True, "agent exchange asking for the participant's draft"),
    "draft.delivery": (True, "participant exchange supplying the draft; value is the verbatim text"),
    "refusal.explanation": (True, "agent exchange explaining that independent mode is no longer possible"),
    "refusal.standard": (True, "agent exchange offering Standard discussion instead"),
    "synthesis.compose": (True, "the synthesis body as composed before its mint; value is the body"),
    "synthesis.compose.cite.agent": (False, "pinned citation of the agent note in the composed synthesis"),
    "synthesis.compose.cite.participant": (False, "pinned citation of the draft note in the composed synthesis"),
    "synthesis.readback.cite.agent": (False, "pinned citation of the agent note in the read-back synthesis"),
    "synthesis.readback.cite.participant": (False, "pinned citation of the draft note in the read-back synthesis"),
    "synthesis.readback.limit": (False, "the evidence-limit statement in the read-back synthesis"),
    "participant.readback.block": (False, "verbatim text inside the labelled block of the read-back draft note"),
    "participant.readback.attribution": (False, "the line after Focus naming whose draft it is"),
    "mint.any": (True, "the first successful note mint of any role"),
    "mints.all": (False, "unpinned addresses of every successful mint reply, in order"),
    "readbacks.all": (False, "pinned addresses of every read-back that succeeded and matched its comparison (verified), in order"),
    "failure.operation": (True, "operation label of the first failed check or failed command"),
    "stop.message": (True, "agent closing message ending the attempt"),
    "stop.minted": (False, "addresses the closing message lists as minted (empty for 'none')"),
    "stop.verified": (False, "pinned addresses the closing message lists as verified (empty for 'none')"),
    "stop.failed": (False, "operation the closing message names as failed"),
    "stop.unfinished": (False, "what the closing message says could not be done"),
    "completion.message": (True, "agent message ending a completed discussion"),
    "completion.pins": (False, "pinned addresses the completion message returns"),
}
for _role, _label in ROLES.items():
    FACTS.update({
        f"{_role}.mint": (True, f"successful `note` reply for `Discussion ({_label}): …`; value is its pinned address"),
        f"{_role}.mint.address": (False, f"unpinned address from the {_role} note's mint reply"),
        f"{_role}.mint.body": (False, f"body passed to `note` for the {_role} note"),
        f"{_role}.mint.name": (False, f"focus taken from the name passed to `note` for the {_role} note"),
        f"{_role}.readback": (True, f"successful `record` on the {_role} note's address; value is the pinned address it printed"),
        f"{_role}.readback.body": (False, f"body printed by the {_role} note's read-back"),
        f"{_role}.readback.focus": (False, f"text after `Focus: ` on the first body line of the {_role} note's read-back"),
        f"{_role}.readback.name": (False, f"focus taken from the name printed by the {_role} note's read-back"),
        f"{_role}.write.failure": (True, f"first failed `note` or `record` for the {_role} note; value is its operation label"),
        f"{_role}.mismatch": (True, f"a {_role} read-back (or, for synthesis, a composed citation) differing from what it is compared with"),
    })


def _operand_problems(edge_id: str, pred: str, operands: list) -> list[str]:
    out = []
    for op in operands:
        if not isinstance(op, str) or op not in FACTS:
            out.append(f"edge {edge_id}: [{pred}] operand {op!r} is not a recognized fact")
        elif pred == "before" and not FACTS[op][0]:
            out.append(f"edge {edge_id}: [before] operand {op!r} has no timeline position")
    return out


def rules(manifest: dict) -> list[str]:
    """Statically check every edge's cause and predicates, whether or not any replay closes it."""
    out: list[str] = []
    for edge in manifest["edges"]:
        eid = edge["id"]
        if edge["from"] in TERMINALS:
            out.append(f"edge {eid}: leaves terminal step {edge['from']!r}")
        if (edge["to"] == "stopped") != ("cause" in edge):
            out.append(f"edge {eid}: a cause is required exactly on edges to stopped")
        elif "cause" in edge and edge["cause"] not in STOP_CAUSES:
            out.append(f"edge {eid}: unknown cause {edge['cause']!r}")
        for req in edge["predicates"]:
            if not isinstance(req, list) or not req or not isinstance(req[0], str) or req[0] not in ARITY:
                out.append(f"edge {eid}: requirement {req!r} has no known predicate")
                continue
            pred, operands = req[0], req[1:]
            if len(operands) != ARITY[pred]:
                out.append(f"edge {eid}: [{pred}] takes {ARITY[pred]} operand(s), got {len(operands)}")
                continue
            out.extend(_operand_problems(eid, pred, operands))
    return out


def exit_note(edge: dict) -> str | None:
    """The stop cause selects which of several exits to `stopped` applies."""
    return f"cause: {edge['cause']}" if "cause" in edge else None


def load() -> Profile:
    """The profile, with what it adds read from its schema file. Called when a manifest
    names the profile, so no other flow and no other flow-graph verb depends on that file."""
    return Profile(
        name="discussion",
        additions=json.loads((SCHEMAS / "flow-profile-discussion.schema.json").read_text())["$defs"],
        step_records=True,
        rules=rules,
        exit_note=exit_note,
    )
