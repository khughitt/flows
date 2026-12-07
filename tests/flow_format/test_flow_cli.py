"""bin/flow-graph on a flow directory: check, skill, refresh-steps and record-retro with --flow."""

import importlib.machinery
import importlib.util
import json
import os
import shutil
import sys

import pytest

from flow_samples import ROOT, change
from flows.flow_format import check, directory, skill

_loader = importlib.machinery.SourceFileLoader("flow_graph_for_flow_dirs", str(ROOT / "bin" / "flow-graph"))
_spec = importlib.util.spec_from_loader("flow_graph_for_flow_dirs", _loader)
assert _spec is not None
fg = importlib.util.module_from_spec(_spec)
sys.modules["flow_graph_for_flow_dirs"] = fg
_loader.exec_module(fg)

NOW = "2026-12-06T12:00:00Z"
ASSESSOR = "claude-code/claude-fable-5-2"


def run(capsys, *argv: str) -> tuple[int, str, str]:
    code = fg.main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def retro_entry(text="[agent] asked for the draft only after the read-back — the handoff order held",
                task="sci-000001", at="2026-12-05T12:00:00Z") -> dict:
    """One entry as `retros --json` emits it."""
    return {"project": task.split("-")[0], "task": task, "date": at[:10], "at": at, "title": "T", "text": text, "step": None}


def record(flow_dir, node_id: str) -> dict:
    return json.loads((flow_dir / "steps" / f"{node_id}.json").read_text())


def stamp(flow_dir) -> tuple[str, str]:
    _, inputs, body, _ = skill.read_stamp((flow_dir / "SKILL.md").read_text())
    return inputs, body


def test_check_passes_the_committed_discussion_flow_and_the_task_graph(capsys):
    assert run(capsys, "check", "--flow", str(ROOT / "flow" / "discuss")) == (0, "ok\n", "")
    assert run(capsys, "check") == (0, "ok\n", "")


def test_check_prints_one_problem_per_line_and_exits_1(capsys, sample):
    (sample / "notes.md").write_text("unbound\n")
    code, out, err = run(capsys, "check", "--flow", str(sample))
    assert (code, err) == (1, "")
    lines = out.splitlines()
    assert lines[0] == "notes.md: Markdown file is not bound by the manifest"
    assert len(lines) == 2 and lines[1].startswith("SKILL.md stamp inputs sha256:")


def test_an_edge_into_stopped_without_cause_fails_with_the_profile_message(capsys, discuss):
    change(discuss, lambda m: next(e for e in m["edges"] if e["id"] == "agent-stopped-write").pop("cause"))
    code, out, _ = run(capsys, "check", "--flow", str(discuss))
    assert code == 1
    assert out.splitlines() == ["edge agent-stopped-write: a cause is required exactly on edges to stopped"]


def test_skill_writes_and_refuses(capsys, sample):
    (sample / "SKILL.md").unlink()
    code, out, err = run(capsys, "skill", "--flow", str(sample))
    assert (code, err) == (0, "") and out == f"ok: SKILL.md {len((sample / 'SKILL.md').read_bytes())} bytes\n"
    assert run(capsys, "check", "--flow", str(sample)) == (0, "ok\n", "")

    before = (sample / "SKILL.md").read_bytes()
    (sample / "notes.md").write_text("unbound\n")
    assert run(capsys, "skill", "--flow", str(sample)) == (1, "notes.md: Markdown file is not bound by the manifest\n", "")
    (sample / "notes.md").unlink()
    change(sample, lambda m: m["render"].update({"entry_max_bytes": 100}))
    code, out, err = run(capsys, "skill", "--flow", str(sample))
    assert (code, out) == (1, "") and "over render.entry_max_bytes 100; nothing written" in err
    assert (sample / "SKILL.md").read_bytes() == before


