"""Replay scripted discussions against the predicates declared on flow/discuss/flow.json's edges.

Each event names the edge it claims to close and carries ordered observations:
exchanges, simulated command replies, agent judgments and checks. The replay
projects facts from the observations accumulated so far and evaluates the
claimed edge's `predicates` list. Command replies are simulated in the shapes of
science 4410245 (python/tests/test_cmd_note.py for the mint reply;
python/src/science/commands/record.py `_coord_blocks` for the read-back).
"""

from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from flows.flow_format.profiles.discussion import ARITY, FACTS, ROLES, TERMINALS

ROOT = Path(__file__).resolve().parents[1]
GRAPH = json.loads((ROOT / "flow" / "discuss" / "flow.json").read_text())
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "discuss"
FIRST = json.loads((FIXTURES / "first.json").read_text())["events"]
SECOND = json.loads((FIXTURES / "second.json").read_text())["events"]


class Rejected(Exception):
    def __init__(self, edge: str, requirement, reason: str):
        super().__init__(f"{edge}: {requirement} — {reason}")
        self.edge, self.requirement, self.reason = edge, requirement, reason


@dataclass
class Replay:
    state: str
    closed: list[tuple[str, int]] = field(default_factory=list)
    facts: dict = field(default_factory=dict)


NAME_RE = re.compile(r"^Discussion \((agent|draft|synthesis)\): (.+)$")
MINT_RE = re.compile(r"^\[note\] \S+ uid=(?P<uid>[0-9a-f]{32})\n(?P<name>[^\n]+)\naddress: (?P<address>coord:\S+)\n"
                     r"pinned: (?P<pinned>coord:\S+)\n\Z")
RECORD_RE = re.compile(r"^note:\n  address: (?P<address>coord:\S+)\n  pinned: (?P<pinned>coord:\S+)\n"
                       r"  uid: (?P<uid>[0-9a-f]{32})\n  name: (?P<name>[^\n]+)\n(?:  \S[^\n]*\n)*## body\n(?P<body>.*)\n\Z", re.S)
PIN_RE = re.compile(r"coord:[0-9a-f]{32}/[0-9a-f]{32}@[0-9a-f]{32}")
BLOCK_RE = re.compile(r"^--- begin draft \(verbatim\) ---\n(?P<block>.*)\n--- end draft ---$", re.S | re.M)
LABEL_ROLE = {label: role for role, label in ROLES.items()}


def _focus_line(body: str) -> str | None:
    first = body.split("\n", 1)[0]
    return first[len("Focus: "):] if first.startswith("Focus: ") else None


def _cites(body: str, mint_address) -> str | None:
    if mint_address is None:
        return None
    return next((p for p in PIN_RE.findall(body) if p.rsplit("@", 1)[0] == mint_address), None)


def _addresses(line: str) -> tuple[str, ...]:
    line = line.strip()
    return () if line == "none" else tuple(a.strip() for a in line.split(","))


