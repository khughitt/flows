"""Render a stored review: the Markdown report, the short handoff and the projected notes."""

import re

__all__ = [
    "address", "counts", "pointer", "regime_note", "render_handoff", "render_history", "render_report",
    "review_note", "valid_regime_note",
]

SEVERITIES = ("critical", "important", "minor")
# obs src/obs/evidence/outcome_notes.py REGIME_RE, copied: the package validates the
# companion it writes (design: call 10).
_STAGE_PAIR = r"[a-z][a-z0-9]{1,7}=(?:experimental|pre-release|supported)"
REGIME_RE = re.compile(
    r"review regime: (spec|plan|impl) round ([1-9][0-9]*)"
    rf" — stages: ({_STAGE_PAIR}(?:,{_STAGE_PAIR})*); "
    r"process: (direct|planned); rubric: ((?:early|supported)-[1-9][0-9]*)")


def address(record: dict) -> str:
    return f"{record['task']} {record['artifact']['kind']} {record['round']}"


def pointer(record: dict, record_sha256: str) -> str:
    return f"files:review-{record['artifact']['kind']}-{record['round']}.json sha256:{record_sha256}"


def counts(findings: list[dict]) -> str:
    totals = [(severity, sum(f["severity"] == severity for f in findings)) for severity in SEVERITIES]
    return ", ".join(f"{severity.capitalize()} {n}" for severity, n in totals if n) or "none"


def review_note(record: dict) -> str:
    return (f"review: {record['artifact']['kind']} round {record['round']} — verdict: {record['verdict']}; "
            f"findings: {counts(record['findings'])}; reviewer: {record['reviewer']['label']}")


def regime_note(record: dict) -> str | None:
    regime = record.get("regime")
    if regime is None:
        return None
    stages = ",".join(f"{prefix}={stage}" for prefix, stage in sorted(regime["stages"].items()))
    return (f"review regime: {record['artifact']['kind']} round {record['round']} — stages: {stages}; "
            f"process: {regime['process']}; rubric: {regime['rubric']}")


def valid_regime_note(text: str) -> bool:
    match = REGIME_RE.fullmatch(text)
    if match is None:
        return False
    prefixes = [pair.split("=", 1)[0] for pair in match.group(3).split(",")]
    return prefixes == sorted(set(prefixes))


def _decider(finding):
    return finding["decision"]["decider"] if finding["kind"] == "decision" else "author"


def render_handoff(record: dict, record_sha256: str) -> str:
    lines = [f"{address(record)} — verdict: {record['verdict']}; findings: {counts(record['findings'])}"]
    lines += [f"- {f['id']} {f['severity']}: {f['title']} ({_decider(f)} decides)" for f in record["findings"]]
    lines.append(pointer(record, record_sha256))
    return "\n".join(lines) + "\n"


def _revision(record):
    ref = record["artifact"]["ref"]
    if "tree" in ref:
        lines = [f"- Implementation tree `{ref['tree']}` (flow-state fingerprint)"]
    else:
        lines = [f"- {record['artifact']['kind'].capitalize()} `{ref['path']}` in {ref['repository']}",
                 f"- SHA-256 `{ref['sha256']}`, Git blob `{ref['blob']}`"]
        if "commit" in ref:
            lines.append(f"- Read at commit `{ref['commit']}`")
    for basis in record.get("basis", []):
        where = f" `{basis['path']}`" if "path" in basis else ""
        lines.append(f"- Basis: {basis['label']}: {basis['repo']}{where} at `{basis['commit']}`")
    return lines


def _decision(decision):
    lines = [f"Decision ({decision['decider']} decides): {decision['question']}", ""]
    options = {option["id"]: option["text"] for option in decision.get("options", [])}
    lines += [f"- {key}: {text}" for key, text in options.items()]
    if options:
        lines.append("")
    recommendation = decision["recommendation"]
    if "option" in recommendation:
        choice = f"{recommendation['option']} ({options[recommendation['option']]})"
    else:
        choice = recommendation["text"]
    lines.append(f"Reviewer recommends: {choice} because {recommendation['reason']}")
    return lines


def _finding(finding):
    lines = [f"#### {finding['id']} — {finding['title']}", ""]
    if finding.get("location"):
        lines += [f"Location: {', '.join(finding['location'])}", ""]
    lines += [finding["body"], ""]
    if "reason" in finding:
        lines += [f"Why: {finding['reason']}", ""]
    if "decision" in finding:
        lines += [*_decision(finding["decision"]), ""]
    return lines


def _findings(findings):
    if not findings:
        return ["None.", ""]
    lines = []
    for severity in SEVERITIES:
        group = [f for f in findings if f["severity"] == severity]
        if group:
            lines += [f"### {severity.capitalize()}", ""]
            for finding in group:
                lines += _finding(finding)
    return lines


def _prior(record):
    lines = [f"- {p['ref']}: {p['status']} ({p['method']})" + (f" — {p['note']}" if "note" in p else "")
             for p in record["prior"]] or ["None."]
    if "prior_scope" in record:
        lines += ["", f"Scope: {record['prior_scope']}"]
    return lines


def _identity(record):
    reviewer, recorded = record["reviewer"], record["recorded"]
    recorder = recorded["recorder"]
    session = f" (session {reviewer['session']})" if "session" in reviewer else ""
    lines = [f"Credited: {reviewer['label']}{session}"]
    if "limit" in reviewer:
        lines.append(f"Limit: {reviewer['limit']}")
    observed = recorder.get("stamp") or recorder["harness"]
    bound = f"bound to the {recorder['binding']}" if recorder["binding"] != "none" else "not bound"
    lines.append(f"Recorder: {observed} via {recorder['source']}, {bound}"
                 + (f"; {recorder['reason']}" if "reason" in recorder else ""))
    lines.append(f"Recorded: {recorded['at']} ({recorded['mode']})")
    claim = record.get("reviewer_claim")
    if claim:
        said = ", ".join(x for x in (claim.get("stamp"), claim.get("effort") and f"effort {claim['effort']}") if x)
        lines.append(f"Reviewer's claim: {said or 'no stamp'} — {claim['basis']}")
    return lines