def test_refresh_steps_reports_what_it_changed(capsys, discuss_repo, discuss, sample, tmp_path, monkeypatch):
    head_len = len(record(discuss_repo, "focus")["revisions"])
    assert run(capsys, "refresh-steps", "--flow", str(discuss_repo)) == (0, "ok: no step record changed\n", "")
    fragment = discuss_repo / "nodes" / "focus.md"
    original = fragment.read_text()
    fragment.write_text(original + "\nMore.\n")
    assert run(capsys, "refresh-steps", "--flow", str(discuss_repo)) == (0, "ok: focus\n", "")
    # Outside the flows checkout a locator is relative to the directory's parent.
    assert record(discuss_repo, "focus")["revisions"][-1]["prose_locator"]["path"] == "discuss/nodes/focus.md"
    assert len(record(discuss_repo, "focus")["revisions"]) == head_len + 1

    # Editing again before commit replaces the uncommitted revision instead of appending.
    fragment.write_text(original + "\nFinal wording.\n")
    assert run(capsys, "refresh-steps", "--flow", str(discuss_repo)) == (0, "ok: focus\n", "")
    assert len(record(discuss_repo, "focus")["revisions"]) == head_len + 1

    # Outside a git work tree refresh fails clearly on stderr and writes nothing.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))
    (discuss / "nodes" / "focus.md").write_text((discuss / "nodes" / "focus.md").read_text() + "\nOutside.\n")
    before = (discuss / "steps" / "focus.json").read_bytes()
    code, out, err = run(capsys, "refresh-steps", "--flow", str(discuss))
    assert (code, out) == (1, "") and "git work tree" in err
    assert (discuss / "steps" / "focus.json").read_bytes() == before

    assert run(capsys, "refresh-steps", "--flow", str(sample)) == (
        1, "flow sample keeps no step records: no profile requires them\n", "")


@pytest.mark.parametrize(
    "argv",
    [
        ("skill",),
        ("skill", "--graph", "flow/graph.json"),
        ("check", "--graph", "flow/graph.json", "--flow", "flow/discuss"),
        ("render", "--flow", "flow/discuss"),
        ("check", "--flow"),
        ("lint",),
    ],
)
def test_usage_errors_exit_2(capsys, argv):
    code, out, err = run(capsys, *argv)
    assert (code, out) == (2, "") and err.startswith("flow-graph: usage: flow-graph check|skill|render|refresh-steps|")


def test_a_file_name_that_is_not_utf8_is_a_problem_line(capsys, sample):
    with open(os.path.join(os.fsencode(sample), b"bad\xff.txt"), "wb"):
        pass
    code, out, err = run(capsys, "check", "--flow", str(sample))
    assert (code, err) == (1, "")
    assert out.splitlines() == [
        "bad\\xff.txt: file name is not UTF-8",
        "SKILL.md stamp cannot be verified: bad\\xff.txt: file name is not UTF-8, so the directory has no inputs digest",
    ]
    code, out, err = run(capsys, "skill", "--flow", str(sample))
    assert (code, err) == (1, "") and out.splitlines() == ["bad\\xff.txt: file name is not UTF-8"]


def test_a_linked_directory_name_that_is_not_utf8_is_a_problem_line(capsys, sample):
    os.symlink(b"nodes", os.path.join(os.fsencode(sample), b"link\xff"))
    code, out, err = run(capsys, "check", "--flow", str(sample))
    assert (code, err) == (1, "")
    assert out.splitlines() == [
        "link\\xff: file name is not UTF-8",
        "SKILL.md stamp cannot be verified: link\\xff: file name is not UTF-8, so the directory has no inputs digest",
    ]
    code, out, err = run(capsys, "skill", "--flow", str(sample))
    assert (code, err) == (1, "") and out.splitlines() == ["link\\xff: file name is not UTF-8"]


def test_default_retro_records_the_observed_run_revision(capsys, tmp_path, monkeypatch):
    task_flow = tmp_path / "flow"
    shutil.copytree(ROOT / "skills" / "flow", task_flow)
    monkeypatch.setattr(fg, "TASK_FLOW", task_flow)
    entry = tmp_path / "entry.json"
    entry.write_text(json.dumps(retro_entry(text="[verified] reran the checks on the gated tree")))
    code, out, err = run(capsys, "record-retro", "--entry", str(entry), "--helped",
                         "--assessor", ASSESSOR, "--run-host-revision", "abc123")
    assert (code, err) == (0, "") and out.startswith("asmt:")
    assert record(task_flow, "verified")["assessments"][-1]["subject"]["run_revision"] == {
        "kind": "host", "revision": "abc123"}