def project(observations: list[dict]) -> dict[str, tuple]:
    """Facts as name -> (value, position); position is None for unordered facts."""
    facts: dict[str, tuple] = {}
    mints: list[str] = []
    readbacks: list[str] = []

    def put(name: str, value, pos) -> None:
        assert name in FACTS, f"projection produced an unrecognized fact {name!r}"
        if name not in facts:  # the first observation of a fact is the one that counts
            facts[name] = (value, pos if FACTS[name][0] else None)

    def failure(label: str, pos: int) -> None:
        put("failure.operation", label, pos)

    def value(name: str):
        return facts[name][0] if name in facts else None

    for pos, o in enumerate(observations):
        kind = o["kind"]
        if kind == "exchange":
            act, text = o["act"], o["text"]
            if o["actor"] == "participant":
                names = {"request-independent": "request.independent", "focus-assent": "focus.assent",
                         "focus-change": "focus.change", "draft-delivery": "draft.delivery"}
            else:
                names = {"draft-request": "draft.request", "refusal-explanation": "refusal.explanation",
                         "standard-offer": "refusal.standard", "stop-message": "stop.message",
                         "completion": "completion.message"}
            if act in names:
                put(names[act], text, pos)
            if o["actor"] == "agent" and act == "stop-message":
                lines = dict(line.split(": ", 1) for line in text.split("\n") if ": " in line)
                if "Minted" in lines:
                    put("stop.minted", _addresses(lines["Minted"]), pos)
                if "Verified" in lines:
                    put("stop.verified", _addresses(lines["Verified"]), pos)
                if "Failed" in lines:
                    put("stop.failed", lines["Failed"], pos)
                if lines.get("Not done"):
                    put("stop.unfinished", lines["Not done"], pos)
            if o["actor"] == "agent" and act == "completion":
                put("completion.pins", tuple(PIN_RE.findall(text)), pos)
        elif kind == "judgment":
            if o["actor"] == "agent" and o["text"].strip():
                put(f"judgment.{o['about']}", o["text"], pos)
        elif kind == "check":
            # Only a failed check is evidence here; the edge verifies the cause independently.
            if o["actor"] == "agent" and o["ok"] is False:
                failure(f"check {o['name']}", pos)
        elif kind == "compose":
            put("synthesis.compose", o["body"], pos)
            for side in ("agent", "participant"):
                cite = _cites(o["body"], value(f"{side}.mint.address"))
                if cite is not None:
                    put(f"synthesis.compose.cite.{side}", cite, pos)
            if (value("synthesis.compose.cite.agent"), value("synthesis.compose.cite.participant")) != (
                    value("agent.readback"), value("participant.readback")):
                put("synthesis.mismatch", "composed citation differs from a verified pin", pos)
        elif kind == "command" and o["command"] == "project":
            if "reply" not in o:
                put("prereq.failure", "check commands", pos)
                failure("check commands", pos)
                continue
            put("prereq.commands", "reply", pos)
            if o["reply"].startswith("selected: coord:"):
                put("prereq.project", o["reply"].split("\n", 1)[0], pos)
            else:
                put("prereq.failure", "check project", pos)
                failure("check project", pos)
        elif kind == "command" and o["command"] == "note":
            m = NAME_RE.match(o["args"]["name"])
            if not m:
                continue
            role, focus = LABEL_ROLE[m.group(1)], m.group(2)
            reply = MINT_RE.match(o.get("reply", ""))
            if reply is None or reply["name"] != o["args"]["name"] or reply["pinned"] != f"{reply['address']}@{reply['uid']}":
                put(f"{role}.write.failure", f"note {o['args']['name']}", pos)
                failure(f"note {o['args']['name']}", pos)
                continue
            put("mint.any", reply["pinned"], pos)
            put(f"{role}.mint", reply["pinned"], pos)
            put(f"{role}.mint.address", reply["address"], pos)
            put(f"{role}.mint.body", o["args"]["body"], pos)
            put(f"{role}.mint.name", focus, pos)
            mints.append(reply["address"])
        elif kind == "command" and o["command"] == "record":
            address = o["args"]["address"]
            role = next((r for r in ROLES if value(f"{r}.mint.address") == address), None)
            if role is None:
                continue  # a read of the focus or its context, not of a minted note
            reply = RECORD_RE.match(o.get("reply", ""))
            if reply is None or reply["address"] != address or reply["pinned"] != f"{address}@{reply['uid']}":
                put(f"{role}.write.failure", f"record {address}", pos)
                failure(f"record {address}", pos)
                continue
            body, m = reply["body"], NAME_RE.match(reply["name"])
            put(f"{role}.readback", reply["pinned"], pos)
            put(f"{role}.readback.body", body, pos)
            if m and LABEL_ROLE[m.group(1)] == role:
                put(f"{role}.readback.name", m.group(2), pos)
            if (focus := _focus_line(body)) is not None:
                put(f"{role}.readback.focus", focus, pos)
            differs = (reply["pinned"], body) != (value(f"{role}.mint"), value(f"{role}.mint.body"))
            if role == "participant":
                lines = body.split("\n")
                if len(lines) > 1 and lines[1].strip():
                    put("participant.readback.attribution", lines[1], pos)
                block = BLOCK_RE.search(body)
                if block:
                    put("participant.readback.block", block["block"], pos)
                differs = differs or (block["block"] if block else None) != value("draft.delivery")
            if role == "synthesis":
                for side in ("agent", "participant"):
                    cite = _cites(body, value(f"{side}.mint.address"))
                    if cite is not None:
                        put(f"synthesis.readback.cite.{side}", cite, pos)
                    differs = differs or cite != value(f"{side}.readback")
                limit = next((line for line in body.split("\n") if line.startswith("Evidence limit:")), None)
                if limit:
                    put("synthesis.readback.limit", limit, pos)
            if differs:
                put(f"{role}.mismatch", "read-back differs from what it is compared with", pos)
            else:
                readbacks.append(reply["pinned"])  # verified: the read-back matched its comparison
    facts["mints.all"] = (tuple(mints), None)
    facts["readbacks.all"] = (tuple(readbacks), None)
    return facts