def _items(values):
    return [f"- {value}" for value in values] or ["None."]


def render_report(record: dict) -> str:
    """The deterministic report: verdict, revision, findings, prior checks, consequences,
    limits and identity, in that order (design: Rendering and handoff)."""
    lines = [f"# Review {address(record)}", "",
             "## Verdict", "", f"**{record['verdict']}**", "", record["summary"], "",
             "## Reviewed revision", "", *_revision(record), "",
             "## Findings", "", *_findings(record["findings"]),
             "## Prior rounds", "", *_prior(record), "",
             "## Consequences", "", *_items(record["consequences"]), "",
             "## Limits", "", *_items(record["limits"]), "",
             "## Identity", "", *_identity(record)]
    return "\n".join(lines) + "\n"


# --- the history `review show` prints -------------------------------------------------------

def _where(revision):
    if "tree" in revision:
        return f"tree {revision['tree']}"
    return f"{revision['repository']} {revision['path']} blob {revision['blob']}"


def _source(human):
    origin = human.get("session") or human.get("message")
    return f'"{human["words"]}" ({origin}, {human["at"]})'


def _event(event):
    head = f"set {event['set']}: "
    if event["type"] == "decision":
        line = f"{head}decided by the human: {event['choice']} — {_source(event['human'])}"
        return line + (f"; why: {event['why']}" if "why" in event else "")
    line = f"{head}disposition by {event['by']}: {event['outcome']}"
    if "choice" in event:
        line += f" — choice: {event['choice']}"
    if "owner" in event:
        line += f"; owner {event['owner']}"
    if "revision" in event:
        line += f"; at {_where(event['revision'])}"
    line += f"; why: {event['why']}"
    return line + (f"; cost: {event['cost']}" if "cost" in event else "")


def _authority(authority):
    kind = authority["kind"]
    if kind == "human":
        return f"decided by the human: {authority['choice']} — {_source(authority)}"
    if kind == "adopted":
        via = (f"{_source(authority['human'])}" if authority["via"] == "decide"
               else f"through gate message {authority['message']} ({authority['surface']})")
        return (f'adopted by the human ("{authority["scope"]}") with {_where(authority["revision"])}: {via}; '
                "the human approved the revision, not a per-finding ruling")
    if kind == "proposed":
        return f"proposed by {authority['by']}, not decided"
    if kind == "author":
        return f"the author's or controller's, by {authority['by']}"
    return "none recorded"


def _outcome(outcome):
    if outcome is None:
        return "none recorded"
    text = outcome["outcome"]
    if "choice" in outcome:
        text += f" (choice {outcome['choice']})"
    if "owner" in outcome:
        text += f", owner {outcome['owner']}"
    if "revision" in outcome:
        text += f", at {_where(outcome['revision'])}"
    return text


def _finding_history(finding):
    decides = finding["decision"]["decider"] if finding["kind"] == "decision" else "author"
    lines = [f"  {finding['id']} {finding['severity']} {finding['kind']} ({decides} decides): {finding['title']}",
             f"    At stake: {finding['body']}"]
    if "reason" in finding:
        lines.append(f"    Why: {finding['reason']}")
    if "decision" in finding:
        lines += [f"    {line}" if line else "" for line in _decision(finding["decision"]) if line]
    lines += ["    Events:", *(f"      {_event(event)}" for event in finding["events"])] if finding["events"] else [
        "    Events: none"]
    lines.append(f"    Authority: {_authority(finding['authority'])}")
    lines.append(f"    Outcome: {_outcome(finding['outcome'])}")
    lines += [f"    Conflict: set {c['set']} chose {c['choice']}, which conflicts with the human's choice "
              f"{c['human_choice']}" for c in finding["conflicts"]]
    lines += [f"    rechecked in round {r['round']}: {r['status']} ({r['method']})"
              + (f" — {r['note']}" if "note" in r else "") for r in finding["rechecks"]]
    return lines


def _history_round(round_):
    head = f"{round_['kind']} round {round_['round']} — {round_['status']}"
    if "findings" not in round_:
        return [head, *(f"  {text}" for text in round_["notes"])]
    lines = [f"{head}; verdict {round_['verdict']} by {round_['reviewer']['label']}; "
             f"files:review-{round_['kind']}-{round_['round']}.json sha256:{round_['record_sha256']}",
             f"  Revision: {_where(round_['revision'])}"]
    for finding in round_["findings"]:
        lines += _finding_history(finding)
    if round_["prior"]:
        lines.append("  Prior rounds:")
        lines += [f"    {p['ref']}: {p['status']} ({p['method']}) — {p['link']}"
                  + (f" — {p['note']}" if "note" in p else "") for p in round_["prior"]]
    return lines


def render_history(history: dict) -> str:
    lines = [f"# {history['task']}"]
    for round_ in history["rounds"]:
        lines += ["", *_history_round(round_)]
    if history["gates"]:
        lines += ["", "Typed gates:"]
        for gate in history["gates"]:
            target = (f"linked to {gate['repository']} {gate['path']} blob {gate['blob']}" if gate["linked"]
                      else gate["reason"])
            lines.append(f"  {gate['state']} {gate['kind']} round {gate['round']} (message {gate['message']}, "
                         f"{gate['surface']}): {target}")
    return "\n".join(lines) + "\n"