def test_locators_are_relative_to_the_checkout_for_a_flow_inside_it(tmp_path):
    assert fg._locator_base(ROOT / "flow" / "discuss") == ROOT
    assert fg._locator_base(tmp_path / "packs" / "discuss") == tmp_path / "packs"


def test_a_flow_path_that_is_not_a_directory_exits_1(capsys, tmp_path):
    code, out, err = run(capsys, "check", "--flow", str(tmp_path / "absent"))
    assert (code, out) == (1, "") and err == f"flow-graph: {tmp_path / 'absent'} is not a directory\n"


# --- record-retro on a flow directory -------------------------------------------------


def change_flow_from_a_to_b(discuss) -> tuple[tuple[str, str], tuple[str, str]]:
    """Edit flow.md alone and render again; returns the stamps of A and of B."""
    a = stamp(discuss)
    (discuss / "flow.md").write_text((discuss / "flow.md").read_text() + "\nA rule added after the judged run.\n")
    check.write_skill(discuss)
    b = stamp(discuss)
    assert a[0] != b[0] and a[1] != b[1] and check.problems(discuss) == []
    return a, b


def test_a_retro_recorded_after_the_flow_changed_names_the_revision_its_run_used(discuss):
    a, b = change_flow_from_a_to_b(discuss)
    rid = fg.record_retro(retro_entry(), "helped", ASSESSOR, flow_dir=discuss, now=NOW,
                          run_revision={"kind": "stamp", "inputs_sha256": a[0], "body_sha256": a[1]})
    asmt = record(discuss, "agent")["assessments"][-1]
    assert asmt["id"] == rid and rid.startswith("asmt:retro-sci-000001-")
    assert asmt["subject"] == {
        "binding": "revision", "id": "atom:41ce4908127a6d411959db5d18c6d538", "prose_sha256": None,
        "contract_sha256": None, "run_revision": {"kind": "stamp", "inputs_sha256": a[0], "body_sha256": a[1]},
    }
    assert b[0] not in json.dumps(asmt) and b[1] not in json.dumps(asmt)
    assert fg.UNBOUND_REVISION_LIMIT not in asmt["limitations"] and fg.SELF_REPORT_LIMIT in asmt["limitations"]
    assert check.problems(discuss) == []


def test_an_assessment_that_claims_an_outcome_without_a_case_fails_the_check(discuss):
    rid = fg.record_retro(retro_entry(), "helped", ASSESSOR, flow_dir=discuss, now=NOW)
    path = discuss / "steps" / "agent.json"
    doc = json.loads(path.read_text())
    doc["assessments"][-1]["result"]["cases"] = []
    path.write_text(json.dumps(doc, indent=2) + "\n")
    assert check.problems(discuss) == [f"step agent assessment {rid} has empty cases for non-unknown outcome"]


def test_a_retro_without_evidence_of_its_revision_succeeds_with_the_revision_unknown(discuss):
    _, b = change_flow_from_a_to_b(discuss)
    fg.record_retro(retro_entry(), "helped", ASSESSOR, flow_dir=discuss, now=NOW)
    asmt = record(discuss, "agent")["assessments"][-1]
    assert asmt["subject"] == {"binding": "revision", "id": "atom:41ce4908127a6d411959db5d18c6d538",
                               "prose_sha256": None, "contract_sha256": None}
    assert fg.UNBOUND_REVISION_LIMIT in asmt["limitations"] and fg.UNBOUND_REVISION_LIMIT in asmt["result"]["limitations"]
    assert b[0] not in json.dumps(asmt) and b[1] not in json.dumps(asmt)
    assert check.problems(discuss) == []


def test_a_retro_can_name_the_host_revision_and_an_incident_carries_it(discuss):
    fg.record_retro(retro_entry("[focus] minted before the read-back check — the pin was never compared"), "hurt", ASSESSOR,
                    sessions=["claude-code:abc123"], observed="the transcript shows no record call", flow_dir=discuss,
                    now=NOW, run_revision={"kind": "host", "revision": "357e9851f0"})
    incident = record(discuss, "focus")["incidents"][-1]
    assert incident["subject"]["run_revision"] == {"kind": "host", "revision": "357e9851f0"}
    assert check.problems(discuss) == []