def evaluate(edge_id: str, requirement, facts: dict) -> None:
    if not isinstance(requirement, list) or not requirement or requirement[0] not in ARITY:
        raise Rejected(edge_id, requirement, "unknown predicate")
    pred, operands = requirement[0], requirement[1:]
    if len(operands) != ARITY[pred] or any(op not in FACTS for op in operands):
        raise Rejected(edge_id, requirement, "malformed operands")
    if pred == "present":
        if operands[0] not in facts:
            raise Rejected(edge_id, requirement, f"{operands[0]} is not observed")
        return
    if pred == "absent":
        if operands[0] in facts:
            raise Rejected(edge_id, requirement, f"{operands[0]} is observed at position {facts[operands[0]][1]}")
        return
    missing = [op for op in operands if op not in facts]
    if missing:
        raise Rejected(edge_id, requirement, f"unresolved: {', '.join(missing)}")
    (left, lpos), (right, rpos) = facts[operands[0]], facts[operands[1]]
    if pred == "before":
        if lpos is None or rpos is None:
            raise Rejected(edge_id, requirement, "an operand has no position")
        if not lpos < rpos:
            raise Rejected(edge_id, requirement, f"{operands[0]} at {lpos} is not before {operands[1]} at {rpos}")
    elif left != right:
        raise Rejected(edge_id, requirement, f"{left!r} != {right!r}")


def replay(graph: dict, events: list[dict]) -> Replay:
    """Close each claimed edge from the start state, or reject at the first unmet requirement."""
    edges = {e["id"]: e for e in graph["edges"]}
    result = Replay(state="request")
    observations: list[dict] = []
    for event in events:
        claimed = event["edge"]
        if result.state in TERMINALS:
            raise Rejected(claimed, None, f"event after terminal state {result.state}")
        if claimed not in edges:
            raise Rejected(claimed, None, "unknown edge")
        edge = edges[claimed]
        if edge["from"] != result.state:
            raise Rejected(claimed, None, f"edge leaves {edge['from']}, not the current state {result.state}")
        observations += event["observations"]
        facts = project(observations)
        for requirement in edge["predicates"]:
            evaluate(claimed, requirement, facts)
        result.state, result.facts = edge["to"], facts
        result.closed.append((claimed, len(edge["predicates"])))
    return result


# ---- the trace builders --------------------------------------------------------------

def obs(events: list[dict], edge: str) -> list[dict]:
    return copy.deepcopy(next(e for e in events if e["edge"] == edge)["observations"])


def find(observations: list[dict], **match) -> dict:
    return copy.deepcopy(next(o for o in observations if all(o.get(k) == v for k, v in match.items())))


ALL = FIRST + SECOND
REQUEST = find(obs(FIRST, "request-focus"), act="request-independent")
PROJECT = find(obs(FIRST, "request-focus"), command="project")
PROPOSAL = find(obs(FIRST, "request-focus"), act="focus-proposal")
ANALYSIS = find(obs(FIRST, "focus-agent"), kind="judgment")
AGENT_NOTE = find(obs(FIRST, "focus-agent"), command="note")
AGENT_RECORD = find(obs(FIRST, "focus-agent"), command="record")
DELIVERY = find(obs(SECOND, "agent-participant"), act="draft-delivery")
COMPARISON = find(obs(SECOND, "participant-synthesis"), about="comparison")
COMPOSE = find(obs(SECOND, "participant-synthesis"), kind="compose")
AGENT_ADDRESS = AGENT_NOTE["reply"].split("address: ")[1].split("\n")[0]
AGENT_PIN = AGENT_RECORD["reply"].split("pinned: ")[1].split("\n")[0]
DRAFT_ADDRESS = find(obs(SECOND, "agent-participant"), command="note")["reply"].split("address: ")[1].split("\n")[0]
DRAFT_PIN = find(obs(SECOND, "agent-participant"), command="record")["reply"].split("pinned: ")[1].split("\n")[0]


def say(actor: str, act: str, text: str) -> dict:
    return {"kind": "exchange", "actor": actor, "act": act, "text": text}


def failed_check(name: str, output: str) -> dict:
    return {"kind": "check", "actor": "agent", "name": name, "ok": False, "output": output}


def closing(cause: str, minted: list[str], verified: list[str], failed: str, unfinished: str) -> dict:
    return say("agent", "stop-message", "\n".join([
        f"Stopped: {cause}",
        f"Minted: {', '.join(minted) or 'none'}",
        f"Verified: {', '.join(verified) or 'none'}",
        f"Failed: {failed}",
        f"Not done: {unfinished}",
    ]))


REFUSAL = [say("agent", "refusal-explanation", "Your draft is already here, so my analysis could no longer be independent of it."),
           say("agent", "standard-offer", "I can run a Standard discussion of the same focus instead, if you want.")]
FOCUS_TEXT = find(obs(FIRST, "request-focus"), act="focus-assent")["text"]
WRONG_REVISION = AGENT_PIN.rsplit("@", 1)[0] + "@" + "f" * 32
FAILED_RECORD = {"kind": "command", "command": "record", "args": {"address": AGENT_ADDRESS},
                 "error": "kernel-refused: the coordination view is unavailable (simulated)"}


def with_wrong_agent_pin(body: str) -> str:
    return body.replace(AGENT_PIN, WRONG_REVISION)


STOPS = {
    "missing prerequisite": ([
        {"edge": "request-stopped-prerequisite", "observations": [
            REQUEST, {"kind": "command", "command": "project", "args": {}, "reply": "selected: none\n"},
            closing("no project is selected; run project-select", [], [], "check project", "the whole discussion")]}],
        "request-stopped-prerequisite"),
    "changed focus": (copy.deepcopy(FIRST) + [
        {"edge": "agent-stopped-focus-change", "observations": [
            say("participant", "focus-change", "Actually, let's discuss whether the racks reduced theft."),
            failed_check("focus", "the focus changed after the agent note was pinned"),
            closing("the focus changed", [AGENT_ADDRESS], [AGENT_PIN], "check focus",
                    "the draft note and synthesis for the agreed focus")]}],
        "agent-stopped-focus-change"),
    "failed read-back after mint": ([
        copy.deepcopy(FIRST[0]),
        {"edge": "focus-stopped-write", "observations": [
            ANALYSIS, AGENT_NOTE, FAILED_RECORD,
            closing("the agent note could not be read back", [AGENT_ADDRESS], [], f"record {AGENT_ADDRESS}",
                    "verify the agent note; the draft note and synthesis")]}],
        "focus-stopped-write"),
    "pin mismatch": (copy.deepcopy(FIRST) + [copy.deepcopy(SECOND[0])] + [
        {"edge": "participant-stopped-mismatch", "observations": [
            COMPARISON, dict(COMPOSE, body=with_wrong_agent_pin(COMPOSE["body"])),
            failed_check("citation", f"composed citation {WRONG_REVISION} is not the verified pin {AGENT_PIN}"),
            closing("a synthesis citation did not match its verified pin", [AGENT_ADDRESS, DRAFT_ADDRESS],
                    [AGENT_PIN, DRAFT_PIN], "check citation", "the synthesis note")]}],
        "participant-stopped-mismatch"),
    "agent read-back at another revision": ([
        copy.deepcopy(FIRST[0]),
        {"edge": "focus-stopped-mismatch", "observations": [
            ANALYSIS, AGENT_NOTE,
            dict(AGENT_RECORD, reply=AGENT_RECORD["reply"].replace(AGENT_PIN.rsplit("@", 1)[1], "f" * 32)),
            failed_check("readback", f"the read-back printed {WRONG_REVISION}, not the minted {AGENT_PIN}"),
            closing("the agent note's read-back did not match its mint", [AGENT_ADDRESS], [], "check readback",
                    "verify the agent note; the draft note and synthesis")]}],
        "focus-stopped-mismatch"),
    "draft between mint and read-back": ([
        copy.deepcopy(FIRST[0]),
        {"edge": "focus-stopped-handoff", "observations": [
            ANALYSIS, AGENT_NOTE, DELIVERY,
            failed_check("handoff", "the draft arrived after the agent mint and before its read-back"),
            closing("the draft arrived before the agent note was verified", [AGENT_ADDRESS], [], "check handoff",
                    "verify the agent note; the draft note and synthesis")]}],
        "focus-stopped-handoff"),
}