@pytest.mark.parametrize(
    "run_revision",
    [
        {"kind": "stamp", "inputs_sha256": "abc", "body_sha256": "0" * 64},
        {"kind": "stamp", "inputs_sha256": "0" * 64},
        {"kind": "host", "revision": "two words"},
        {"kind": "host", "revision": "abc", "body_sha256": "0" * 64},
        {"kind": "current"},
    ],
)
def test_a_malformed_run_revision_is_refused_before_writing(discuss, run_revision):
    before = (discuss / "steps" / "agent.json").read_bytes()
    with pytest.raises(ValueError, match="the run's revision is a stamp's two sha256 digests or one host revision"):
        fg.record_retro(retro_entry(), "helped", ASSESSOR, flow_dir=discuss, now=NOW, run_revision=run_revision)
    assert (discuss / "steps" / "agent.json").read_bytes() == before


def test_record_retro_refusals_on_a_flow_directory(discuss, sample):
    with pytest.raises(ValueError, match="'review' is not a node of the flow"):
        fg.record_retro(retro_entry("[review] x — y"), "helped", ASSESSOR, flow_dir=discuss, now=NOW)
    with pytest.raises(ValueError, match="flow sample keeps no step records"):
        fg.record_retro(retro_entry("[work] x — y"), "helped", ASSESSOR, flow_dir=sample, now=NOW)
    (discuss / "nodes" / "agent.md").write_text("Changed without a revision.\n")
    with pytest.raises(ValueError, match="sidecar fails check before recording: step agent sidecar active prose_sha256"):
        fg.record_retro(retro_entry(), "helped", ASSESSOR, flow_dir=discuss, now=NOW)
    change(discuss, lambda m: m["edges"][0].update({"judge": "oracle"}))
    with pytest.raises(ValueError, match="is not one of the flow's judges"):
        fg.record_retro(retro_entry(), "helped", ASSESSOR, flow_dir=discuss, now=NOW)


def test_a_retro_is_recorded_once_across_the_flow_s_step_records(discuss):
    entry = retro_entry("no tag — attributed by hand")
    fg.record_retro(entry, "helped", ASSESSOR, step="agent", flow_dir=discuss, now=NOW)
    with pytest.raises(ValueError, match="already recorded on agent.json"):
        fg.record_retro(entry, "helped", ASSESSOR, step="focus", flow_dir=discuss, now=NOW)


def test_record_retro_cli_on_a_flow_directory(capsys, discuss, tmp_path):
    a, _ = change_flow_from_a_to_b(discuss)
    entry = tmp_path / "entry.json"
    entry.write_text(json.dumps(retro_entry()))
    base = ("record-retro", "--flow", str(discuss), "--entry", str(entry), "--helped", "--assessor", ASSESSOR)
    code, out, err = run(capsys, *base, "--run-inputs", a[0], "--run-body", a[1])
    assert (code, err) == (0, "") and out.startswith("asmt:retro-sci-000001-")
    assert record(discuss, "agent")["assessments"][-1]["subject"]["run_revision"] == {
        "kind": "stamp", "inputs_sha256": a[0], "body_sha256": a[1]}

    for extra, message in [
        (("--run-inputs", a[0]), "--run-inputs and --run-body go together"),
        (("--run-inputs", a[0], "--run-body", a[1], "--run-host-revision", "abc"), "name the run's revision once"),
        (("--graph", "flow/graph.json"), "unexpected --graph"),
    ]:
        code, out, err = run(capsys, *base, *extra)
        assert (code, out) == (2, "") and message in err
    code, out, err = run(capsys, *base, "--run-inputs", "abc", "--run-body", a[1])
    assert (code, out) == (1, "") and "the run's revision is a stamp's two sha256 digests" in err


def test_record_retro_cli_names_a_host_revision(capsys, discuss, tmp_path):
    entry = tmp_path / "entry.json"
    entry.write_text(json.dumps(retro_entry()))
    code, out, err = run(capsys, "record-retro", "--flow", str(discuss), "--entry", str(entry), "--helped",
                         "--assessor", ASSESSOR, "--run-host-revision", "4b825dc642cb6eb9a060e54bf8d69288fbee4904")
    assert (code, err) == (0, "") and out.startswith("asmt:retro-sci-000001-")
    assert record(discuss, "agent")["assessments"][-1]["subject"]["run_revision"] == {
        "kind": "host", "revision": "4b825dc642cb6eb9a060e54bf8d69288fbee4904"}