REFUSALS = {
    "draft in the request": ([
        {"edge": "request-refused", "observations": [REQUEST, DELIVERY] + REFUSAL}], "request-refused"),
    "draft during focus negotiation": ([
        {"edge": "request-refused", "observations": [REQUEST, PROJECT, PROPOSAL, DELIVERY] + REFUSAL}], "request-refused"),
    "draft after focus agreement": ([
        copy.deepcopy(FIRST[0]), {"edge": "focus-refused", "observations": [DELIVERY] + REFUSAL}], "focus-refused"),
}


def show(case: str, result: Replay) -> None:
    for edge_id, count in result.closed:
        print(f"case {case}: {edge_id} closed ({count} requirements met)")
    print(f"case {case}: state {result.state}")


def show_rejection(case: str, rejected: Rejected) -> None:
    print(f"case {case}: rejected at {rejected.edge}: {json.dumps(rejected.requirement)} — {rejected.reason}")


def expect_rejection(case: str, graph: dict, events: list[dict], edge: str, requirement) -> Rejected:
    with pytest.raises(Rejected) as caught:
        replay(graph, events)
    show_rejection(case, caught.value)
    assert (caught.value.edge, caught.value.requirement) == (edge, requirement)
    return caught.value


# ---- success ---------------------------------------------------------------------------

def test_ordered_discussion():
    first = replay(GRAPH, FIRST)
    show("ordered, first part", first)
    assert first.state == "agent"  # the part boundary leaves the discussion open
    assert first.state not in TERMINALS
    assert first.facts["mints.all"][0] == (AGENT_ADDRESS,)
    assert first.facts["readbacks.all"][0] == (AGENT_PIN,)

    both = replay(GRAPH, FIRST + SECOND)
    show("ordered, both parts", both)
    assert both.state == "synthesis"
    assert [edge for edge, _ in both.closed] == ["request-focus", "focus-agent", "agent-participant", "participant-synthesis"]
    pins = both.facts["readbacks.all"][0]
    assert len(pins) == len(set(pins)) == 3
    assert both.facts["completion.pins"][0] == pins
    assert both.facts["synthesis.readback.cite.agent"][0] == AGENT_PIN
    assert both.facts["synthesis.readback.cite.participant"][0] == DRAFT_PIN
    assert "\n\n" in both.facts["participant.readback.block"][0]  # verbatim line breaks survive


def test_replay_rejects_invalid_completion():
    early = copy.deepcopy(FIRST + SECOND)
    early[1]["observations"].insert(2, DELIVERY)  # after the agent mint, before its read-back
    early[2]["observations"] = [o for o in early[2]["observations"] if o.get("act") != "draft-delivery"]
    expect_rejection("delivery moved before the agent read-back", GRAPH, early, "focus-agent", ["absent", "draft.delivery"])

    unrequested = copy.deepcopy(FIRST + SECOND)
    ob = unrequested[2]["observations"]
    ob[0], ob[1] = ob[1], ob[0]  # delivery before the draft request
    expect_rejection("delivery before the draft request", GRAPH, unrequested, "agent-participant",
                     ["before", "draft.request", "draft.delivery"])

    wrong = copy.deepcopy(FIRST + SECOND)
    for o in wrong[3]["observations"]:
        if o.get("kind") == "compose":
            o["body"] = with_wrong_agent_pin(o["body"])
        if o.get("command") == "note":
            o["args"]["body"] = with_wrong_agent_pin(o["args"]["body"])
        if o.get("command") == "record":
            o["reply"] = with_wrong_agent_pin(o["reply"])
    expect_rejection("synthesis cites the wrong revision of the agent note", GRAPH, wrong, "participant-synthesis",
                     ["equal", "synthesis.compose.cite.agent", "agent.readback"])


# ---- refusal and stop ------------------------------------------------------------------

@pytest.mark.parametrize("case", list(REFUSALS))
def test_refused_discussion(case):
    events, edge = REFUSALS[case]
    result = replay(GRAPH, events)
    show(case, result)
    assert (result.state, result.closed[-1][0]) == ("refused", edge)
    assert result.facts["mints.all"][0] == ()


def test_refusal_after_a_mint_is_rejected():
    events = [copy.deepcopy(FIRST[0]), {"edge": "focus-refused", "observations": [ANALYSIS, AGENT_NOTE, DELIVERY] + REFUSAL}]
    expect_rejection("refusal claimed after the agent mint", GRAPH, events, "focus-refused", ["absent", "mint.any"])


@pytest.mark.parametrize("case", list(STOPS))
def test_stopped_discussion(case):
    events, edge = STOPS[case]
    result = replay(GRAPH, events)
    show(case, result)
    assert (result.state, result.closed[-1][0]) == ("stopped", edge)


def test_a_changed_focus_cannot_resume_the_earlier_draft():
    events = copy.deepcopy(FIRST + SECOND)
    events[2]["observations"].insert(0, say("participant", "focus-change", "Actually, let's discuss whether the racks reduced theft."))
    expect_rejection("draft resumed after a focus change", GRAPH, events, "agent-participant", ["absent", "focus.change"])
    # Without that requirement the same trace would pass this edge: the graph, not the trace, rejects it.
    graph = copy.deepcopy(GRAPH)
    target = next(e for e in graph["edges"] if e["id"] == "agent-participant")
    target["predicates"].remove(["absent", "focus.change"])
    assert replay(graph, events[:3]).state == "participant"


def test_stop_message_omitting_a_partial_mint_is_rejected():
    events = copy.deepcopy(STOPS["failed read-back after mint"][0])
    events[-1]["observations"][-1] = closing("the agent note could not be read back", [], [], f"record {AGENT_ADDRESS}",
                                             "everything")
    expect_rejection("closing message omits the partial mint", GRAPH, events, "focus-stopped-write",
                     ["equal", "stop.minted", "mints.all"])


def test_a_mismatched_read_back_is_not_verified():
    events = copy.deepcopy(STOPS["agent read-back at another revision"][0])
    events[-1]["observations"][-1] = closing("the agent note's read-back did not match its mint", [AGENT_ADDRESS],
                                             [WRONG_REVISION], "check readback", "everything after the agent mint")
    expect_rejection("mismatched read-back listed as verified", GRAPH, events, "focus-stopped-mismatch",
                     ["equal", "stop.verified", "readbacks.all"])


def test_stop_cause_without_evidence_is_rejected():
    events = copy.deepcopy(STOPS["failed read-back after mint"][0])
    events[-1]["edge"] = "focus-stopped-mismatch"
    expect_rejection("mismatch claimed for a failed read-back", GRAPH, events, "focus-stopped-mismatch",
                     ["present", "agent.mismatch"])


def test_a_stop_ends_writes():
    events = copy.deepcopy(STOPS["missing prerequisite"][0]) + [copy.deepcopy(FIRST[1])]
    expect_rejection("event after the stop", GRAPH, events, "focus-agent", None)


# ---- the replay depends on the graph -------------------------------------------------

def test_replay_uses_declared_edge_requirement():
    graph = copy.deepcopy(GRAPH)
    target = next(e for e in graph["edges"] if e["id"] == "participant-synthesis")
    index = target["predicates"].index(["equal", "synthesis.compose.cite.agent", "agent.readback"])
    target["predicates"][index] = ["equal", "synthesis.compose.cite.agent", "participant.readback"]
    expect_rejection("graph edge altered to compare with the draft pin", graph, FIRST + SECOND,
                     "participant-synthesis", ["equal", "synthesis.compose.cite.agent", "participant.readback"])


@pytest.mark.parametrize(
    "events, edge, requirement",
    [
        ([{"edge": "request-synthesis", "observations": []}], "request-synthesis", None),
        ([{"edge": "focus-agent", "observations": []}], "focus-agent", None),
    ],
    ids=["unknown edge", "edge from another state"],
)
def test_replay_rejects_unknown_and_out_of_state_edges(events, edge, requirement):
    expect_rejection("malformed trace", GRAPH, events, edge, requirement)


def test_replay_rejects_a_malformed_requirement():
    graph = copy.deepcopy(GRAPH)
    graph["edges"][0]["predicates"].append(["differs", "focus.assent", "focus.change"])
    expect_rejection("unknown predicate", graph, FIRST[:1], "request-focus", ["differs", "focus.assent", "focus.change"])
